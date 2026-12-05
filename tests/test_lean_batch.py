"""Measured batch path: full inventory twice, exact per-edit preconditions."""
from __future__ import annotations

import json

import pytest

from tests.test_repair_execute import VISUAL, _make_report, _plan
from vqs import pbir
from vqs.repair import execute


def _many_ops():
    plan = _plan()
    op = plan["operations"][0]
    plan["operations"] = [
        {**op, "old": f"{11+i}D", "value": f"{12+i}D"}
        for i in range(12)
    ]
    return plan


def test_local_scalar_batch_validates_whole_candidate_twice(tmp_path, monkeypatch):
    original = _make_report(tmp_path)
    before = execute.tree_digest(original)
    real = pbir.report_context
    calls = []

    def spy(*args, **kwargs):
        calls.append(args[0])
        return real(*args, **kwargs)

    monkeypatch.setattr(pbir, "report_context", spy)
    candidate = tmp_path / "candidate"
    result = execute.apply_plan(_many_ops(), str(original), str(candidate))
    assert result["verdict"] == "applied", result
    assert len(result["edits"]) == 12
    assert len(calls) == 2
    doc = json.loads((candidate / VISUAL).read_text(encoding="utf-8"))
    assert doc["visual"]["objects"]["labels"][0]["properties"]["fontSize"]["expr"]["Literal"]["Value"] == "23D"
    assert execute.tree_digest(original) == before


def test_stale_mid_batch_operation_drops_candidate(tmp_path):
    original = _make_report(tmp_path)
    before = execute.tree_digest(original)
    plan = _many_ops()
    plan["operations"][5]["old"] = "99D"
    candidate = tmp_path / "candidate"
    result = execute.apply_plan(plan, str(original), str(candidate))
    assert result["verdict"] == "blocked" and result["index"] == 5
    assert not candidate.exists()
    assert execute.tree_digest(original) == before


@pytest.mark.parametrize("kind", ["malformed", "changed-membership"])
def test_batch_final_inventory_refuses_late_damage(tmp_path, monkeypatch, kind):
    original = _make_report(tmp_path)
    before = execute.tree_digest(original)
    candidate = tmp_path / "candidate"
    real = execute._apply_op
    calls = 0

    def mutate(*args, **kwargs):
        nonlocal calls
        result = real(*args, **kwargs)
        calls += 1
        if calls == 12:
            if kind == "malformed":
                (candidate / "definition/report.json").write_text("{", encoding="utf-8")
            else:
                extra = candidate / "definition/pages/P1/visuals/other/visual.json"
                extra.parent.mkdir()
                doc = json.loads((candidate / VISUAL).read_text(encoding="utf-8"))
                doc["name"] = "other"
                extra.write_text(json.dumps(doc), encoding="utf-8")
        return result

    monkeypatch.setattr(execute, "_apply_op", mutate)
    result = execute.apply_plan(_many_ops(), str(original), str(candidate))
    assert result["verdict"] == "blocked", result
    assert not candidate.exists()
    assert execute.tree_digest(original) == before


def test_local_write_readback_refuses_corruption(tmp_path, monkeypatch):
    original = _make_report(tmp_path)
    candidate = tmp_path / "candidate"
    before = execute.tree_digest(original)
    real = execute._write_json

    def corrupt(path, doc):
        real(path, doc)
        if path.name == "visual.json":
            actual = json.loads(path.read_text(encoding="utf-8"))
            actual["position"]["height"] += 1
            path.write_text(json.dumps(actual), encoding="utf-8")

    monkeypatch.setattr(execute, "_write_json", corrupt)
    result = execute.apply_plan(_many_ops(), str(original), str(candidate))
    assert result["verdict"] == "blocked", result
    assert not candidate.exists()
    assert execute.tree_digest(original) == before


@pytest.mark.parametrize("when", [0,5])
def test_valid_unplanned_target_edit_before_bind_is_not_absorbed(tmp_path, monkeypatch, when):
    original = _make_report(tmp_path)
    before = execute.tree_digest(original)
    candidate = tmp_path / "candidate"
    real = execute._apply_op
    calls = 0

    def mutate(*args, **kwargs):
        nonlocal calls
        if calls == when:
            path = candidate / VISUAL
            doc = json.loads(path.read_text(encoding="utf-8"))
            doc["position"]["height"] += 1
            path.write_text(json.dumps(doc), encoding="utf-8")
        calls += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(execute, "_apply_op", mutate)
    result = execute.apply_plan(_many_ops(), str(original), str(candidate))
    assert result["verdict"] == "blocked"
    assert result["index"] == when
    assert "outside authorized writes" in result["reason"]
    assert not candidate.exists()
    assert execute.tree_digest(original) == before


def test_single_op_retains_legacy_inventory_route(tmp_path, monkeypatch):
    original = _make_report(tmp_path)
    seen = []
    real = execute._apply_op

    def spy(*args, **kwargs):
        seen.append(kwargs.get("expected_tree"))
        return real(*args, **kwargs)

    monkeypatch.setattr(execute, "_apply_op", spy)
    result = execute.apply_plan(_plan(), str(original), str(tmp_path / "candidate"))
    assert result["verdict"] == "applied"
    assert seen == [None]
