"""Disposable-runner probe of real Power BI Desktop behaviour VQS depends on.

Runs only on an ephemeral Windows CI machine against a *copy* of the
fictional Contoso demo PBIP. It answers questions that unit tests cannot:

* Does ``screenshot-all`` flip Desktop's ``hasUnsavedChanges`` flag?
* What path casing does the OS command line report versus ``Path.resolve``?
* Does the real ``vqs.powerbi.native_capture_provenance.capture`` pass?

Output is a JSON summary of booleans, counts and digests only: no
screenshots, credentials or personal paths are published. This is
engineering evidence, never G2/G4/G6 acceptance.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "examples" / "contoso-retail-verified"


def _run(argv: list[str], timeout: int = 120) -> tuple[int, str, str]:
    try:
        done = subprocess.run(argv, capture_output=True, text=True,
                              encoding="utf-8", errors="replace",
                              timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, "", f"{type(exc).__name__}: {exc}"
    return done.returncode, done.stdout, done.stderr


def _bridge() -> str | None:
    return shutil.which("powerbi-desktop")


def _status(cli: str, pid: int | None = None) -> dict[str, Any]:
    argv = [cli, "status", "--wait-seconds", "10"]
    if pid is not None:
        argv[2:2] = ["--pid", str(pid)]
    code, out, err = _run(argv, timeout=60)
    try:
        data = json.loads(out)
    except ValueError:
        return {"error": f"rc={code} {err[-300:]} {out[-300:]}"}
    return data if isinstance(data, dict) else {"error": "non-object status"}


def _instance_summary(entry: dict[str, Any]) -> dict[str, Any]:
    pages = entry.get("pages")
    return {"pid": entry.get("pid"),
            "bridgeStatus": entry.get("bridgeStatus"),
            "hasUnsavedChanges": entry.get("hasUnsavedChanges"),
            "page_count": len(pages) if isinstance(pages, list) else None,
            "currentFilePath_name": Path(str(entry.get("currentFilePath"))).name}


def _snapshot(project: Path) -> dict[str, str]:
    return {p.relative_to(project).as_posix():
            hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(project.rglob("*"))
            if p.is_file() and ".pbi" not in p.relative_to(project).parts}


def _report_schema_snapshot(project: Path) -> dict[str, Any]:
    """Record only schema/version metadata (no report content or paths)."""
    report = next(project.glob("*.Report"), None)
    if report is None:
        return {"report_found": False}
    info: dict[str, Any] = {"report_found": True}
    for key, rel in (("report_json", "definition/report.json"),
                     ("version_json", "definition/version.json")):
        path = report / rel
        if not path.is_file():
            info[key] = {"exists": False}
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            info[key] = {"exists": True, "error": type(exc).__name__}
            continue
        if isinstance(doc, dict):
            entry: dict[str, Any] = {"exists": True, "schema": doc.get("$schema")}
            if "version" in doc:
                entry["version"] = doc.get("version")
            info[key] = entry
        else:
            info[key] = {"exists": True, "non_object": True}
    return info


def benchmark_capture(cli, pid, project, report, work):
    """Paired warm captures, then a same-instance report reload control.

    Engineering timings only; no data-parity, pixel-quality or acceptance
    claim. All PNGs stay on the disposable runner. Stop on any identity,
    save-state, inventory, source or screenshot validation failure.
    """
    import statistics

    from vqs.capture import _bridge_payload, _png_pixels, select_instance
    from vqs.pbir import report_context
    from vqs.repair.runtime import LocalBridgePort, reload_instance

    baseline = _snapshot(project)
    expected = [p["id"] for p in report_context(report)["pages"]]
    result = {"status": "blocked", "pages": len(expected), "trials": []}
    if len(expected) < 2:
        result["reason"] = "need at least two pages"
        return result
    page = expected[0]
    target_root = work / "paired-capture"
    target_root.mkdir()
    def bound():
        if _snapshot(project) != baseline:
            raise ValueError("project source changed")
        return select_instance(str(report), pid, 15, status_payload=_status(cli, pid))
    def shot(mode, destination):
        bound()
        destination.mkdir()
        args = ([cli, "screenshot-all", "--pid", str(pid),
                 "--output-dir", str(destination)] if mode == "full" else
                [cli, "screenshot", page, "--pid", str(pid),
                 "--output", str(destination / "selected.png")])
        start = time.perf_counter()
        code, stdout, _ = _run(args + ["--scale", "2", "--wait-seconds", "35"], timeout=180)
        seconds = time.perf_counter() - start
        if code != 0:
            raise ValueError(f"{mode} capture failed: rc={code}")
        payload = _bridge_payload(stdout)
        if mode == "full":
            records = payload.get("screenshots")
            if not isinstance(records, list) or len(records) != len(expected):
                raise ValueError("full capture inventory incomplete")
            paths = {r["pageId"]: Path(r["outputPath"]) for r in records}
            if set(paths) != set(expected) or payload.get("failures"):
                raise ValueError("full capture page identity incomplete")
        else:
            record = payload.get("screenshot", payload)
            if record.get("pageId") != page:
                raise ValueError(
                    f"selected capture did not explicitly identify page "
                    f"(got {record.get('pageId')!r}, keys={sorted(record)})"
                )
            paths = {page: destination / "selected.png"}
        for path in paths.values():
            if not path.resolve().is_relative_to(destination.resolve()) or not path.is_file():
                raise ValueError("capture path outside fresh output directory")
        width, height, uniform = _png_pixels(paths[page])
        if uniform:
            raise ValueError("selected page render blank")
        bound()
        return {"seconds": round(seconds, 4), "pages": len(paths),
                "selected_dimensions": [width, height],
                "selected_sha256": hashlib.sha256(paths[page].read_bytes()).hexdigest()}
    try:
        # Counterbalance ordering to reduce warm-cache/order bias.
        for trial, modes in enumerate((("full","single"), ("single","full"), ("full","single"))):
            pair = {}
            for mode in modes:
                pair[mode] = shot(mode, target_root / f"{trial}-{mode}")
            pair["same_png"] = pair["full"]["selected_sha256"] == pair["single"]["selected_sha256"]
            pair["same_dimensions"] = pair["full"]["selected_dimensions"] == pair["single"]["selected_dimensions"]
            result["trials"].append(pair)
        full = statistics.median(t["full"]["seconds"] for t in result["trials"])
        single = statistics.median(t["single"]["seconds"] for t in result["trials"])
        result.update(status="measured", median_full_seconds=full,
                      median_single_seconds=single,
                      median_speedup=round(full / single, 3) if single else None,
                      exact_png_match_count=sum(t["same_png"] for t in result["trials"]))
        # No source edit: establish no-op reload behaviour before attempting
        # persistent changed-revision rendering. Do not equate PID with model parity.
        instance = bound()
        start = time.perf_counter()
        reload_instance(LocalBridgePort(binary=cli, timeout=120), instance)
        bound()
        result["reload"] = {"status": "same_pid_clean_source",
                            "seconds": round(time.perf_counter()-start, 4)}
        following = shot("single", target_root / "post-reload")
        result["reload"]["capture"] = following
        result["reload"]["same_png_as_prior_single"] = (
            following["selected_sha256"] == result["trials"][-1]["single"]["selected_sha256"])
        # Control 1: changed-revision same-PID reload proof on a single visual.
        # Isolated so any failure never invalidates paired capture or Control 0.
        try:
            vis_dir = report / "definition" / "pages" / page / "visuals"
            target_vis = None
            old_y = new_y = None
            for cand_path in sorted(vis_dir.glob("*/visual.json")):
                cand_doc = json.loads(cand_path.read_text(encoding="utf-8-sig"))
                pos = cand_doc.get("position")
                if (isinstance(pos, dict) and type(pos.get("y")) in (int, float)
                        and not cand_doc.get("isHidden") and not cand_doc.get("parentGroupName")):
                    target_vis = cand_path
                    old_y = float(pos["y"])
                    new_y = old_y + 12.0 if old_y < 100.0 else old_y - 12.0
                    pos["y"] = new_y
                    cand_path.write_text(json.dumps(cand_doc, indent=2), encoding="utf-8")
                    break
            if target_vis is None:
                raise ValueError("no movable visible visual found for changed-revision reload")
            edited_baseline = _snapshot(project)
            if edited_baseline == baseline:
                raise ValueError("changed-revision edit did not change project digest")
            inst_before = select_instance(str(report), pid, 15, status_payload=_status(cli, pid))
            t0 = time.perf_counter()
            reloaded = reload_instance(LocalBridgePort(binary=cli, timeout=120), inst_before)
            reload_sec = round(time.perf_counter() - t0, 4)
            after_st = _status(cli, int(reloaded["pid"]))
            after_insts = after_st.get("instances")
            after_inst = after_insts[0] if isinstance(after_insts, list) and after_insts else {}
            post_dir = target_root / "post-edit-reload"
            post_dir.mkdir()
            t1 = time.perf_counter()
            c2, _out2, _ = _run(
                [cli, "screenshot", page, "--pid", str(reloaded["pid"]),
                 "--output", str(post_dir / "selected.png"),
                 "--scale", "2", "--wait-seconds", "35"],
                timeout=180,
            )
            cap_sec = round(time.perf_counter() - t1, 4)
            if c2 != 0 or not (post_dir / "selected.png").is_file():
                raise ValueError(f"changed-revision screenshot failed: rc={c2}")
            post_sha = hashlib.sha256((post_dir / "selected.png").read_bytes()).hexdigest()
            w2, h2, uni2 = _png_pixels(post_dir / "selected.png")
            result["changed_revision_reload"] = {
                "status": "measured",
                "edited_page": page,
                "edited_visual": target_vis.parent.name,
                "y_before": old_y,
                "y_after": new_y,
                "same_pid": int(reloaded["pid"]) == int(pid),
                "hasUnsavedChanges_after": after_inst.get("hasUnsavedChanges"),
                "source_intact_after_reload": _snapshot(project) == edited_baseline,
                "reload_seconds": reload_sec,
                "capture_seconds": cap_sec,
                "dimensions": [w2, h2],
                "blank": uni2,
                "png_changed_vs_pre_edit": post_sha != following["selected_sha256"],
                "selected_sha256": post_sha,
            }
        except Exception as exc:  # noqa: BLE001 - isolated Control 1
            result["changed_revision_reload"] = {
                "status": "blocked",
                "reason": f"{type(exc).__name__}: {exc}"[:300],
            }
    except (OSError, ValueError, TypeError, KeyError, LookupError) as exc:
        result["reason"] = f"{type(exc).__name__}: {exc}"[:300]
        if result["status"] == "measured":
            result["reload"] = {"status": "blocked", "reason": result["reason"]}
    return result


def main() -> int:
    summary: dict[str, Any] = {"schema": "vqs.windows-desktop-probe/1",
                               "platform": sys.platform,
                               "desktop_version": os.environ.get("VQS_DESKTOP_VERSION"),
                               "vqs_revision": os.environ.get("GITHUB_SHA"),
                               "steps": {}}
    steps = summary["steps"]
    out_path = Path(os.environ.get("PROBE_OUT", "desktop-probe.json"))
    written = False

    def finish() -> int:
        nonlocal written
        out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(json.dumps(summary, indent=2))
        written = True
        return 0

    try:
        return _run_probe(steps, finish)
    except Exception as exc:  # noqa: BLE001 - preserve diagnostics on crash
        steps["unhandled_error"] = {
            "type": type(exc).__name__,
            "detail": str(exc)[:500],
        }
        return 1
    finally:
        if not written:
            finish()


def _run_probe(steps: dict[str, Any], finish: Any) -> int:
    if os.name != "nt":
        steps["platform"] = "skipped: not Windows"
        return finish()
    import importlib.util

    # VQS must attest Desktop without optional third-party modules.
    steps["psutil_installed"] = importlib.util.find_spec("psutil") is not None
    cli = _bridge()
    steps["bridge_cli"] = bool(cli)
    if cli:
        steps["bridge_version"] = _run([cli, "--version"])[1].strip()[:80]
    work = Path(os.environ.get("RUNNER_TEMP", os.getcwd())) / "vqs-probe"
    if work.exists():
        shutil.rmtree(work)
    # Deliberately mixed casing: the OS keeps what was typed on the command
    # line, while Path.resolve() returns the on-disk casing.
    # Non-ASCII on purpose: proves UTF-8 process/UIA output end to end.
    project = work / "ContosoPřehledProbe"
    shutil.copytree(SOURCE, project)
    steps["report_metadata_before_save"] = _report_schema_snapshot(project)
    pbip = next(project.glob("*.pbip"))
    typed = str(pbip).replace("ContosoPřehledProbe", "contosopřehledprobe")
    steps["resolve_normalizes_case"] = str(Path(typed).resolve()) == str(pbip.resolve())
    if not cli:
        return finish()
    open_start = time.perf_counter()
    code, out, err = _run([cli, "open", typed], timeout=600)
    steps["open"] = {"rc": code, "stdout_tail": out[-400:], "stderr_tail": err[-400:]}
    entry: dict[str, Any] | None = None
    deadline = time.monotonic() + 900
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        last = _status(cli)
        instances = last.get("instances")
        if isinstance(instances, list):
            ready = [i for i in instances if isinstance(i, dict)
                     and i.get("bridgeStatus") == "connected"
                     and isinstance(i.get("pages"), list) and i["pages"]
                     and Path(str(i.get("currentFilePath", ""))).resolve() == pbip.resolve()]
            if ready:
                entry = ready[0]
                break
        time.sleep(15)
    steps["status_wait_seconds"] = round(900 - max(0, deadline - time.monotonic()))
    if entry is None:
        steps["ready"] = False
        steps["last_status"] = {k: last.get(k) for k in ("status", "error")}
        return finish()
    pid = int(entry["pid"])
    steps["ready"] = True
    steps["open_to_ready_seconds"] = round(time.perf_counter() - open_start, 4)
    steps["before_capture"] = _instance_summary(entry)
    sys.path.insert(0, str(ROOT))
    try:
        from vqs.powerbi.os_process import windows_process

        args = windows_process(pid)["cmdline"]
        launched = [a for a in args[1:] if a.lower().endswith(".pbip")]
        steps["os_pbip_args"] = len(launched)
        steps["os_command_line_has_typed_case"] = any(
            "contosopřehledprobe" in a for a in launched)
        steps["os_command_line_has_disk_case"] = any(
            "ContosoPřehledProbe" in a for a in launched)
        steps["non_ascii_path_intact"] = bool(launched) and "ř" in launched[0]
    except Exception as exc:  # noqa: BLE001 - report every refusal
        steps["os_process"] = f"{type(exc).__name__}: {exc}"[:300]
    # A freshly opened PBIP reports unsaved changes (observed on 2.159), so
    # the capture-flag question needs a clean baseline: perform the repo's
    # own witnessed native UIA Save on this disposable copy first.
    try:
        from vqs.powerbi.desktop_native_save import save_and_witness

        witness = save_and_witness(project, pid, disposable_root=work)
        steps["native_save"] = {
            "verified": witness.get("native_saved_source_verified"),
            "unsaved_before": witness.get("unsaved_before"),
            "unsaved_after": witness.get("unsaved_after"),
            "reason": str(witness.get("reason", ""))[:300]}
    except Exception as exc:  # noqa: BLE001 - report every refusal
        steps["native_save"] = {"verified": False,
                                "reason": f"{type(exc).__name__}: {exc}"[:400]}
    time.sleep(5)
    steps["report_metadata_after_save"] = _report_schema_snapshot(project)
    saved = _status(cli, pid)
    inst = saved.get("instances")
    if isinstance(inst, list) and inst:
        steps["after_native_save"] = _instance_summary(inst[0])
    report = next(project.glob("*.Report"))
    steps["paired_capture"] = benchmark_capture(cli, pid, project, report, work)
    finish()
    return int(steps["paired_capture"].get("status") != "measured"
               or steps["paired_capture"].get("reload", {}).get("status") != "same_pid_clean_source")


if __name__ == "__main__":
    raise SystemExit(main())
