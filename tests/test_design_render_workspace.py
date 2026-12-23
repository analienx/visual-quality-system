"""Persistent render workspace: one Desktop window reused across candidates.

Synthetic Desktop/Bridge/model ports; real capture, observation and comparison
code. The fake window renders what it showed at its LAST open/reload, so a stale
reload is a real stale render, not an assertion shortcut.
"""
from __future__ import annotations

import json
import shutil

import pytest

from vqs.repair.runtime import BridgeUnavailable, LocalBridgePort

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










def _assert_held(world, session, first, result, reason, *, screenshots=True):
    assert result["decision"] == {"action": "hold_candidate", "reason": reason}, result
    if screenshots:
        assert world.requests == ["p1"], world.requests  # only the first candidate's capture
    assert session.report == first  # rollback: last verified candidate stays selected
    session._checked_observation(session.bundle, first, ("p1",), owned=True)






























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




















