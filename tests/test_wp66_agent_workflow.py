"""End-to-end default agent workflow controls, not native acceptance."""
from __future__ import annotations

import json

import pytest

from tests.test_v041_stabilization import _single_page_report
from tests.test_wp59_spacing_repair import _visual
from vqs.cli import main
from vqs.pbir import source_digest


def _report(root, delta=6):
    return _single_page_report(root, (280, 300), {
        "a": _visual("a", 20, 20, 100, 100),
        "b": _visual("b", 144, 20, 100, 100 + delta),
    })


def test_preflight_report_out_preserves_exact_private_reason(tmp_path,capsys):
    bad=tmp_path/"bad.json"
    bad.write_text("{",encoding="utf-8")
    report=_report(tmp_path)
    out=tmp_path/"private.json"
    rc=main(["fix",str(report),"--config",str(bad),"--run-root",str(tmp_path/"runs"),
             "--report-out",str(out)])
    compact=json.loads(capsys.readouterr().out)
    assert rc == 2 and compact["reason_code"]=="preflight_blocked"
    full=json.loads(out.read_text(encoding="utf-8"))
    assert full["blocked_reasons"]
    assert full["verdict"]=="blocked"
    assert compact["result_ref"] is None


@pytest.mark.parametrize("where", ["existing","inside-source","missing-parent"])
def test_report_out_refuses_overwrite_or_source_write_before_run(tmp_path,capsys,where):
    report=_report(tmp_path)
    before=source_digest(report)
    if where=="existing":
        target=tmp_path/"existing.json"
        target.write_text("KEEP",encoding="utf-8")
    elif where=="inside-source":
        target=report/"new-private-evidence.json"
    else:
        target=tmp_path/"missing"/"result.json"
    root=tmp_path/"runs"
    rc=main(["fix",str(report),"--authoring-backend","direct","--run-root",str(root),
             "--run-id","must-not-run","--report-out",str(target)])
    assert rc==2
    assert not (root/"must-not-run").exists()
    assert source_digest(report)==before
    assert target.read_text(encoding="utf-8")=="KEEP" if where=="existing" else not target.exists()
    assert json.loads(capsys.readouterr().out)["verdict"]=="blocked"


def test_export_race_preserves_completed_receipt(tmp_path, capsys, monkeypatch):
    from vqs import coordinator
    report = _report(tmp_path)
    out = tmp_path / "private.json"
    actual = coordinator.run_workflow
    captured_result = {}

    def race(**kwargs):
        result = actual(**kwargs)
        captured_result.update(result)
        out.write_text("KEEP", encoding="utf-8")
        return result

    monkeypatch.setattr(coordinator, "run_workflow", race)
    rc = main(["fix", str(report), "--authoring-backend", "direct",
               "--run-root", str(tmp_path / "runs"), "--run-id", "race",
               "--report-out", str(out)])
    captured = capsys.readouterr()
    compact = json.loads(captured.out)
    assert rc == 2
    assert compact["status"] == "verified"
    assert compact["verdict"] == captured_result["verdict"]
    assert compact["result_ref"] == captured_result["result_ref"]
    assert compact["result_ref"] is not None
    assert out.read_text(encoding="utf-8") == "KEEP"
    assert "private report export failed" in captured.err
