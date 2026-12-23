"""Regression tests for the independent review of PR #122."""
from __future__ import annotations

import shutil
from pathlib import Path

from vqs import gate
from vqs.repair.decisions import decision_id, normalize_findings, subject_of
from vqs.repair.synthesize import synthesize_plan

REPORT = (Path(__file__).resolve().parents[1] / "examples" /
          "contoso-retail" / "Contoso Retail.Report")
OVERLAP = "layout.no_visual_overlap"


def _overlap_facts(page: str = "P1") -> dict:
    return {"rules": {
        OVERLAP: {"visuals": [
            {"page": page, "visual": "a", "x": 0, "y": 0, "width": 100, "height": 100},
            {"page": page, "visual": "b", "x": 10, "y": 10, "width": 100, "height": 100},
            {"page": page, "visual": "c", "x": 400, "y": 0, "width": 50, "height": 50},
            {"page": page, "visual": "d", "x": 440, "y": 10, "width": 50, "height": 50}]},
        "layout.visuals_within_page": {"pages": [
            {"page": page, "width": 1280, "height": 720}]}}}


def _overlap_finding(page: str = "P1") -> dict:
    return {"check": OVERLAP, "status": "fail", "detail": {"evidence": {"conflicts": [
        {"page": page, "visuals": ["a", "b"],
         "overlap": {"x": 10, "y": 10, "width": 90, "height": 90}},
        {"page": page, "visuals": ["c", "d"],
         "overlap": {"x": 440, "y": 10, "width": 10, "height": 40}}]}}}




def test_candidate_and_decision_share_page_scoped_subject() -> None:
    result = synthesize_plan([_overlap_finding()], _overlap_facts())
    (candidate,) = result["candidates"]
    assert subject_of(candidate) == f"{OVERLAP}|page=P1|pair=c+d"
    decision = next(d for d in result["decisions"]
                    if d["status"] == "needs_owner_decision")
    assert decision["subject"] == f"{OVERLAP}|page=P1|pair=a+b"


def test_same_pair_on_two_pages_gets_distinct_ids() -> None:
    first = subject_of({"check": OVERLAP, "page": "P1", "pair": ["a", "b"]})
    second = subject_of({"check": OVERLAP, "page": "P2", "pair": ["a", "b"]})
    assert first != second
    assert decision_id(first, "s" * 64) != decision_id(second, "s" * 64)


def test_envelope_findings_normalize_to_sealed_shape() -> None:
    sealed = _overlap_finding()
    envelope = {"check": sealed["check"], "status": "fail",
                "evidence_basis": sealed["detail"]}
    assert normalize_findings([envelope]) == [{**envelope, "detail": sealed["detail"]}]
    assert normalize_findings(None) == []


def test_gate_fails_closed_when_review_never_produced_findings(
        tmp_path: Path, monkeypatch) -> None:
    head = tmp_path / "head"
    shutil.copytree(REPORT.parent, head)

    def refused(*_args):
        return {"verdict": "blocked", "findings": [],
                "blocked_reasons": ["config refused"]}

    monkeypatch.setattr("vqs.pipeline.review_report", refused)
    result = gate.run(str(head / "Contoso Retail.Report"))
    assert result["verdict"] == "blocked"
    assert "config refused" in result["reason"]


def test_gate_reviews_baseline_with_the_head_config(tmp_path: Path,
                                                    monkeypatch) -> None:
    seen = []
    original = gate.evaluate

    def spy(report, model=None, config=None, **options):
        seen.append(config)
        return original(report, model, config, **options)

    monkeypatch.setattr(gate, "evaluate", spy)
    config = {"rules": {}, "marker": "strict"}
    gate.run(str(REPORT), baseline=REPORT, config=config)
    assert len(seen) == 2 and all(item is config for item in seen)








def test_text_mode_subprocesses_pin_an_encoding() -> None:
    """Node CLIs (Bridge, authoring, Modeling MCP) emit UTF-8; on Windows a
    text-mode subprocess without ``encoding=`` decodes with the locale code
    page and garbles non-ASCII PBIP paths. Proven on a real Desktop 2.159
    runner (folder ``ContosoPřehledProbe``)."""
    import ast

    # Native Windows tools / git with their own encodings, deliberately left.
    allowed = {("vqs/doctor.py", "_version"), ("vqs/doctor.py", "_desktop_process"),
               ("vqs/install.py", "git_sha")}
    root = Path(__file__).resolve().parents[1]
    offenders = []
    for path in sorted((root / "vqs").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for func in ast.walk(tree):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(func):
                if not (isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and node.func.attr in ("run", "Popen")
                        and getattr(node.func.value, "id", None) == "subprocess"):
                    continue
                kwargs = {kw.arg for kw in node.keywords}
                text = any(kw.arg == "text" and getattr(kw.value, "value", None) is True
                           for kw in node.keywords)
                rel = path.relative_to(root).as_posix()
                if text and "encoding" not in kwargs and (rel, func.name) not in allowed:
                    offenders.append(f"{rel}:{node.lineno} in {func.name}")
    assert offenders == []
