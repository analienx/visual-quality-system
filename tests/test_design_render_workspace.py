"""Persistent render workspace: one Desktop window reused across candidates.

Synthetic Desktop/Bridge/model ports; real capture, observation and comparison
code. The fake window renders what it showed at its LAST open/reload, so a stale
reload is a real stale render, not an assertion shortcut.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tests.test_capture_plan import _FakeModeling, _make_attestation, _make_pbip
from vqs import capture as capture_mod
from vqs import design_runtime
from vqs.pbir import source_digest
from vqs.powerbi import snapshot
from vqs.repair.runtime import (
    BridgeUnavailable,
    LocalBridgePort,
    RevisionApplyError,
    apply_report_revision,
    stage_render_workspace,
)
from vqs.visual.regions import _encode_crop

PAGES = ("p1", "p2", "p3")


def _variant(tmp_path, original, name, *, widths=None, heights=None, model_edit=False):
    shutil.copytree(original.parent, tmp_path / name / "Sample")
    report = tmp_path / name / "Sample" / original.name
    for page, width in (widths or {}).items():
        path = report / f"definition/pages/{page}/visuals/v{PAGES.index(page)+1}/visual.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["position"]["width"] = width
        path.write_text(json.dumps(doc), encoding="utf-8")
    for page, value in (heights or {}).items():
        path = report / f"definition/pages/{page}/visuals/v{PAGES.index(page)+1}/visual.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["position"]["height"] = value  # the fake window renders width only
        path.write_text(json.dumps(doc), encoding="utf-8")
    if model_edit:
        tmdl = report.parent / "Sample.SemanticModel/definition/tables/Sales.tmdl"
        tmdl.write_text(tmdl.read_text(encoding="utf-8") + "\t// edited\n", encoding="utf-8")
    return report


class _World:
    """Synthetic Desktop: windows by PID, each showing widths from its last load."""

    def __init__(self, original):
        self.windows = {4242: {"report": original, "shown": self._widths(original), "unsaved": False}}
        self.requests = []
        self.opened = []
        self.reloads = []
        self.stale_reload = False
        self.status_override = None
        self.drift_for = None
        self.blank_reads = 0  # status reads after a reload that show no report
        self.noise = None  # (levels subtracted, first x) applied to every later frame

    @staticmethod
    def _widths(report):
        out = {}
        for i, page in enumerate(PAGES, 1):
            doc = json.loads((Path(report) / f"definition/pages/{page}/visuals/v{i}/visual.json").read_text(encoding="utf-8"))
            out[page] = doc["position"]["width"]
        return out

    def png(self, pid, page):
        samples = bytearray(b"\xff" * (640 * 480 * 3))
        right = 215 - (self.windows[pid]["shown"][page] - 200)
        for y in range(35, 110):
            for x in range(35, right):
                if y < 55 or y >= 75:
                    idx = (y * 640 + x) * 3
                    samples[idx:idx + 3] = b"\x20\x50\x90"
        if self.noise:
            # Rasterization noise: every pixel from x0 rightwards, all rows.
            delta, x0 = self.noise
            for y in range(480):
                for idx in range((y * 640 + x0) * 3, (y + 1) * 640 * 3):
                    samples[idx] = max(0, samples[idx] - delta)
        return _encode_crop(bytes(samples), 640, 480, 3)

    def status(self):
        if self.status_override is not None:
            return self.status_override
        blank = self.blank_reads > 0
        self.blank_reads -= blank
        return {"instances": [{
            "pid": pid, "reportDir": None if blank else str(w["report"]),
            "currentFilePath": str(Path(w["report"]).with_suffix(".pbip")),
            "bridgeStatus": "connected", "hasUnsavedChanges": w["unsaved"],
            "desktopVersion": "2.160.1151.0"} for pid, w in self.windows.items()]}

    def bridge(self, args, timeout):
        if args[0] == "--version":
            return 0, "1.0.0"
        if args[0] == "status":
            return 0, json.dumps(self.status())
        if args[0] == "screenshot":
            page, pid = args[1], int(args[args.index("--pid") + 1])
            self.requests.append(page)
            path = Path(args[args.index("--output") + 1])
            path.write_bytes(self.png(pid, page))
            return 0, json.dumps({"status": "ok", "pageId": page, "outputPath": str(path), "viewport": "640x480@1x"})
        raise AssertionError(args)

    # Port used by RenderSession (status/reload) and the open stand-in.
    def open(self, port, original, target, **kwargs):
        pid = 4243 + len(self.opened)
        self.opened.append(target)
        self.windows[pid] = {"report": Path(target), "shown": self._widths(target), "unsaved": True}
        return {"instance": {"pid": pid, "hasUnsavedChanges": True}}

    def reload(self, pid):
        self.reloads.append(pid)
        if not self.stale_reload:
            self.windows[pid]["shown"] = self._widths(self.windows[pid]["report"])
        return {"status": "ok", "pid": pid, "result": {"success": True}}


def _setup(tmp_path, monkeypatch):
    original = _make_pbip(tmp_path / "original", pages=PAGES)
    world = _World(original)

    class Modeling(_FakeModeling):
        def __init__(self, report, *, target_pid, allow_scoped=False):
            super().__init__(desktop_pid=target_pid)
            self.identity = "source-model:" + snapshot._source_model(report)[1]
            self.report = report

        def readiness(self, scope):
            result = super().readiness(scope)
            result["scope_echo"]["model"] = self.identity
            drift = world.drift_for is not None and source_digest(self.report) == source_digest(world.drift_for)
            result["data_snapshot_attestation"] = _make_attestation(
                scope.source_sha256, desktop_pid=self.desktop_pid, model=self.identity,
                method=snapshot.METHOD, snapshot_sha256=("9" if drift else "1") * 64)
            return result

        def close(self):
            pass

    class Port:
        def status(self):
            return world.status()

        def reload(self, pid):
            return world.reload(pid)

    monkeypatch.setattr(capture_mod, "_bridge", world.bridge)
    monkeypatch.setattr(design_runtime, "RELOAD_SETTLE_POLL", 0)
    monkeypatch.setattr(snapshot, "SnapshotModelingClient", Modeling)
    monkeypatch.setattr(design_runtime, "LocalBridgePort", Port)
    monkeypatch.setattr(design_runtime, "open_candidate_instance", world.open)
    out = tmp_path / "private"
    out.mkdir()
    session = design_runtime.RenderSession(original, source_digest(original), out)
    session.scale = 1
    return original, world, session


def _prepared(tmp_path, monkeypatch, *, pages=("p1",), second=None):
    original, world, session = _setup(tmp_path, monkeypatch)
    first = _variant(tmp_path, original, "c1", widths={p: 208 for p in pages})
    second = _variant(tmp_path, original, "c2", **(second or {"widths": {p: 216 for p in pages}}))
    session.prepare(candidate=first, candidate_sha=source_digest(first))
    assert world.requests == list(pages)
    world.requests.clear()
    return original, world, session, first, second


def test_two_candidates_reuse_one_window_with_witnessed_reload(tmp_path, monkeypatch):
    _, world, session, first, second = _prepared(tmp_path, monkeypatch)
    one = session.compare(first, source_digest(first), source_improved=True)
    assert one["decision"]["action"] == "prefer_candidate_for_review", one
    assert one["desktop"]["launched"] is True and "witness" not in one["desktop"]
    two = session.compare(second, source_digest(second), source_improved=True)
    assert two["desktop"]["launched"] is False
    assert two["desktop"]["witness"] == {
        "basis": "same_pid_edit_attributed_change_per_page", "changed_pages_with_reference": 1,
        "differing_pages": 1, "attributed_pages": 1, "min_pixels": 9, "level_above": 2, "proven": True}
    assert two["decision"]["reason"] not in ("revision_load_unproven", "workspace_lost")
    assert "error" not in two, two
    assert len(world.opened) == 1 and world.reloads == [4243, 4243]
    assert world.requests == ["p1", "p1"]
    summary = session.workspace_summary()
    assert summary["desktop_launches"] == 1 and summary["reloads"] == 2
    assert summary["state"] == "ready" and summary["lifecycle"] == "owner_close_or_keep"
    assert summary["reloads_over_unsaved"] == 2 and summary["save_state"] == "run_owned_unsaved_stable"
    # Evidence binds to immutable candidates; the workspace is never a subject.
    workspace = str(tmp_path / "private" / "render-workspace")
    for attempt in (one, two):
        assert workspace not in json.dumps({k: v for k, v in attempt.items() if k != "comparison_details"})
    if two["decision"]["action"] == "prefer_candidate_for_review":
        assert session.report == second
    session._checked_observation(tmp_path / "private" / one["observation"], first, ("p1",), owned=True)
    session._checked_observation(tmp_path / "private" / two["observation"], second, ("p1",), owned=True)


def _assert_held(world, session, first, result, reason, *, screenshots=True):
    assert result["decision"] == {"action": "hold_candidate", "reason": reason}, result
    if screenshots:
        assert world.requests == ["p1"], world.requests  # only the first candidate's capture
    assert session.report == first  # rollback: last verified candidate stays selected
    session._checked_observation(session.bundle, first, ("p1",), owned=True)


@pytest.mark.parametrize("control", ["pid_gone", "path_changed", "unsaved_drift", "malformed_status"])
def test_drift_before_reload_takes_no_screenshot(tmp_path, monkeypatch, control):
    _, world, session, first, second = _prepared(tmp_path, monkeypatch)
    assert session.compare(first, source_digest(first), source_improved=True)["decision"]["action"] == \
        "prefer_candidate_for_review"
    if control == "pid_gone":
        world.windows[4250] = world.windows.pop(4243)
        reason = "workspace_lost"
    elif control == "path_changed":
        world.windows[4243]["report"] = first
        reason = "workspace_identity_changed"
    elif control == "unsaved_drift":
        world.windows[4243]["unsaved"] = False  # recorded True; any unexplained change is drift
        reason = "workspace_unsaved_drift"
    else:
        world.status_override = {"instances": "not-a-list"}
        reason = "workspace_identity_changed"
    reloads = list(world.reloads)
    result = session.compare(second, source_digest(second), source_improved=True)
    _assert_held(world, session, first, result, reason)
    assert world.reloads == reloads
    if reason != "workspace_unsaved_drift":
        assert session.ws["state"] == "lost"


def test_clean_window_becoming_unsaved_after_reload_is_drift(tmp_path, monkeypatch):
    _, world, session, first, second = _prepared(tmp_path, monkeypatch)
    real_reload = world.reload

    def reload(pid):
        result = real_reload(pid)
        world.windows[pid]["unsaved"] = len(world.reloads) > 1  # clean first, dirty after the reuse reload
        return result
    world.reload = reload
    session.compare(first, source_digest(first), source_improved=True)
    assert session.ws["clean_seen"] is True
    result = session.compare(second, source_digest(second), source_improved=True)
    _assert_held(world, session, first, result, "workspace_unsaved_drift")


def test_snapshot_drift_on_reused_window_refuses_before_screenshots(tmp_path, monkeypatch):
    _, world, session, first, second = _prepared(tmp_path, monkeypatch)
    session.compare(first, source_digest(first), source_improved=True)
    world.drift_for = second
    result = session.compare(second, source_digest(second), source_improved=True)
    assert result["decision"]["action"] == "hold_candidate"
    assert "Exact design data snapshot changed" in result["error"]["detail"]
    assert world.requests == ["p1"]
    assert session.report == first and session.ws["state"] == "unknown" and session.ws["pages"] == {}


def test_stale_reload_is_held_unproven_and_keeps_last_verified(tmp_path, monkeypatch):
    _, world, session, first, second = _prepared(tmp_path, monkeypatch)
    session.compare(first, source_digest(first), source_improved=True)
    world.stale_reload = True
    result = session.compare(second, source_digest(second), source_improved=True)
    _assert_held(world, session, first, result, "revision_load_unproven", screenshots=False)
    assert world.requests == ["p1", "p1"]
    assert session.ws["state"] == "unknown" and session.ws["pages"] == {}


@pytest.mark.parametrize("noise", [(2, 0), (40, 300)], ids=["tolerated_everywhere", "strong_outside_edit"])
def test_stale_reload_with_noise_is_not_a_witness(tmp_path, monkeypatch, noise):
    """Changed bytes from tolerated noise, or from strong changes outside the
    edited visual, never prove that Desktop loaded the edited revision."""
    _, world, session, first, second = _prepared(tmp_path, monkeypatch)
    session.compare(first, source_digest(first), source_improved=True)
    world.stale_reload, world.noise = True, noise
    result = session.compare(second, source_digest(second), source_improved=True)
    _assert_held(world, session, first, result, "revision_effect_unattributed", screenshots=False)
    assert session.ws["state"] == "unknown" and session.ws["pages"] == {}


def test_real_reload_with_noise_elsewhere_is_still_proven(tmp_path, monkeypatch):
    _, world, session, first, second = _prepared(tmp_path, monkeypatch)
    session.compare(first, source_digest(first), source_improved=True)
    world.noise = (2, 300)
    result = session.compare(second, source_digest(second), source_improved=True)
    assert result["desktop"]["witness"]["proven"] is True
    assert result["desktop"]["witness"]["attributed_pages"] == 1


def test_one_proven_page_never_vouches_for_a_changed_page_with_old_pixels(tmp_path, monkeypatch):
    # p1 moves visibly; p2's source changes (height) but its pixels do not:
    # another page's new pixels must not prove p2 loaded (review R1).
    _, _, session, first, second = _prepared(
        tmp_path, monkeypatch, pages=("p1", "p2"),
        second={"widths": {"p1": 216, "p2": 208}, "heights": {"p2": 124}})
    session.compare(first, source_digest(first), source_improved=True)
    result = session.compare(second, source_digest(second), source_improved=True)
    assert result["decision"] == {"action": "hold_candidate", "reason": "revision_effect_unattributed"}
    assert session.report == first


def test_partially_stale_multi_page_reload_is_held(tmp_path, monkeypatch):
    # The reviewer's reproduction: both pages edited, Desktop reloads p1 only.
    _, world, session, first, second = _prepared(tmp_path, monkeypatch, pages=("p1", "p2"))
    assert session.compare(first, source_digest(first), source_improved=True)["decision"]["action"] ==         "prefer_candidate_for_review"
    real_reload = world.reload

    def partly_stale(pid):
        shown = dict(world.windows[pid]["shown"])
        result = real_reload(pid)
        world.windows[pid]["shown"]["p2"] = shown["p2"]
        return result
    world.reload = partly_stale
    result = session.compare(second, source_digest(second), source_improved=True)
    assert result["decision"] == {"action": "hold_candidate", "reason": "revision_effect_unattributed"}
    assert session.report == first
    session._checked_observation(session.bundle, first, ("p1", "p2"), owned=True)


def test_every_changed_page_with_new_pixels_proves_the_reload(tmp_path, monkeypatch):
    _, _, session, first, second = _prepared(tmp_path, monkeypatch, pages=("p1", "p2"))
    session.compare(first, source_digest(first), source_improved=True)
    result = session.compare(second, source_digest(second), source_improved=True)
    witness = result["desktop"]["witness"]
    assert (witness["changed_pages_with_reference"], witness["attributed_pages"], witness["proven"]) == (2, 2, True)
    assert result["decision"]["action"] == "prefer_candidate_for_review", result


def test_changed_pages_without_visible_effect_are_unproven(tmp_path, monkeypatch):
    _, _, session, first, second = _prepared(
        tmp_path, monkeypatch, second={"widths": {"p1": 208}, "heights": {"p1": 124}})
    session.compare(first, source_digest(first), source_improved=True)
    result = session.compare(second, source_digest(second), source_improved=True)
    assert result["decision"]["reason"] == "revision_load_unproven"
    assert session.report == first


def test_failed_apply_is_held_without_reload_then_fully_reapplied(tmp_path, monkeypatch):
    _, world, session, first, second = _prepared(tmp_path, monkeypatch)
    monkeypatch.setattr(design_runtime, "MAX_RENDER_CANDIDATES", 3)
    session.compare(first, source_digest(first), source_improved=True)
    real_apply = design_runtime.apply_report_revision
    calls = []

    def flaky(workspace, revision, expected):
        calls.append(workspace)
        if len(calls) == 1:  # half-written sync: one file corrupted, then failure
            target = Path(workspace) / "definition/pages/p1/visuals/v1/visual.json"
            target.write_text("{}", encoding="utf-8")
            raise RevisionApplyError("disk full")
        return real_apply(workspace, revision, expected)
    monkeypatch.setattr(design_runtime, "apply_report_revision", flaky)
    held = session.compare(second, source_digest(second), source_improved=True)
    _assert_held(world, session, first, held, "revision_apply_failed")
    assert world.reloads == [4243] and session.ws["state"] == "unknown"
    retried = session.compare(second, source_digest(second), source_improved=True)
    assert retried["desktop"]["launched"] is False and retried["desktop"]["witness"]["proven"] is True
    assert len(world.opened) == 1 and world.reloads == [4243, 4243]


def test_protected_change_never_touches_the_window(tmp_path, monkeypatch):
    _, world, session, first, second = _prepared(
        tmp_path, monkeypatch, second={"widths": {"p1": 216}, "model_edit": True})
    session.compare(first, source_digest(first), source_improved=True)
    workspace = Path(session.ws["report"])
    before = source_digest(workspace)
    result = session.compare(second, source_digest(second), source_improved=True)
    assert result["decision"]["action"] in ("retain_baseline", "hold_candidate")
    assert world.reloads == [4243] and world.requests == ["p1"]
    assert source_digest(workspace) == before


def test_lost_window_is_never_silently_relaunched(tmp_path, monkeypatch):
    _, world, session, first, second = _prepared(tmp_path, monkeypatch)
    monkeypatch.setattr(design_runtime, "MAX_RENDER_CANDIDATES", 3)
    session.compare(first, source_digest(first), source_improved=True)
    del world.windows[4243]
    assert session.compare(second, source_digest(second), source_improved=True)["decision"]["reason"] == "workspace_lost"
    again = session.compare(second, source_digest(second), source_improved=True)
    assert again["decision"]["reason"] == "workspace_lost" and len(world.opened) == 1


def test_stage_and_apply_sync_report_files_only(tmp_path):
    original = _make_pbip(tmp_path / "original", pages=PAGES)
    first = _variant(tmp_path, original, "c1", widths={"p1": 208})
    second = _variant(tmp_path, original, "c2", widths={"p2": 216})
    extra = second / "definition/pages/p3/visuals/v3"
    shutil.rmtree(extra)  # a removed visual must disappear, folder included
    (first / ".pbi").mkdir()
    (first / ".pbi/localSettings.json").write_text("{}", encoding="utf-8")
    workspace = Path(stage_render_workspace(str(first), str(tmp_path / "ws"), source_digest(first)))
    assert not (workspace / ".pbi").exists()
    assert (workspace.parent / "Sample.pbip").is_file()
    (workspace / ".pbi").mkdir()
    (workspace / ".pbi/localSettings.json").write_text("desktop-owned", encoding="utf-8")
    changed = apply_report_revision(str(workspace), str(second), source_digest(second))
    assert "definition/pages/p3/visuals/v3/visual.json" in changed
    assert not (workspace / "definition/pages/p3/visuals/v3").exists()
    assert (workspace / ".pbi/localSettings.json").read_text(encoding="utf-8") == "desktop-owned"
    assert source_digest(workspace) == source_digest(second)
    with pytest.raises(RevisionApplyError):
        stage_render_workspace(str(first), str(tmp_path / "ws"), source_digest(first))
    model_changed = _variant(tmp_path, original, "c3", model_edit=True)
    with pytest.raises(RevisionApplyError):  # report-only sync can never produce a model change
        apply_report_revision(str(workspace), str(model_changed), source_digest(model_changed))


@pytest.mark.parametrize("output", [
    "not json", "[]", '{"status":"ok","pid":7}', '{"status":"ok","pid":8,"result":{"success":true}}',
    '{"status":"ok","pid":7,"result":{"success":false}}', '{"status":"error","pid":7,"result":{"success":true}}',
])
def test_wrong_shaped_reload_output_blocks_without_crash(monkeypatch, output):
    port = LocalBridgePort.__new__(LocalBridgePort)
    monkeypatch.setattr(port, "_run", lambda args: (0, output), raising=False)
    with pytest.raises(BridgeUnavailable):
        port.reload(7)


def test_reload_output_is_returned_when_proven(monkeypatch):
    port = LocalBridgePort.__new__(LocalBridgePort)
    monkeypatch.setattr(port, "_run", lambda args: (0, '{"status":"ok","pid":7,"result":{"success":true}}'),
                        raising=False)
    assert port.reload(7)["result"] == {"success": True}


@pytest.mark.parametrize("blank,deadline,ok", [(2, 90, True), (10**6, 0, False)])
def test_reload_waits_for_desktop_to_show_the_report_again(tmp_path, monkeypatch, blank, deadline, ok):
    _, world, session, first, second = _prepared(tmp_path, monkeypatch)
    session.compare(first, source_digest(first), source_improved=True)
    monkeypatch.setattr(design_runtime, "RELOAD_SETTLE_SECONDS", deadline)
    real_reload = world.reload

    def reload(pid):
        result = real_reload(pid)
        world.blank_reads = blank  # Bridge says ok before Desktop finishes
        return result
    world.reload = reload
    result = session.compare(second, source_digest(second), source_improved=True)
    if ok:
        assert result["desktop"]["witness"]["proven"] is True and "error" not in result, result
    else:
        _assert_held(world, session, first, result, "workspace_identity_changed")


def _workspace_baseline(tmp_path, monkeypatch, *, original_state):
    original, world, session = _setup(tmp_path, monkeypatch)
    if original_state == "unsaved":
        world.windows[4242]["unsaved"] = True
    else:
        del world.windows[4242]
    first = _variant(tmp_path, original, "c1", widths={"p1": 208})
    session.prepare(candidate=first, candidate_sha=source_digest(first))
    return original, world, session, first


@pytest.mark.parametrize("original_state", ["unsaved", "closed"])
def test_baseline_renders_in_the_run_owned_window_and_candidates_reuse_it(tmp_path, monkeypatch, original_state):
    original, world, session, first = _workspace_baseline(tmp_path, monkeypatch, original_state=original_state)
    assert session.baseline_surface["surface"] == "run_owned_workspace"
    assert session.owned is True and world.opened and len(world.opened) == 1
    assert Path(world.opened[0]).resolve() != original.resolve()  # the original is never opened
    assert source_digest(Path(world.opened[0])) == source_digest(original)
    assert world.requests == ["p1"]
    one = session.compare(first, source_digest(first), source_improved=True)
    assert "error" not in one, one
    assert one["desktop"]["launched"] is False
    assert one["desktop"]["witness"]["proven"] is True
    assert one["decision"]["action"] == "prefer_candidate_for_review", one
    summary = session.workspace_summary()
    assert summary["desktop_launches"] == 1 and summary["baseline"]["surface"] == "run_owned_workspace"
    assert len(summary["launch_seconds"]) == 1 and summary["launch_seconds"][0] >= 0
    assert one["comparison"]["declared_margin_px"] == design_runtime.DESIGN_EDGE_MARGIN_PX == 2
    assert one["comparison"]["declared_tolerance"] == {"max_level": 2, "max_fraction": 0.005}


def test_stale_reload_after_workspace_baseline_is_unproven(tmp_path, monkeypatch):
    _, world, session, first = _workspace_baseline(tmp_path, monkeypatch, original_state="unsaved")
    world.stale_reload = True
    one = session.compare(first, source_digest(first), source_improved=True)
    assert one["decision"] == {"action": "hold_candidate", "reason": "revision_load_unproven"}, one


def test_clean_open_original_is_still_captured_in_place(tmp_path, monkeypatch):
    _, world, session, _, _ = _prepared(tmp_path, monkeypatch)
    assert session.baseline_surface == {"surface": "user_owned_original"}
    assert session.owned is False and world.opened == []


def test_baseline_copy_must_match_the_original(tmp_path):
    from vqs.repair.runtime import stage_baseline_project

    original = _make_pbip(tmp_path / "original", pages=PAGES)
    with pytest.raises(RevisionApplyError, match="differs"):
        stage_baseline_project(str(original), str(tmp_path / "b1"), "0" * 64)
    good = stage_baseline_project(str(original), str(tmp_path / "b2"), source_digest(original))
    assert source_digest(Path(good)) == source_digest(original)
    assert Path(good).with_suffix(".pbip").is_file()
    with pytest.raises(RevisionApplyError, match="exists"):
        stage_baseline_project(str(original), str(tmp_path / "b2"), source_digest(original))


def test_continuation_may_observe_a_verified_subset_of_pages(tmp_path, monkeypatch):
    original, world, session, first, second = _prepared(
        tmp_path, monkeypatch, pages=("p1", "p2"), second={"widths": {"p1": 216, "p2": 208}})
    one = session.compare(first, source_digest(first), source_improved=True)
    assert one["decision"]["action"] == "prefer_candidate_for_review", one
    two = session.compare(second, source_digest(second), source_improved=True)
    assert "error" not in two, (two.get("error"), two.get("decision"))
    assert two["scope"]["pages"] == ["p1"]
    assert world.requests == ["p1", "p2", "p1"]  # only the changed page is re-captured
    assert two["affected_page_observation"]["observed_pages"] == ["p1"]
    assert "p2" in two["affected_page_observation"]["unobserved_pages"]
    assert two["affected_page_observation"]["full_report_equivalence"] == "unproven"
    # The selected state is the subset and re-verifies from the session itself (R4).
    assert two["decision"]["action"] == "prefer_candidate_for_review", two["decision"]
    assert session.report == second and tuple(session.observation_pages) == ("p1",)
    session._checked_observation(session.bundle, session.report, session.observation_pages, owned=True)
    # A third round touching p2 has no selected evidence for it: held, no screenshot.
    monkeypatch.setattr(design_runtime, "MAX_RENDER_CANDIDATES", 3)
    third = _variant(tmp_path, original, "c3", widths={"p1": 216, "p2": 216})
    three = session.compare(third, source_digest(third), source_improved=True)
    assert three["decision"] == {"action": "hold_candidate",
                                 "reason": "affected page outside the selected baseline observation"}
    assert world.requests == ["p1", "p2", "p1"] and session.report == second


def test_continuation_touching_an_unobserved_page_is_held_without_screenshots(tmp_path, monkeypatch):
    _, world, session, first, second = _prepared(
        tmp_path, monkeypatch, second={"widths": {"p1": 208, "p3": 216}})
    one = session.compare(first, source_digest(first), source_improved=True)
    assert one["decision"]["action"] == "prefer_candidate_for_review", one
    reloads = list(world.reloads)
    two = session.compare(second, source_digest(second), source_improved=True)
    assert two["decision"] == {"action": "hold_candidate",
                               "reason": "affected page outside the selected baseline observation"}
    assert world.requests == ["p1"] and world.reloads == reloads
    assert session.report == first


@pytest.mark.parametrize("side,source_improved,action", [
    ("left", True, "hold_candidate"),                # target unchanged: other gains never stand in
    ("right", False, "prefer_candidate_for_review"),  # source-neutral: the target's own gain decides
])
def test_trial_target_decides_through_the_full_comparison(tmp_path, monkeypatch, side, source_improved, action):
    # Re-review R6a: through capture, comparison and selection; the note
    # states the same final decision that the attempt records.
    _, _, session, first, second = _prepared(tmp_path, monkeypatch)
    session.compare(first, source_digest(first), source_improved=True)
    trial = {"page": "p1", "visual": "v1", "target": {"kind": "edge_contact", "side": side}}
    result = session.compare(second, source_digest(second), source_improved=source_improved, targets=[trial])
    assert result["decision"]["action"] == action
    assert result["target_outcomes"][0]["improved"] is (action == "prefer_candidate_for_review")
    assert f"Design next action: {action};" in result["comparison"]["note"]
    assert session.report == (second if action == "prefer_candidate_for_review" else first)


def test_a_changed_page_without_window_pixels_forces_a_fresh_open(tmp_path, monkeypatch):
    # Re-review F1: round 1 captured only p1 in the workspace; the next
    # revision changes p1 AND p2. p2 has no same-window reference, so its
    # reload cannot be witnessed: pay a recorded fresh open, never reuse.
    original, world, session, first, _ = _prepared(tmp_path, monkeypatch)
    session.compare(first, source_digest(first), source_improved=True)
    both = _variant(tmp_path, original, "c3", widths={"p1": 216, "p2": 216})
    attempt = {"number": 9}
    world.stale_reload = True  # a reload would leave p2 stale; it must not be trusted
    session._render_workspace(both, source_digest(both), 9, attempt)
    assert attempt["desktop_fallback"] == "no_pixel_reference"
    assert len(world.opened) == 2 and session.ws["pid"] == 4244  # new window, old one never reused
