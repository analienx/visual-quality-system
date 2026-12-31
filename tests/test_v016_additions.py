"""v0.16.0 additions: Desktop UIA visual error detection, dark-mode surface/label/panel fixes, and enriched check --ask."""
from __future__ import annotations

import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from tests.test_check import column, visual
from tests.test_reach import number, of, report  # noqa: F401 - fixtures
from tests.test_review_findings import _fill, _lit, _page, _restyle, _slot
from tests.test_trail import add, show
from tests.test_v09_features import FakeDesktop, closed, fake_microsoft, project  # noqa: F401 - fixtures
from vqs import colours, look
from vqs.check import QUESTION, question, sheet
from vqs.theme import contrast_ratio


def _doc(folder: Path, name: str) -> dict:
    return json.loads(next(f for f in folder.rglob("visual.json") if f.parent.name == name).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- Pillar 1: vqs look UIA visual error detection

class UIAFakeDesktop(FakeDesktop):
    """Fake Desktop bridge with injectable Windows UI Automation error payload."""

    def __init__(self, payloads: list[dict], **kwargs):
        super().__init__(**kwargs)
        self._payloads = list(payloads)

    def visual_errors(self, pid: int, pages: dict) -> dict:
        assert pid == 100 + len(self.opened)
        return self._payloads.pop(0) if self._payloads else {"ok": True, "pages": []}


def test_look_reports_desktop_visual_errors_and_passes_clean_pages(project, tmp_path, closed):  # noqa: F811
    broken_port = UIAFakeDesktop([{
        "ok": True,
        "pages": [
            {"name": "Executive overview", "checked": True, "errors": [
                {"visual": "Sales", "message": "Something's wrong with one or more fields."},
                {"visual": "Sales", "message": "Something's wrong with one or more fields."},  # duplicate deduped
            ]},
            {"name": "Products & brands", "checked": True, "errors": []},
        ],
    }])
    res = look.look(project, None, tmp_path / "broken", ["Executive overview", "Products & brands"], port=broken_port)
    assert res["verdict"] == "needs_review" and "visual_errors" in res["reason"]
    by_name = {p["name"]: p for p in res["pages"]}
    assert by_name["Executive overview"]["visual_errors"] == ["“Sales”: Something's wrong with one or more fields."]
    assert "visual_errors" not in by_name["Products & brands"]
    html = Path(res["html"]).read_text(encoding="utf-8")
    assert "Visual errors in Power BI Desktop" in html and "Something&#x27;s wrong" in html

    # Negative control: clean UIA report passes with zero errors and zero notes
    clean_port = UIAFakeDesktop([{
        "ok": True,
        "pages": [
            {"name": "Executive overview", "checked": True, "errors": []},
            {"name": "Products & brands", "checked": True, "errors": []},
        ],
    }])
    ok = look.look(project, None, tmp_path / "clean", ["Executive overview", "Products & brands"], port=clean_port)
    assert ok["verdict"] == "pass" and ok["notes"] == []
    assert all("visual_errors" not in p for p in ok["pages"])


def test_look_baseline_keeps_before_and_after_visual_errors(project, tmp_path, closed):  # noqa: F811
    head = tmp_path / "head"
    shutil.copytree(project, head, ignore=shutil.ignore_patterns(".pbi"))
    port = UIAFakeDesktop([
        {"ok": True, "pages": [{"name": "Executive overview", "checked": True, "errors": [
            {"visual": "Old card", "message": "Pre-existing error"}]}]},
        {"ok": True, "pages": [{"name": "Executive overview", "checked": True, "errors": [
            {"visual": "New card", "message": "Can't display this visual"}]}]},
    ])
    res = look.look(head, project, tmp_path / "out", ["Executive overview"], port=port)
    assert res["verdict"] == "needs_review"
    row = res["pages"][0]
    assert row["visual_errors_before"] == ["“Old card”: Pre-existing error"]
    assert row["visual_errors"] == ["“New card”: Can't display this visual"]


@pytest.mark.parametrize("raw, expect_note", [
    (None, "malformed data"),
    ([], "malformed data"),
    (7, "malformed data"),
    ({"ok": False, "reason": "no canvas"}, "did not run: no canvas"),
    ({"ok": True, "pages": "bad"}, "malformed page list"),
    ({"ok": True, "pages": []}, "did not return a result"),
    ({"ok": True, "pages": [{"name": "Overview", "checked": False, "reason": "tab not found"}]}, "tab not found"),
    ({"ok": True, "pages": [{"name": "Overview", "checked": True, "errors": "bad"}]}, "malformed error list"),
])
def test_parse_uia_errors_malformed_and_unchecked_inputs(raw, expect_note):
    found, notes = look._parse_uia_errors(raw, {"p1": {"name": "Overview"}})
    assert found == {} and any(expect_note in n for n in notes), notes


def test_parse_uia_errors_formats_untitled_and_flags_malformed_entries():
    raw = {"ok": True, "pages": [{"name": "Overview", "checked": True, "errors": [
        123, {"visual": "", "message": ""}, {"visual": "", "message": "Can't display this visual"},
        {"visual": "KPI", "message": ""},
    ]}]}
    found, notes = look._parse_uia_errors(raw, {"p1": {"name": "Overview"}})
    assert found == {"p1": ["Can't display this visual", "“KPI”: visual error"]}
    assert any("malformed error entry" in n for n in notes), notes


@pytest.mark.parametrize("payload, expect_note", [
    ({"ok": "yes", "pages": [{"name": "Overview", "checked": True, "errors": []}]}, "malformed status"),
    ({"pages": [{"name": "Overview", "checked": True, "errors": []}]}, "malformed status"),
    ({"ok": True, "pages": [123, {"name": "Overview", "checked": True, "errors": []}]}, "malformed page entry"),
    ({"ok": True, "pages": [{"name": "Overview", "checked": True, "errors": [123]}]}, "malformed error entry"),
    ({"ok": True, "pages": [{"name": "Overview", "checked": True, "errors": [{"visual": "", "message": ""}]}]}, "malformed error entry"),
    ({"ok": True, "pages": [{"name": "Overview", "checked": True, "errors": [{"visual": 5, "message": None}]}]}, "malformed error entry"),
    ({"ok": True, "pages": [
        {"name": "Overview", "checked": True, "errors": [{"visual": "A", "message": "Broken"}]},
        {"name": "Overview", "checked": True, "errors": []},
    ]}, "duplicate page results"),
])
def test_parse_uia_errors_rejects_malformed_status_duplicates_and_bad_error_items(payload, expect_note):
    found, notes = look._parse_uia_errors(payload, {"p1": {"name": "Overview"}})
    assert any(expect_note in n for n in notes), (found, notes)
    if expect_note == "duplicate page results":
        assert found == {"p1": ["“A”: Broken"]}


def test_look_fails_closed_on_malformed_uia_status_and_duplicate_pages(project, tmp_path, closed):  # noqa: F811
    for tag, payload in (
        ("bad_ok", {"ok": "yes", "pages": [{"name": "Executive overview", "checked": True, "errors": []}]}),
        ("bad_err", {"ok": True, "pages": [{"name": "Executive overview", "checked": True, "errors": [123]}]}),
        ("dup_page", {"ok": True, "pages": [
            {"name": "Executive overview", "checked": True, "errors": [{"visual": "Sales", "message": "Broken"}]},
            {"name": "Executive overview", "checked": True, "errors": []},
        ]}),
    ):
        res = look.look(project, None, tmp_path / tag, ["Executive overview"], port=UIAFakeDesktop([payload]))
        assert res["verdict"] == "needs_review", (tag, res)


def test_uia_visual_errors_handles_timeout_failure_and_bad_json(monkeypatch):
    pages = {f"p{i}": {"name": f"Page {i}"} for i in range(1, 7)}
    seen = {}
    monkeypatch.setattr(look, "_is_windows", lambda: True)

    def boom_timeout(*a, **k):
        seen["timeout"] = k.get("timeout")
        raise subprocess.TimeoutExpired(cmd="powershell.exe", timeout=5)

    monkeypatch.setattr(look.subprocess, "run", boom_timeout)
    found, notes = look._uia_visual_errors(1234, pages)
    assert found == {} and any("timed out" in n for n in notes)
    assert seen["timeout"] >= 20 + 8 * len(pages)

    monkeypatch.setattr(look.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a[0], 1, "", "denied"))
    found, notes = look._uia_visual_errors(1234, pages)
    assert found == {} and any("failed" in n for n in notes)

    monkeypatch.setattr(look.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a[0], 0, "{not json", ""))
    found, notes = look._uia_visual_errors(1234, pages)
    assert found == {} and any("invalid JSON" in n for n in notes)


def test_look_fails_closed_when_uia_check_cannot_verify_pages(project, tmp_path, closed):  # noqa: F811
    for payload, fragment in (
        ({"ok": False, "reason": "no canvas"}, "no canvas"),
        ({"ok": True, "pages": [{"name": "Executive overview", "checked": False, "reason": "tab not found"}]}, "tab not found"),
    ):
        port = UIAFakeDesktop([payload])
        res = look.look(project, None, tmp_path / fragment.replace(" ", "_"), ["Executive overview"], port=port)
        assert res["verdict"] == "needs_review"
        assert "visual error check" in (res.get("reason") or "")
        assert any(fragment in n for n in res["notes"]), res["notes"]


def test_uia_script_prefers_error_overlay_and_ignores_subtitles():
    script = look._UIA_SCRIPT
    assert "visualTitle|subTitle" in script
    assert "$tabElements.Count -le 1" not in script
    extract_block = script.split("if ($hasErr)", 1)[1]
    assert "$errEls" in extract_block
    assert extract_block.index("foreach ($t in $errTexts)") < extract_block.index(r"visual error:\s*(.+)$")
    assert extract_block.index(r"visual error:\s*(.+)$") < extract_block.index("foreach ($t in $texts)")


def test_uia_tab_selection_never_certifies_missing_or_unmatched_page():
    if look.os.name != "nt":
        pytest.skip("PowerShell check runs on Windows")
    # Extract exact tab-matching if/elseif/else branch from _UIA_SCRIPT and execute with 0 tabs & 1 unmatched tab
    marker = "if ($tabElements.ContainsKey($pageName))"
    branch = look._UIA_SCRIPT.split(marker, 1)[1].split("if ($checked)", 1)[0]
    ps = (
        "$out = @()\n"
        "foreach ($case in @(@{tabs=@{}; page='Overview'}, @{tabs=@{'Other'='x'}; page='Overview'})) {\n"
        "  $tabElements = $case.tabs; $pageName = $case.page; $checked = $false; $reason = ''\n"
        f"  {marker}{branch}\n"
        "  $out += [pscustomobject]@{ checked = $checked; reason = $reason }\n"
        "}\n"
        "$out | ConvertTo-Json -Compress\n"
    )
    proc = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
                          capture_output=True, text=True, encoding="utf-8", check=True, timeout=15)
    rows = json.loads(proc.stdout)
    assert len(rows) == 2 and all(r["checked"] is False and r["reason"] for r in rows), rows


def test_uia_canvas_inspection_tracks_failures_and_expected_visuals(project):  # noqa: F811
    pages = look._pages(project / "Contoso Retail.Report")
    assert all(info.get("visuals", 0) > 0 for info in pages.values()), pages
    assert "$inspectFailures" in look._UIA_SCRIPT and "$inspectedVisuals" in look._UIA_SCRIPT
    if look.os.name != "nt":
        return
    # Execute the exact if ($checked) canvas inspection block from _UIA_SCRIPT against simulated UIA objects
    block = look._UIA_SCRIPT.split("if ($checked)", 1)[1].split("$results +=", 1)[0]
    ps = (
        "Add-Type -AssemblyName UIAutomationClient\n"
        "Add-Type -AssemblyName UIAutomationTypes\n"
        "function Make-List($items) {\n"
        "  $obj = New-Object PSObject\n"
        "  $obj | Add-Member NoteProperty _items @($items)\n"
        "  $obj | Add-Member ScriptProperty Count { $this._items.Count }\n"
        "  $obj | Add-Member ScriptMethod Item { param($idx) $this._items[$idx] }\n"
        "  return $obj\n"
        "}\n"
        "function Make-El($cls, $ct, $name, $hlp, $kids, $boomFind) {\n"
        "  $cur = [pscustomobject]@{ ClassName=$cls; ControlType=[pscustomobject]@{ ProgrammaticName=$ct }; Name=$name; HelpText=$hlp }\n"
        "  $el = New-Object PSObject\n"
        "  $el | Add-Member NoteProperty Current $cur\n"
        "  $el | Add-Member NoteProperty _kids $kids\n"
        "  $el | Add-Member NoteProperty _boom $boomFind\n"
        "  $el | Add-Member ScriptMethod FindAll { param($s, $c) if ($this._boom) { throw 'COM error' }; Make-List $this._kids }\n"
        "  return $el\n"
        "}\n"
        "$script:curCanvas = $null\n"
        "function Find-Canvas($w) { return $script:curCanvas }\n"
        "$errKid = Make-El 'errorSpan' 'ControlType.Text' 'Broken field' '' @() $false\n"
        "$brokenVc = Make-El 'visualContainer' 'ControlType.Group' 'Sales. Visual error: Broken field' '' @($errKid) $false\n"
        "$boomVc = Make-El 'visualContainer' 'ControlType.Group' 'Sales' '' @() $true\n"
        "$cases = @(\n"
        "  @{ name='broken'; canvas=(Make-El 'displayAreaContainer' 'ControlType.Pane' '' '' @($brokenVc) $false); expected=1 },\n"
        "  @{ name='throws'; canvas=(Make-El 'displayAreaContainer' 'ControlType.Pane' '' '' @($boomVc) $false); expected=1 },\n"
        "  @{ name='empty_populated'; canvas=(Make-El 'displayAreaContainer' 'ControlType.Pane' '' '' @() $false); expected=2 },\n"
        "  @{ name='empty_blank'; canvas=(Make-El 'displayAreaContainer' 'ControlType.Pane' '' '' @() $false); expected=0 }\n"
        ")\n"
        "$out = @()\n"
        "foreach ($cs in $cases) {\n"
        "  $pageName = 'Overview'; $checked = $true; $reason = ''; $errors = @(); $mainWin = 'w'\n"
        "  $req = [pscustomobject]@{ expected_visuals = [pscustomobject]@{ Overview = $cs.expected }; retry_ms = 0 }\n"
        "  $script:curCanvas = $cs.canvas\n"
        f"  if ($checked){block}\n"
        "  $out += [pscustomobject]@{ case=$cs.name; checked=$checked; reason=$reason; errors=@($errors) }\n"
        "}\n"
        "$out | ConvertTo-Json -Depth 6 -Compress\n"
    )
    proc = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
                          capture_output=True, text=True, encoding="utf-8", check=True, timeout=15)
    by_case = {r["case"]: r for r in json.loads(proc.stdout)}
    assert by_case["broken"]["checked"] is True and len(by_case["broken"]["errors"]) == 1
    assert by_case["throws"]["checked"] is False and by_case["throws"]["reason"]
    assert by_case["empty_populated"]["checked"] is False and by_case["empty_populated"]["reason"]
    assert by_case["empty_blank"]["checked"] is True and by_case["empty_blank"]["errors"] == []


def test_uia_partial_accessibility_tree_and_dotnet_property_getter_failures(project):  # noqa: F811
    if look.os.name != "nt":
        return
    block = look._UIA_SCRIPT.split("if ($checked)", 1)[1].split("$results +=", 1)[0]
    ps = (
        "Add-Type -AssemblyName UIAutomationClient\n"
        "Add-Type -AssemblyName UIAutomationTypes\n"
        "Add-Type @'\n"
        "using System;\n"
        "public class VqsCt { public string ProgrammaticName { get; set; } }\n"
        "public class VqsInfo {\n"
        "    public string _cls; public string _name; public string _hlp; public VqsCt _ct;\n"
        "    public bool _boomCls; public bool _boomName; public bool _boomHlp; public bool _boomCt;\n"
        "    public string ClassName { get { if (_boomCls) throw new InvalidOperationException(\"cls-boom\"); return _cls; } }\n"
        "    public string Name { get { if (_boomName) throw new InvalidOperationException(\"name-boom\"); return _name; } }\n"
        "    public string HelpText { get { if (_boomHlp) throw new InvalidOperationException(\"hlp-boom\"); return _hlp; } }\n"
        "    public VqsCt ControlType { get { if (_boomCt) throw new InvalidOperationException(\"ct-boom\"); return _ct; } }\n"
        "}\n"
        "public class VqsList {\n"
        "    private VqsEl[] _items;\n"
        "    public VqsList(VqsEl[] items) { _items = items ?? new VqsEl[0]; }\n"
        "    public int Count { get { return _items.Length; } }\n"
        "    public VqsEl Item(int i) { return _items[i]; }\n"
        "}\n"
        "public class VqsEl {\n"
        "    public VqsInfo _cur; public VqsEl[] _kids;\n"
        "    public VqsInfo Current { get { return _cur; } }\n"
        "    public VqsList FindAll(object s, object c) { return new VqsList(_kids); }\n"
        "}\n"
        "'@\n"
        "function Make-Clr($cls, $ct, $name, $hlp, $kids, $bCls, $bName, $bHlp, $bCt) {\n"
        "  $info = New-Object VqsInfo\n"
        "  $info._cls = $cls; $info._name = $name; $info._hlp = $hlp\n"
        "  $info._ct = if ($null -ne $ct) { $c = New-Object VqsCt; $c.ProgrammaticName = $ct; $c } else { $null }\n"
        "  $info._boomCls = $bCls; $info._boomName = $bName; $info._boomHlp = $bHlp; $info._boomCt = $bCt\n"
        "  $el = New-Object VqsEl; $el._cur = $info; $el._kids = [VqsEl[]]@($kids)\n"
        "  return $el\n"
        "}\n"
        "$script:curCanvas = $null\n"
        "function Find-Canvas($w) { return $script:curCanvas }\n"
        "$okKid = Make-Clr 'visualTitle' 'ControlType.Text' 'Sales' '' @() $false $false $false $false\n"
        "$okVc = Make-Clr 'visualContainer' 'ControlType.Group' 'Sales' '' @($okKid) $false $false $false $false\n"
        "$boomNameVc = Make-Clr 'visualContainer' 'ControlType.Group' '' '' @() $false $true $false $false\n"
        "$boomClsVc = Make-Clr '' 'ControlType.Group' '' '' @() $true $false $false $false\n"
        "$boomKidHlp = Make-Clr 'visualTitle' 'ControlType.Text' 'Sales' '' @() $false $false $true $false\n"
        "$vcWithBoomKid = Make-Clr 'visualContainer' 'ControlType.Group' 'Sales' '' @($boomKidHlp) $false $false $false $false\n"
        "$nullCtKid = Make-Clr 'visualTitle' $null 'Sales' '' @() $false $false $false $false\n"
        "$vcWithNullCt = Make-Clr 'visualContainer' 'ControlType.Group' 'Sales' '' @($nullCtKid) $false $false $false $false\n"
        "$cases = @(\n"
        "  @{ name='full_ok'; canvas=(Make-Clr 'displayAreaContainer' 'ControlType.Pane' '' '' @($okVc) $false $false $false $false); expected=1 },\n"
        "  @{ name='partial_tree'; canvas=(Make-Clr 'displayAreaContainer' 'ControlType.Pane' '' '' @($okVc) $false $false $false $false); expected=2 },\n"
        "  @{ name='dotnet_name_throws'; canvas=(Make-Clr 'displayAreaContainer' 'ControlType.Pane' '' '' @($boomNameVc) $false $false $false $false); expected=1 },\n"
        "  @{ name='dotnet_cls_throws'; canvas=(Make-Clr 'displayAreaContainer' 'ControlType.Pane' '' '' @($boomClsVc) $false $false $false $false); expected=1 },\n"
        "  @{ name='dotnet_kid_hlp_throws'; canvas=(Make-Clr 'displayAreaContainer' 'ControlType.Pane' '' '' @($vcWithBoomKid) $false $false $false $false); expected=1 },\n"
        "  @{ name='null_control_type'; canvas=(Make-Clr 'displayAreaContainer' 'ControlType.Pane' '' '' @($vcWithNullCt) $false $false $false $false); expected=1 }\n"
        ")\n"
        "$out = @()\n"
        "foreach ($cs in $cases) {\n"
        "  $pageName = 'Overview'; $checked = $true; $reason = ''; $errors = @(); $mainWin = 'w'\n"
        "  $req = [pscustomobject]@{ expected_visuals = [pscustomobject]@{ Overview = $cs.expected }; retry_ms = 0 }\n"
        "  $script:curCanvas = $cs.canvas\n"
        f"  if ($checked){block}\n"
        "  $out += [pscustomobject]@{ case=$cs.name; checked=$checked; reason=$reason; errors=@($errors) }\n"
        "}\n"
        "$out | ConvertTo-Json -Depth 6 -Compress\n"
    )
    proc = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
                          capture_output=True, text=True, encoding="utf-8", check=True, timeout=20)
    by_case = {r["case"]: r for r in json.loads(proc.stdout)}
    assert by_case["full_ok"]["checked"] is True and by_case["full_ok"]["errors"] == []
    assert by_case["partial_tree"]["checked"] is False and "1 of 2" in by_case["partial_tree"]["reason"]
    for key in ("dotnet_name_throws", "dotnet_cls_throws", "dotnet_kid_hlp_throws", "null_control_type"):
        assert by_case[key]["checked"] is False and by_case[key]["reason"], (key, by_case[key])


@pytest.mark.parametrize("raw_visual", ["[]", "null", '{"visual": []}', "{}", "{not json", '{"visual": {}, "isHidden": "yes"}'])
def test_malformed_visual_metadata_blocks_instead_of_blank_page(project, tmp_path, monkeypatch, raw_visual):  # noqa: F811
    from vqs.mcp.server import _dispatch

    monkeypatch.setattr(look, "_is_windows", lambda: True)
    copy = tmp_path / "malformed_proj"
    shutil.copytree(project, copy)
    rep = copy / "Contoso Retail.Report"
    first_page = next((rep / "definition" / "pages").glob("*/page.json")).parent
    for vf in (first_page / "visuals").glob("*/visual.json"):
        vf.unlink()
    bad_dir = first_page / "visuals" / "bad1"
    bad_dir.mkdir(parents=True, exist_ok=True)
    (bad_dir / "visual.json").write_text(raw_visual, encoding="utf-8")
    with pytest.raises(ValueError, match="malformed visual.json"):
        look._pages(rep)
    mcp_res = _dispatch("vqs_look", {"report_dir": str(rep)})
    assert mcp_res["verdict"] == "blocked" and any("malformed visual.json" in r for r in mcp_res["blocked_reasons"])


def test_uia_loading_visual_retries_and_fails_closed_if_still_loading():
    if look.os.name != "nt":
        return
    block = look._UIA_SCRIPT.split("if ($checked)", 1)[1].split("$results +=", 1)[0]
    ps = (
        "Add-Type -AssemblyName UIAutomationClient\n"
        "Add-Type -AssemblyName UIAutomationTypes\n"
        "function Make-List($items) {\n"
        "  $obj = New-Object PSObject\n"
        "  $obj | Add-Member NoteProperty _items @($items)\n"
        "  $obj | Add-Member ScriptProperty Count { $this._items.Count }\n"
        "  $obj | Add-Member ScriptMethod Item { param($idx) $this._items[$idx] }\n"
        "  return $obj\n"
        "}\n"
        "function Make-El($cls, $ct, $name, $hlp, $kids) {\n"
        "  $cur = [pscustomobject]@{ ClassName=$cls; ControlType=[pscustomobject]@{ ProgrammaticName=$ct }; Name=$name; HelpText=$hlp }\n"
        "  $el = New-Object PSObject\n"
        "  $el | Add-Member NoteProperty Current $cur\n"
        "  $el | Add-Member NoteProperty _kids $kids\n"
        "  $el | Add-Member ScriptMethod FindAll { param($s, $c) Make-List $this._kids }\n"
        "  return $el\n"
        "}\n"
        "$okKid = Make-El 'visualTitle' 'ControlType.Text' 'Sales' '' @()\n"
        "$okVc = Make-El 'visualContainer' 'ControlType.Group' 'Sales' '' @($okKid)\n"
        "$offLoadKid = Make-El '' 'ControlType.Group' '' 'Visuals are loading...' @()\n"
        "$offLoadKid.Current | Add-Member NoteProperty IsOffscreen $true\n"
        "$offLoadVc = Make-El 'visualContainer' 'ControlType.Group' 'Sales' '' @($okKid, $offLoadKid)\n"
        "$loadKid = Make-El 'loadingText' 'ControlType.Text' 'Visuals are loading...' '' @()\n"
        "$loadVc = Make-El 'visualContainer' 'ControlType.Group' 'Margin' '' @($loadKid)\n"
        "$errKid = Make-El 'errorSpan' 'ControlType.Text' 'Broken field' '' @()\n"
        "$errVc = Make-El 'visualContainer' 'ControlType.Group' 'Profit. Visual error: Broken field' '' @($errKid)\n"
        "$script:seq = @(); $script:calls = 0\n"
        "function Find-Canvas($w) {\n"
        "  $idx = [Math]::Min($script:calls, $script:seq.Count - 1)\n"
        "  $script:calls += 1\n"
        "  return $script:seq[$idx]\n"
        "}\n"
        "$cLoad = Make-El 'displayAreaContainer' 'ControlType.Pane' '' '' @($okVc, $loadVc)\n"
        "$cReady = Make-El 'displayAreaContainer' 'ControlType.Pane' '' '' @($okVc, $offLoadVc)\n"
        "$cErrLoad = Make-El 'displayAreaContainer' 'ControlType.Pane' '' '' @($errVc, $loadVc)\n"
        "$cases = @(\n"
        "  @{ name='offscreen_placeholder'; seq=@($cReady); expected=2 },\n"
        "  @{ name='stuck_loading'; seq=@($cLoad); expected=2 },\n"
        "  @{ name='transient_loading'; seq=@($cLoad, $cReady); expected=2 },\n"
        "  @{ name='broken_and_loading'; seq=@($cErrLoad); expected=2 }\n"
        ")\n"
        "$out = @()\n"
        "foreach ($cs in $cases) {\n"
        "  $pageName = 'Overview'; $checked = $true; $reason = ''; $errors = @(); $mainWin = 'w'\n"
        "  $req = [pscustomobject]@{ expected_visuals = [pscustomobject]@{ Overview = $cs.expected }; retry_ms = 0 }\n"
        "  $script:seq = $cs.seq; $script:calls = 0\n"
        f"  if ($checked){block}\n"
        "  $out += [pscustomobject]@{ case=$cs.name; checked=$checked; reason=$reason; calls=$script:calls; errors=@($errors) }\n"
        "}\n"
        "$out | ConvertTo-Json -Depth 6 -Compress\n"
    )
    proc = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
                          capture_output=True, text=True, encoding="utf-8", check=True, timeout=15)
    by_case = {r["case"]: r for r in json.loads(proc.stdout)}
    assert by_case["offscreen_placeholder"]["checked"] is True and by_case["offscreen_placeholder"]["calls"] == 1
    assert by_case["stuck_loading"]["checked"] is False and "still loading" in by_case["stuck_loading"]["reason"]
    assert by_case["stuck_loading"]["calls"] == 4
    assert by_case["transient_loading"]["checked"] is True and by_case["transient_loading"]["calls"] == 2
    assert by_case["broken_and_loading"]["checked"] is False and len(by_case["broken_and_loading"]["errors"]) == 1


def test_duplicate_visual_ids_block_instead_of_overwriting_coverage(project, tmp_path, monkeypatch):  # noqa: F811
    from vqs.mcp.server import _dispatch

    monkeypatch.setattr(look, "_is_windows", lambda: True)
    copy = tmp_path / "dup_proj"
    shutil.copytree(project, copy)
    rep = copy / "Contoso Retail.Report"
    first_page = next((rep / "definition" / "pages").glob("*/page.json")).parent
    for vf in (first_page / "visuals").glob("*/visual.json"):
        vf.unlink()
    for folder, hidden in (("v1", False), ("v2", True)):
        d = first_page / "visuals" / folder
        d.mkdir(parents=True, exist_ok=True)
        (d / "visual.json").write_text(json.dumps({"name": "same_id", "visual": {"visualType": "card"}, "isHidden": hidden}), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate visual id"):
        look._pages(rep)
    mcp_res = _dispatch("vqs_look", {"report_dir": str(rep)})
    assert mcp_res["verdict"] == "blocked" and any("duplicate visual id" in r for r in mcp_res["blocked_reasons"])


# ---------------------------------------------------------------- Pillar 2: dark-mode surfaces, panels, and inherited bar labels

def test_fluent_action_button_title_stays_readable_on_theme_fill(tmp_path, monkeypatch):
    btn = {"visual": {
        "objects": {"icon": [{"properties": {"shapeType": _lit("'blank'")}, "selector": {"id": "default"}}]},
        "visualContainerObjects": {"title": [{"properties": {
            "show": _lit("true"), "text": _lit("'PIE'"), "fontColor": _slot(6)}}]},
    }}
    built = _page(tmp_path / "a", {}, ("btn", "actionButton", 1, btn))
    rjson = built / "definition" / "report.json"
    doc = json.loads(rjson.read_text(encoding="utf-8"))
    doc["themeCollection"]["baseTheme"] = {**(doc["themeCollection"].get("baseTheme") or {}), "name": "Fluent2-CY26SU10"}
    rjson.write_text(json.dumps(doc), encoding="utf-8")
    copy = _restyle(built, tmp_path / "out", monkeypatch, "--brand", "#0B5FFF,#FF7A00", mode="dark")
    theme = colours.tokens(copy)
    assert theme["fills"].get("actionButton") == "#0B5FFF"
    assert colours._surface(_doc(copy, "btn"), theme) == (True, "#0B5FFF")
    rows = [both for (_, name, _), both in colours.report_text(copy).items() if name == "btn"]
    assert rows and all(contrast_ratio(*both) >= 4.5 for both in rows), rows


def test_default_filled_shape_is_surface_and_line_or_off_shape_is_not(tmp_path):
    filled = {"visual": {"objects": {"shape": [{"properties": {"tileShape": _lit("'rectangle'")}}]}}}
    line = {"visual": {"objects": {"shape": [{"properties": {"tileShape": _lit("'line'")}}]}}}
    off = {"visual": {"objects": {"fill": [{"properties": {"show": _lit("false")}}]}}}
    built = _page(tmp_path / "a", {}, ("filled", "shape", 0, filled), ("line", "shape", 1, line), ("off", "shape", 2, off))
    theme = colours.tokens(built)
    assert colours._surface(_doc(built, "filled"), theme) == (True, theme["dataColors"][0])
    assert colours._surface(_doc(built, "line"), theme) == (False, None)
    assert colours._surface(_doc(built, "off"), theme) == (False, None)


def test_inherited_inside_bar_label_repaired_against_bar_colour(tmp_path, monkeypatch):
    bar = {"visual": {
        "query": {"queryState": {"Y": {"projections": [{}]}}},
        "objects": {"labels": [{"properties": {"show": _lit("true"), "labelPosition": _lit("'InsideEnd'")}}]},
    }}
    auto = {"visual": {
        "query": {"queryState": {"Y": {"projections": [{}]}}},
        "objects": {"labels": [{"properties": {"show": _lit("true"), "labelPosition": _lit("'Auto'")}}]},
    }}
    built = _page(tmp_path / "a", {}, ("inside", "clusteredColumnChart", 0, bar), ("auto", "clusteredColumnChart", 1, auto))
    copy = _restyle(built, tmp_path / "out", monkeypatch, "--brand", "#0B5FFF,#FF7A00", mode="dark")
    inside_rows = [both for (_, name, path), both in colours.report_text(copy, unset=True).items()
                   if name == "inside" and "labels" in path]
    auto_rows = [both for (_, name, path), both in colours.report_text(copy, unset=True).items()
                 if name == "auto" and "labels" in path]
    assert inside_rows and all(contrast_ratio(*both) >= 4.5 for both in inside_rows), inside_rows
    assert auto_rows == []


def test_already_dark_report_darkens_glaring_white_panels_in_dark_mode(tmp_path, monkeypatch):
    white_shape = {"visual": {"objects": {"fill": [{"properties": {"fillColor": _fill("#F8F8F8")}, "selector": {"id": "default"}}]},
                              "visualContainerObjects": {"background": [{"properties": {"show": _lit("false")}}]}}}
    white_card = {"visual": {
        "objects": {
            "value": [{"properties": {"fontColor": _slot(1)}, "selector": {"id": "default"}}],
            "fillCustom": [{"properties": {"fillColor": _slot(0, -0.2)}, "selector": {"id": "default"}}],
        },
        "visualContainerObjects": {"background": [{"properties": {"show": _lit("false")}}]}}}
    white_table = {"visual": {"visualContainerObjects": {"background": [{"properties": {"show": _lit("true"), "color": _slot(0)}}]}}}
    built = _page(tmp_path / "a", {}, ("shp", "shape", 0, white_shape), ("crd", "cardVisual", 1, white_card), ("tbl", "tableEx", 2, white_table))
    theme_file = next(f for f in (built / "StaticResources").rglob("*.json") if "dataColors" in f.read_text(encoding="utf-8"))
    theme_file.write_text(json.dumps({**json.loads(theme_file.read_text(encoding="utf-8")), "background": "#162A45", "foreground": "#D4D4D4"}), encoding="utf-8")
    copy = _restyle(built, tmp_path / "out", monkeypatch, "--brand", "#0B5FFF,#FF7A00", mode="dark")
    tok = colours.tokens(copy)
    for name, path in (
        ("shp", ("objects", "fill", 0, "properties", "fillColor")),
        ("crd", ("objects", "fillCustom", 0, "properties", "fillColor")),
        ("tbl", ("visualContainerObjects", "background", 0, "properties", "color")),
    ):
        node = _doc(copy, name)["visual"]
        for step in path:
            node = node[step]
        hex_val = colours.resolve(node, tok)
        assert hex_val and colours.lightness(hex_val) <= 0.45, (name, hex_val)
    crd_text = [both for (_, name, _), both in colours.report_text(copy, unset=True).items() if name == "crd"]
    assert crd_text and all(contrast_ratio(*both) >= 4.5 for both in crd_text), crd_text


def test_wide_dark_divider_bar_stays_dark_while_thin_line_turns_light(tmp_path, monkeypatch):
    bar = {"position": {"x": 16, "y": 272, "z": 1, "width": 1048, "height": 16},
           "visual": {"objects": {"fill": [{"properties": {"fillColor": _slot(1, 0.1)}, "selector": {"id": "default"}}]}}}
    line = {"position": {"x": 16, "y": 300, "z": 2, "width": 400, "height": 3},
            "visual": {"objects": {"fill": [{"properties": {"fillColor": _slot(1, 0.1)}, "selector": {"id": "default"}}]}}}
    built = _page(tmp_path / "a", {}, ("bar", "shape", 1, bar), ("line", "shape", 2, line))
    copy = _restyle(built, tmp_path / "out", monkeypatch, "--brand", "#0B5FFF,#FF7A00", mode="dark")
    tok = colours.tokens(copy)
    bar_fill = colours.resolve(_doc(copy, "bar")["visual"]["objects"]["fill"][0]["properties"]["fillColor"], tok)
    line_fill = colours.resolve(_doc(copy, "line")["visual"]["objects"]["fill"][0]["properties"]["fillColor"], tok)
    assert colours.lightness(bar_fill) <= 0.35 and colours.lightness(line_fill) > 0.5, (bar_fill, line_fill)


# ---------------------------------------------------------------- Pillar 3: upgraded check --ask & sheet

def test_question_includes_confirmed_static_findings_and_respects_limit(project, report):  # noqa: F811
    # Clean report (negative control): no CONFIRMED STATIC FINDINGS section in the body
    clean_q = question(project)
    assert "CONFIRMED STATIC FINDINGS (" not in clean_q
    # Report with built-in same_in_every_row + added adds_up_ids surfaces both at the top
    show(report, "Orders", visual("card", [column("Customer ID", 0)], title="Bad ID Sum"))
    flagged_q = question(report)
    assert "CONFIRMED STATIC FINDINGS (" in flagged_q
    assert "same Net Sales for every Kind" in flagged_q and "adds up Customer ID" in flagged_q
    # Limit is still strictly honored
    cut = question(report, limit=900)
    assert "CUT HERE" in cut and len(cut) < 900 + len(QUESTION) + 200


def test_sheet_exposes_calculated_tables_columns_formats_roles_calc_groups_and_ignored_slicers(report):  # noqa: F811
    model = report.parent / "R.SemanticModel" / "definition"
    # Add formatString on Net Sales + used calculated column + unused calculated column
    add(report, "\n\tcolumn DoubleAmt = Sales[Amount] * 2\n\n\tcolumn UnusedCalc = 99\n", "tables/Sales.tmdl")
    sales_file = model / "tables" / "Sales.tmdl"
    sales_file.write_text(sales_file.read_text(encoding="utf-8").replace(
        "measure 'Net Sales' =", "measure 'Net Sales' =").replace(
        "measure Orders = COUNTROWS(Sales)", "measure Orders = COUNTROWS(Sales)\n\t\tformatString: #,0"), encoding="utf-8")
    # Make Dates a calculated table with hardcoded date cutoff
    (model / "tables" / "Dates.tmdl").write_text(
        "table Dates\n\tcolumn Day\n\t\tdataType: dateTime\n\n\tpartition Dates = calculated\n\t\tsource = CALENDAR(DATE(2020, 1, 1), DATE(2022, 12, 31))\n",
        encoding="utf-8")
    # Add a calculation group with an item
    (model / "tables" / "TimeCalc.tmdl").write_text(
        "table TimeCalc\n\tcalculationGroup\n\t\tcalculationItem YTD = TOTALYTD(SELECTEDMEASURE(), Dates[Day])\n\tcolumn Name\n",
        encoding="utf-8")
    # Add a secret path in role North to verify _private redaction still holds
    add(report, '\n\ttablePermission Sales\n\t\t= [Path] = "C:\\\\secret\\\\file.csv"\n', "roles/North.tmdl")
    # Add slicer + chart with visualInteractions NoFilter + visual using DoubleAmt
    show(report, "Orders",
         visual("slicer", [of("Dates", "Day")], title="Pick Day", x=10),
         visual("barChart", [of("Sales", "DoubleAmt"), number("Orders")], title="Doubled", x=300))
    page_file = next(p for p in (report / "definition" / "pages").glob("*/page.json")
                     if json.loads(p.read_text(encoding="utf-8")).get("displayName") == "Orders")
    pdoc = json.loads(page_file.read_text(encoding="utf-8"))
    pdoc["visualInteractions"] = [{"source": "more0", "target": "more1", "type": "NoFilter"}]
    page_file.write_text(json.dumps(pdoc), encoding="utf-8")

    text = sheet(report)
    assert "calculated table: CALENDAR(DATE(2020, 1, 1), DATE(2022, 12, 31))" in text
    assert "TimeCalc: YTD = TOTALYTD(SELECTEDMEASURE(), Dates[Day])" in text
    assert "role North:" in text and "secret" not in text
    assert "IGNORES SLICER: Pick Day" in text
    assert "[format: #,0]" in text
    assert "CALCULATED COLUMNS" in text and "Sales[DoubleAmt] = Sales[Amount] * 2" in text
    assert "UnusedCalc" not in text


def test_sheet_malformed_interactions_never_crash(report):  # noqa: F811
    page_file = next((report / "definition" / "pages").glob("*/page.json"))
    pdoc = json.loads(page_file.read_text(encoding="utf-8"))
    pdoc["visualInteractions"] = [None, "bad", {"source": 5, "target": [], "type": "NoFilter"}]
    page_file.write_text(json.dumps(pdoc), encoding="utf-8")
    assert "PAGE " in sheet(report)


def test_question_clean_report_omits_dangling_static_findings_step_and_keeps_formulas_when_cut(project, report):  # noqa: F811
    clean_q = question(project)
    assert "Every item under CONFIRMED STATIC FINDINGS below" not in clean_q
    add(report, "\n\tcolumn UsedInFilter = Sales[Amount] + 1\n", "tables/Sales.tmdl")
    # Put many long visuals onto a page so sheet exceeds limit while formulas + calc cols still exist
    show(report, "Orders", *(visual("card", [number("Orders")], title="Verbose sales title " * 15) for _ in range(30)))
    page_file = next(p for p in (report / "definition" / "pages").glob("*/page.json")
                     if json.loads(p.read_text(encoding="utf-8")).get("displayName") == "Orders")
    pdoc = json.loads(page_file.read_text(encoding="utf-8"))
    pdoc["filterConfig"] = {"filters": [{"filter": {"Version": 2, "Where": []}, "field": {
        "Column": {"Expression": {"SourceRef": {"Entity": "Sales"}}, "Property": "UsedInFilter"}}}]}
    page_file.write_text(json.dumps(pdoc), encoding="utf-8")

    full = sheet(report)
    assert len(full) > 5000
    assert "Sales[UsedInFilter] = Sales[Amount] + 1" in full
    cut = question(report, limit=3000)
    assert "CUT HERE" in cut and len(cut) < 3000 + len(QUESTION) + 200
    assert "FORMULAS" in cut and "Orders = COUNTROWS(Sales)" in cut
    assert "CALCULATED COLUMNS" in cut and "UsedInFilter" in cut


def test_pbix_script_and_report_extension_formats_and_calc_table_redaction(tmp_path, report):  # noqa: F811
    # 1. Extension measure with formatString
    ext_file = report / "definition" / "reportExtensions.json"
    ext_file.write_text(json.dumps({"entities": [{"name": "Sales", "measures": [
        {"name": "Ext Rate", "expression": "DIVIDE(1, 2)", "formatString": "0.00%"}]}]}), encoding="utf-8")
    show(report, "Orders", visual("card", [number("Ext Rate")], title="Rate Card"))
    # 2. Calculated table containing a Windows path
    dates_file = report.parent / "R.SemanticModel" / "definition" / "tables" / "Dates.tmdl"
    dates_file.write_text(
        'table Dates\n\tcolumn Day\n\n\tpartition Dates = calculated\n\t\tsource = DATATABLE("P", STRING, {{"C:\\\\secret\\\\x.csv"}})\n',
        encoding="utf-8")
    text = sheet(report)
    assert "Ext Rate = DIVIDE(1, 2)  [format: 0.00%]" in text
    assert "secret" not in text

    # 3. .pbix saved script measure formatString
    pbix_path = tmp_path / "scripted.pbix"
    types = ('\ufeff<?xml version="1.0" encoding="utf-8"?><Types><Default Extension="json" ContentType=""/>'
             '<Override PartName="/DataModel" ContentType=""/></Types>')
    with zipfile.ZipFile(pbix_path, "w") as z:
        z.writestr("Version", "1.32".encode("utf-16-le"))
        z.writestr("[Content_Types].xml", types.encode())
        z.writestr("DataModel", b"0" * 100)
        z.writestr("TMDLScripts/0.tmdl", "createOrReplace\n\tmodel\n\t\ttable Sales\n\t\t\tmeasure Orders = 99\n\t\t\t\tformatString: $#,##0\n")
        for f in sorted(report.rglob("*")):
            if f.is_file() and f.name not in ("definition.pbir", ".platform"):
                z.write(f, "Report/" + f.relative_to(report).as_posix())
    assert "Orders = 99  [format: $#,##0]" in sheet(pbix_path)


def test_action_button_unset_title_repaired_and_line_basic_shape_not_surface(tmp_path, monkeypatch):
    btn = {"visual": {
        "objects": {"fill": [{"properties": {"show": _lit("true")}}, {"properties": {"fillColor": _fill("#5D4093")}, "selector": {"id": "default"}}]},
        "visualContainerObjects": {"title": [{"properties": {"show": _lit("true"), "text": _lit("'Continue with'")}}]},
    }}
    line_basic = {"visual": {"objects": {"general": [{"properties": {"shapeType": _lit("'line'")}}],
                                         "line": [{"properties": {"lineColor": _fill("#DF0071")}}]}}}
    filled_line_basic = {"visual": {"objects": {
        "general": [{"properties": {"shapeType": _lit("'line'")}}],
        "fill": [{"properties": {"fillColor": _fill("#112233")}, "selector": {"id": "default"}}],
    }}}
    filled_line_shape = {"visual": {"objects": {
        "shape": [{"properties": {"tileShape": _lit("'line'")}}],
        "fill": [{"properties": {"fillColor": _fill("#112233")}, "selector": {"id": "default"}}],
    }}}
    rect_basic = {"visual": {"objects": {"general": [{"properties": {"shapeType": _lit("'rectangle'")}}]}}}
    built = _page(tmp_path / "a", {}, ("btn", "actionButton", 0, btn), ("lineb", "basicShape", 1, line_basic),
                  ("flineb", "basicShape", 2, filled_line_basic), ("flines", "shape", 3, filled_line_shape),
                  ("rectb", "basicShape", 4, rect_basic))
    theme = colours.tokens(built)
    assert colours._surface(_doc(built, "lineb"), theme) == (False, None)
    assert colours._surface(_doc(built, "flineb"), theme) == (False, None)
    assert colours._surface(_doc(built, "flines"), theme) == (False, None)
    assert colours._surface(_doc(built, "rectb"), theme) == (True, theme["dataColors"][0])
    copy = _restyle(built, tmp_path / "out", monkeypatch, "--brand", "#B3141D,#14121F", mode="light")
    title_rows = [both for (_, name, path), both in colours.report_text(copy, unset=True).items() if name == "btn" and "title" in path]
    assert title_rows and all(contrast_ratio(*both) >= 4.5 for both in title_rows), title_rows


def test_question_truncation_keeps_formulas_and_calc_cols_for_headerless_and_capped_reports(tmp_path, report):  # noqa: F811
    from vqs.check import _fit_limit

    # 1. Headerless single-page sheet (starts at index 0 with "PAGE ") retains FORMULAS when cut
    headerless = "PAGE Only\n" + "".join(f"- card, title “Card {i}”; Y: Sales (measure)\n" for i in range(150)) + "\n\nFORMULAS\n  Sales = SUM(T[Amt])\n"
    fitted = _fit_limit(headerless, 1200)
    assert "FORMULAS\n  Sales = SUM(T[Amt])" in fitted and "CUT HERE" in fitted and len(fitted) <= 1200

    # 2. Large sheet with both many FORMULAS and CALCULATED COLUMNS retains both sections within strict limit
    many_formulas = "\n".join(f"  M{i} = SUM(T[C{i}]) + " + "1 + " * 40 + "0" for i in range(40))
    many_calcs = "\n".join(f"  T[Calc{i}] = T[A] + {i}" for i in range(6))
    big = "DATA QUERIES\n  T: keeps all rows\n\nPAGE P1\n" + ("- card, title “X”; Y: M0 (measure)\n" * 120) + f"\n\nFORMULAS\n{many_formulas}\n\nCALCULATED COLUMNS\n{many_calcs}"
    fitted2 = _fit_limit(big, 3500)
    assert "FORMULAS\n" in fitted2 and "CALCULATED COLUMNS\n" in fitted2 and "T[Calc0] = T[A] + 0" in fitted2
    assert "CUT HERE" in fitted2 and len(fitted2) <= 3500

    # 3. question(..., limit=6000) stays strictly <= 6000 total characters
    show(report, "Orders", *(visual("card", [number("Orders")], title="Long card heading " * 20) for _ in range(40)))
    q = question(report, limit=6000)
    assert "CUT HERE" in q and len(q) <= 6000


def test_trail_redacts_paths_in_field_parameters_and_filter_only_calculated_columns(report):  # noqa: F811
    from vqs.trail import about

    model = report.parent / "R.SemanticModel" / "definition"
    # Field-parameter table whose label contains a Windows path
    (model / "tables" / "Dates.tmdl").write_text(
        'table Dates\n\tcolumn Day\n\n\tpartition Dates = calculated\n\t\tsource = {("C:\\\\secret\\\\param.csv", NAMEOF(\'Sales\'[Amount]), 0)}\n',
        encoding="utf-8")
    # Filter-only calculated column whose DAX contains a Windows path
    add(report, '\n\tcolumn FilterPathCol = IF(Sales[Path] = "C:\\\\secret\\\\col.csv", 1, 0)\n', "tables/Sales.tmdl")
    page_file = next(p for p in (report / "definition" / "pages").glob("*/page.json")
                     if json.loads(p.read_text(encoding="utf-8")).get("displayName") == "Orders")
    pdoc = json.loads(page_file.read_text(encoding="utf-8"))
    pdoc["filterConfig"] = {"filters": [{"filter": {"Version": 2, "Where": []}, "field": {
        "Column": {"Expression": {"SourceRef": {"Entity": "Sales"}}, "Property": "FilterPathCol"}}}]}
    page_file.write_text(json.dumps(pdoc), encoding="utf-8")

    sh = sheet(report)
    assert "Sales[FilterPathCol] =" in sh and "secret" not in sh
    tr = about(report, ["Orders"])
    assert "secret" not in tr


def test_trail_about_and_mcp_redact_calculation_group_paths(report):  # noqa: F811
    from vqs.mcp.server import _dispatch
    from vqs.trail import about

    model = report.parent / "R.SemanticModel" / "definition"
    (model / "tables" / "TimeCalc.tmdl").write_text(
        'table TimeCalc\n\tcalculationGroup\n\t\tcalculationItem Leak = IF(SELECTEDMEASURE() > 0, "C:\\\\secret\\\\cg.csv", "ok")\n\tcolumn Name\n',
        encoding="utf-8")
    show(report, "Orders", visual("slicer", [of("TimeCalc", "Name")], title="Pick Calc", x=10))
    sh = sheet(report)
    assert "TimeCalc:" in sh and "secret" not in sh
    tr = about(report, ["Orders"])
    assert "TimeCalc:" in tr and "secret" not in tr
    mcp_res = _dispatch("vqs_check", {"report_dir": str(report), "about": ["Orders"]})
    assert "TimeCalc:" in mcp_res["about"] and "secret" not in mcp_res["about"]


def test_semitransparent_textbox_background_blends_over_page_in_light_restyle(tmp_path, monkeypatch):
    banner = {"visual": {
        "objects": {"general": [{"properties": {"paragraphs": [{"textRuns": [
            {"value": "Tenant Overview", "textStyle": {"fontSize": "24pt", "color": "#ffffff"}}]}]}}]},
        "visualContainerObjects": {"background": [{"properties": {
            "show": _lit("true"), "color": _slot(2), "transparency": _lit("30D")}}]},
    }}
    built = _page(tmp_path / "a", {"background": [{"properties": {"color": _fill("#0F1626"), "transparency": _lit("0D")}}]},
                  ("banner", "textbox", 0, banner))
    theme_file = next(f for f in (built / "StaticResources").rglob("*.json") if "dataColors" in f.read_text(encoding="utf-8"))
    theme_file.write_text(json.dumps({**json.loads(theme_file.read_text(encoding="utf-8")),
                                      "background": "#0F1626", "foreground": "#FFFFFF",
                                      "dataColors": ["#FF8C00", "#118DFF"]}), encoding="utf-8")
    copy = _restyle(built, tmp_path / "out", monkeypatch, "--brand", "#0B5FFF,#FF7A00", mode="light")
    tok = colours.tokens(copy)
    # 30% transparent #0B5FFF over #FFFFFF is #548FFF; dark ink gives >= 4.5:1 while #FFFFFF is ~3.1:1
    assert colours._surface(_doc(copy, "banner"), tok, under="#FFFFFF") == (True, "#548FFF")
    rows = [both for (_, name, _), both in colours.report_text(copy, unset=True).items() if name == "banner"]
    assert rows and all(contrast_ratio(*both) >= 4.5 for both in rows), rows


def test_layered_semitransparent_textbox_blends_over_underlying_shape(tmp_path, monkeypatch):
    shape = {"visual": {
        "objects": {"fill": [{"properties": {"show": _lit("true"), "fillColor": _slot(2), "transparency": _lit("0D")}}]},
    }}
    banner = {"visual": {
        "objects": {"general": [{"properties": {"paragraphs": [{"textRuns": [
            {"value": "Layered Title", "textStyle": {"fontSize": "24pt", "color": "#FFFFFF"}}]}]}}]},
        "visualContainerObjects": {"background": [{"properties": {
            "show": _lit("true"), "color": _slot(2), "transparency": _lit("30D")}}]},
    }}
    built = _page(tmp_path / "a", {"background": [{"properties": {"color": _fill("#FFFFFF"), "transparency": _lit("0D")}}]},
                  ("bg", "shape", 0, shape), ("banner", "textbox", 1, banner))
    theme_file = next(f for f in (built / "StaticResources").rglob("*.json") if "dataColors" in f.read_text(encoding="utf-8"))
    theme_file.write_text(json.dumps({**json.loads(theme_file.read_text(encoding="utf-8")),
                                      "background": "#FFFFFF", "foreground": "#252423",
                                      "dataColors": ["#0B5FFF", "#FF7A00"]}), encoding="utf-8")
    # Before restyle: 30% #0B5FFF over opaque #0B5FFF shape stays #0B5FFF (5.13:1 for white, not #548FFF at 3.11:1)
    before_rows = [both for (_, name, _), both in colours.report_text(built, unset=True).items() if name == "banner"]
    assert before_rows == [("#FFFFFF", "#0B5FFF")], before_rows
    copy = _restyle(built, tmp_path / "out", monkeypatch, "--brand", "#0B5FFF,#FF7A00", mode="light")
    after_rows = [both for (_, name, _), both in colours.report_text(copy, unset=True).items() if name == "banner"]
    assert after_rows == [("#FFFFFF", "#0B5FFF")], after_rows
    assert contrast_ratio(*after_rows[0]) >= 4.5


def test_three_layer_semitransparent_stack_and_hidden_and_shape_container(tmp_path):
    base = {"visual": {"objects": {"fill": [{"properties": {"show": _lit("true"), "fillColor": _fill("#000000"), "transparency": _lit("0D")}}]}}}
    mid = {"visual": {"objects": {"fill": [{"properties": {"show": _lit("true"), "fillColor": _fill("#FFFFFF"), "transparency": _lit("40D")}}]}}}
    top = {"visual": {
        "objects": {"general": [{"properties": {"paragraphs": [{"textRuns": [
            {"value": "Stack", "textStyle": {"color": "#FFFFFF"}}]}]}}]},
        "visualContainerObjects": {"background": [{"properties": {
            "show": _lit("true"), "color": _fill("#0B5FFF"), "transparency": _lit("30D")}}]},
    }}
    built = _page(tmp_path / "stack", {"background": [{"properties": {"color": _fill("#FFFFFF"), "transparency": _lit("0D")}}]},
                  ("base", "shape", 0, base), ("mid", "shape", 1, mid), ("top", "textbox", 2, top))
    rows = [both for (_, name, _), both in colours.report_text(built, unset=True).items() if name == "top"]
    expected_mid = colours.mix("#FFFFFF", "#000000", 0.4)
    expected_top = colours.mix("#0B5FFF", expected_mid, 0.3)
    assert rows == [("#FFFFFF", expected_top)], rows

    # Hidden underlying opaque shape must NOT shield the white page behind a visible semi-transparent textbox
    hid_shape = {**base, "isHidden": True}
    hid_shape["visual"] = {"objects": {"fill": [{"properties": {"show": _lit("true"), "fillColor": _fill("#0B5FFF"), "transparency": _lit("0D")}}]}}
    built_hid = _page(tmp_path / "hid", {"background": [{"properties": {"color": _fill("#FFFFFF"), "transparency": _lit("0D")}}]},
                      ("bg", "shape", 0, hid_shape), ("top", "textbox", 1, top))
    hid_rows = [both for (_, name, _), both in colours.report_text(built_hid, unset=True).items() if name == "top"]
    assert hid_rows == [("#FFFFFF", colours.mix("#0B5FFF", "#FFFFFF", 0.3))], hid_rows

    # Shape fill blends over its own visualContainerObjects.background before the page
    own_bg_shape = {"visual": {
        "objects": {"fill": [{"properties": {"show": _lit("true"), "fillColor": _fill("#0B5FFF"), "transparency": _lit("30D")}}]},
        "visualContainerObjects": {"background": [{"properties": {"show": _lit("true"), "color": _fill("#000000"), "transparency": _lit("0D")}}]},
    }}
    built_own = _page(tmp_path / "own", {"background": [{"properties": {"color": _fill("#FFFFFF"), "transparency": _lit("0D")}}]},
                      ("shp", "shape", 0, own_bg_shape))
    assert colours._surface(_doc(built_own, "shp"), colours.tokens(built_own), under="#FFFFFF") == (
        True, colours.mix("#0B5FFF", "#000000", 0.3))


def test_semitransparent_over_unknown_picture_or_unresolvable_bg_is_unknown(tmp_path, monkeypatch):
    # 1. 40%-transparent textbox over an image visual: background is unknown, NOT unblended #0B5FFF
    img = {"visual": {"visualType": "image"}}
    tb = {"visual": {
        "visualType": "textbox",
        "objects": {"general": [{"properties": {"paragraphs": [{"textRuns": [
            {"value": "Over photo", "textStyle": {"color": "#FFFFFF"}}]}]}}]},
        "visualContainerObjects": {"background": [{"properties": {
            "show": _lit("true"), "color": _slot(2), "transparency": _lit("40D")}}]},
    }}
    built = _page(tmp_path / "img", {"background": [{"properties": {"color": _fill("#FFFFFF"), "transparency": _lit("0D")}}]},
                  ("pic", "image", 0, img), ("tb", "textbox", 1, tb))
    theme_file = next(f for f in (built / "StaticResources").rglob("*.json") if "dataColors" in f.read_text(encoding="utf-8"))
    theme_file.write_text(json.dumps({**json.loads(theme_file.read_text(encoding="utf-8")),
                                      "background": "#FFFFFF", "foreground": "#252423",
                                      "dataColors": ["#0B5FFF", "#FF7A00"]}), encoding="utf-8")
    assert [both for (_, name, _), both in colours.report_text(built, unset=True).items() if name == "tb"] == []
    assert any(name == "tb" for (_, name, _) in colours.text_on_pictures(built, unset=True))
    # Restyle must NOT rewrite white text on a semi-transparent box over an image even when slot(2) turns light
    copy = _restyle(built, tmp_path / "out", monkeypatch, "--brand", "#99BBFF,#FF7A00", mode="light")
    runs = _doc(copy, "tb")["visual"]["objects"]["general"][0]["properties"]["paragraphs"][0]["textRuns"]
    assert runs[0]["textStyle"]["color"].upper() == "#FFFFFF"

    # 1b. Conversely, a 40%-transparent WHITE box over an image guarantees dark ink >= 4.5:1 even on black (#999999)
    white_tb = {"visual": {
        "visualType": "textbox",
        "objects": {"general": [{"properties": {"paragraphs": [{"textRuns": [
            {"value": "Over photo", "textStyle": {"color": "#FFFFFF"}}]}]}}]},
        "visualContainerObjects": {"background": [{"properties": {
            "show": _lit("true"), "color": _fill("#FFFFFF"), "transparency": _lit("40D")}}]},
    }}
    built_w = _page(tmp_path / "imgw", {"background": [{"properties": {"color": _fill("#FFFFFF"), "transparency": _lit("0D")}}]},
                    ("pic", "image", 0, img), ("tb", "textbox", 1, white_tb))
    copy_w = _restyle(built_w, tmp_path / "outw", monkeypatch, "--brand", "#0B5FFF,#FF7A00", mode="light")
    runs_w = _doc(copy_w, "tb")["visual"]["objects"]["general"][0]["properties"]["paragraphs"][0]["textRuns"]
    fixed_col = runs_w[0]["textStyle"]["color"].upper()
    assert contrast_ratio(fixed_col, "#999999") >= 4.5 and contrast_ratio(fixed_col, "#FFFFFF") >= 4.5, fixed_col

    # 2. Unresolvable container background (measure expr) + 30%-transparent fill -> (True, None)
    unres_bg = {"visual": {
        "objects": {"fill": [{"properties": {"show": _lit("true"), "fillColor": _fill("#0B5FFF"), "transparency": _lit("30D")}}]},
        "visualContainerObjects": {"background": [{"properties": {
            "show": _lit("true"),
            "color": {"solid": {"color": {"expr": {
                "Measure": {"Expression": {"SourceRef": {"Entity": "T"}}, "Property": "Bg"},
            }}}},
        }}]},
    }}
    built_unres = _page(tmp_path / "unres", {"background": [{"properties": {"color": _fill("#FFFFFF"), "transparency": _lit("0D")}}]},
                        ("shp", "shape", 0, unres_bg))
    assert colours._surface(_doc(built_unres, "shp"), colours.tokens(built_unres), under="#FFFFFF") == (True, None)

    # 3. Malformed parentGroupName list and zero-sized visual must not crash or absorb lower layers
    zero = {"visual": {"visualType": "textbox", "objects": {"general": [{"properties": {"paragraphs": [{"textRuns": [
        {"value": "Zero", "textStyle": {"color": "#FFFFFF"}}]}]}}]}},
        "position": {"x": 10, "y": 10, "z": 500, "width": 0, "height": 0}}
    dark_bg = {"visual": {"objects": {"fill": [{"properties": {"show": _lit("true"), "fillColor": _fill("#000000"), "transparency": _lit("0D")}}]}}}
    built_zero = _page(tmp_path / "zero", {"background": [{"properties": {"color": _fill("#FFFFFF"), "transparency": _lit("0D")}}]},
                       ("bg", "shape", 0, dark_bg), ("zero", "textbox", 1, zero))
    zdoc = _doc(built_zero, "zero")
    zdoc["position"]["width"] = zdoc["position"]["height"] = 0
    zfile = next((built_zero / "definition" / "pages").rglob("zero/visual.json"))
    zfile.write_text(json.dumps(zdoc), encoding="utf-8")
    assert [both for (_, name, _), both in colours.report_text(built_zero, unset=True).items() if name == "zero"] == [("#FFFFFF", "#FFFFFF")]
    assert colours._box({"position": {"x": 0, "y": 0, "z": 0, "width": 10, "height": 10}, "parentGroupName": []}, {}) == (0.0, 0.0, 10.0, 10.0, (0.0,))


def test_restyle_datapoint_surface_uses_page_under_colour(tmp_path):
    # A 49%-transparent dark shape over white blends to #A6A6A6 (contrast with #FFFFFF = 2.43, < 3.0)
    bar = {"visual": {
        "objects": {
            "fill": [{"properties": {"show": _lit("true"), "fillColor": _fill("#505050"), "transparency": _lit("49D")}}],
            "dataPoint": [{"properties": {"fill": _slot(0, 0.0)}}],
        },
        "visualContainerObjects": {"background": [{"properties": {"show": _lit("false")}}]},
    }}
    built = _page(tmp_path / "dp", {"background": [{"properties": {"color": _fill("#FFFFFF"), "transparency": _lit("0D")}}]},
                  ("bar", "shape", 0, bar))
    page = json.loads(next((built / "definition" / "pages").glob("*/page.json")).read_text(encoding="utf-8"))
    docs = {"bar": _doc(built, "bar")}
    drawn, blended, _ = colours.surface_under(page, docs, "bar", colours.tokens(built))
    assert drawn is True and blended == colours.mix("#505050", "#FFFFFF", 0.49)


def test_uia_find_canvas_throws_and_ps51_script_property_and_duplicate_checks(project, tmp_path, monkeypatch):  # noqa: F811
    if look.os.name == "nt":
        # 1. Read-UiaProp on PSScriptProperty must work in Windows PowerShell 5.1 (powershell.exe)
        block = look._UIA_SCRIPT.split("if ($checked)", 1)[1].split("$results +=", 1)[0]
        ps = (
            "Add-Type -AssemblyName UIAutomationClient\n"
            "Add-Type -AssemblyName UIAutomationTypes\n"
            "function Make-List($items) {\n"
            "  $obj = New-Object PSObject\n"
            "  $obj | Add-Member NoteProperty _items @($items)\n"
            "  $obj | Add-Member ScriptProperty Count { $this._items.Count }\n"
            "  $obj | Add-Member ScriptMethod Item { param($idx) $this._items[$idx] }\n"
            "  return $obj\n"
            "}\n"
            "function Make-El($cls, $ct, $name, $hlp, $kids) {\n"
            "  $cur = [pscustomobject]@{ ClassName=$cls; ControlType=[pscustomobject]@{ ProgrammaticName=$ct }; Name=$name; HelpText=$hlp }\n"
            "  $el = New-Object PSObject\n"
            "  $el | Add-Member NoteProperty Current $cur\n"
            "  $el | Add-Member NoteProperty _kids $kids\n"
            "  $el | Add-Member ScriptMethod FindAll { param($s, $c) Make-List $this._kids }\n"
            "  return $el\n"
            "}\n"
            "$okKid = Make-El 'visualTitle' 'ControlType.Text' 'Sales' '' @()\n"
            "$offKid = Make-El '' 'ControlType.Group' '' 'Visuals are loading...' @()\n"
            "$offKid.Current | Add-Member ScriptProperty IsOffscreen { $true }\n"
            "$okVc = Make-El 'visualContainer' 'ControlType.Group' 'Sales' '' @($okKid, $offKid)\n"
            "$script:mode = 'ok'\n"
            "function Find-Canvas($w) {\n"
            "  if ($script:mode -eq 'throw') { throw 'COM ElementNotAvailableException' }\n"
            "  return Make-El 'displayAreaContainer' 'ControlType.Pane' '' '' @($okVc)\n"
            "}\n"
            "$out = @()\n"
            "foreach ($md in @('ok', 'throw')) {\n"
            "  $script:mode = $md; $pageName = 'Overview'; $checked = $true; $reason = ''; $errors = @(); $mainWin = 'w'\n"
            "  $req = [pscustomobject]@{ expected_visuals = [pscustomobject]@{ Overview = 1 }; retry_ms = 'bad' }\n"
            f"  if ($checked){block}\n"
            "  $out += [pscustomobject]@{ mode=$md; checked=$checked; reason=$reason }\n"
            "}\n"
            "$out | ConvertTo-Json -Compress\n"
        )
        proc = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
                              capture_output=True, text=True, encoding="utf-8", check=True, timeout=20)
        by_mode = {r["mode"]: r for r in json.loads(proc.stdout)}
        assert by_mode["ok"]["checked"] is True, by_mode
        assert by_mode["throw"]["checked"] is False and by_mode["throw"]["reason"], by_mode

    # 2. _visible_visual_count rejects both visual+visualGroup and whitespace/case duplicate IDs
    for idx, files in enumerate((
        [("v1", {"name": "both", "visual": {}, "visualGroup": {}})],
        [("v1", {"name": "dup", "visual": {}}), ("v2", {"name": "dup ", "visual": {}})],
        [("v1", {"name": "Dup", "visual": {}}), ("v2", {"name": "dup", "visual": {}})],
    )):
        copy = tmp_path / f"meta_{idx}"
        shutil.copytree(project, copy)
        rep = copy / "Contoso Retail.Report"
        first_page = next((rep / "definition" / "pages").glob("*/page.json")).parent
        for vf in (first_page / "visuals").glob("*/visual.json"):
            vf.unlink()
        for folder, doc in files:
            d = first_page / "visuals" / folder
            d.mkdir(parents=True, exist_ok=True)
            (d / "visual.json").write_text(json.dumps(doc), encoding="utf-8")
        with pytest.raises(ValueError, match="malformed visual.json"):
            look._pages(rep)


def test_trail_redacts_forward_slash_localhost_formulas_roles_and_casefold_calc_cols(report):  # noqa: F811
    from vqs.trail import about

    add(report, '\n\tcolumn CalcLow = IF(Sales[Path] = "C:/secret" || Sales[Path] = "secrets/creds" || Sales[Path] = "http://localhost:8080", 1, 0)\n', "tables/Sales.tmdl")
    add(report, '\n\tmeasure LeakM = IF("C:/secret" <> "measure-leak.corp.com" && "measure@corp.com" <> "localhost:8080", 1, 0)\n', "tables/Sales.tmdl")
    (report.parent / "R.SemanticModel" / "definition" / "roles" / "admin@corp.com.tmdl").write_text(
        'role "admin@corp.com"\n\ttablePermission Sales = Sales[Amount] > 0\n', encoding="utf-8")
    page_file = next(p for p in (report / "definition" / "pages").glob("*/page.json")
                     if json.loads(p.read_text(encoding="utf-8")).get("displayName") == "Orders")
    pdoc = json.loads(page_file.read_text(encoding="utf-8"))
    pdoc["filterConfig"] = {"filters": [
        {"filter": {"Version": 2, "Where": []}, "field": {
            "Column": {"Expression": {"SourceRef": {"Entity": "Sales"}}, "Property": "CALCLOW"}}},
        {"filter": {"Version": 2, "From": [{"Name": "s", "Entity": "Sales"}], "Where": [{"Condition": {
            "In": {"Expressions": [{"Column": {"Expression": {"SourceRef": {"Source": "s"}}, "Property": "Name"}}],
                   "Values": [[{"Literal": {"Value": "'filter-val@corp.com'"}}]]}}}]},
         "field": {"Column": {"Expression": {"SourceRef": {"Entity": "Sales"}}, "Property": "Name"}}},
    ]}
    page_file.write_text(json.dumps(pdoc), encoding="utf-8")
    show(report, "Orders", visual("card", [number("LeakM")], title="Leak Card", x=10))

    sh = sheet(report)
    q = question(report, limit=60_000)
    tr = about(report, ["LeakM"])
    for label, text in (("sheet", sh), ("question", q), ("about", tr)):
        for secret in ("C:/secret", "secrets/creds", "localhost:8080", "measure-leak.corp.com", "measure@corp.com",
                       "admin@corp.com", "filter-val@corp.com"):
            assert secret not in text, (label, secret)
    assert "Sales[CalcLow] =" in sh


def test_parse_uia_errors_keeps_detected_errors_when_checked_false():
    from vqs.look import _parse_uia_errors

    raw = {"ok": True, "pages": [{"name": "Overview", "checked": False,
                                  "reason": "visual inspection failed on 1 element(s)",
                                  "errors": [{"visual": "Broken Card", "message": "Something's wrong"}]}]}
    found, notes = _parse_uia_errors(raw, {"p1": {"name": "Overview"}})
    assert found == {"p1": ["“Broken Card”: Something's wrong"]}
    assert any("visual inspection failed on 1 element(s)" in n for n in notes)
