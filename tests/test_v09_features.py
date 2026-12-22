"""vqs look, learn, fleet and reader. Power BI Desktop and Microsoft's CLI are always faked here."""
from __future__ import annotations

import json
import shutil
import struct
import zlib
from pathlib import Path

import pytest

from vqs import fleet, gate, look, meaning, reader
from vqs import restyle as rs
from vqs.cli import main
from vqs.evidence import png_size
from vqs.learn import learn, load_style, off_style
from vqs.mcp.server import _dispatch
from vqs.repair.runtime import BridgeUnavailable
from vqs.theme import ThemeError, compile_theme, contrast_ratio

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "contoso-retail"
NAME = "Contoso Retail.Report"


@pytest.fixture(autouse=True)
def fake_microsoft(monkeypatch):
    ok = {"status": "valid", "errorCount": 0, "warningCount": 0, "errors": [], "warnings": [],
          "diagnostics_full": {"errors": [], "warnings": []}}
    monkeypatch.setattr(rs.mscli, "validate", lambda *a, **k: ok)


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "original"
    shutil.copytree(EXAMPLE, root)
    data = root / "Contoso Retail.SemanticModel" / ".pbi" / "cache.abf"
    data.parent.mkdir(exist_ok=True)
    data.write_bytes(b"data")
    return root


def _visual(root, name):
    return next((root / NAME).rglob(f"visuals/{name}/visual.json"))


def _edit(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new), encoding="utf-8")


# ---------------------------------------------------------------- learn

def test_learn_restyle_gate_round_trip(project, tmp_path, capsys):
    good = tmp_path / "good"
    rs.request(project / NAME, brand="#7A1FA2,#00897B", out=good)
    style_file = tmp_path / "style.json"
    assert main(["learn", str(good / NAME), "--out", str(style_file)]) == 0
    style = json.loads(style_file.read_text(encoding="utf-8"))
    assert style["mode"] == "light" and style["palette"]["dataColors"][0] == "#7A1FA2"
    assert "original" not in json.dumps(style)  # no paths
    result = rs.request(project / NAME, style=style_file, out=tmp_path / "copy")
    assert result["exit"] == 0 and result["palette"].startswith("house style of")
    assert off_style(tmp_path / "copy" / NAME, style) == []
    assert off_style(project / NAME, style)
    assert gate.run(str(tmp_path / "copy"), baseline=project, style=style_file, style_only=True)["verdict"] == "pass"
    capsys.readouterr()


def test_learned_text_is_readable_and_a_dark_report_gives_a_dark_style(project, tmp_path):
    rs.request(project / NAME, palette="petrol-gold", mode="dark", out=tmp_path / "dark")
    style = learn(tmp_path / "dark" / NAME)
    assert style["mode"] == "dark"
    p = style["palette"]
    for text in ("foreground", "mutedForeground", "slicerForeground"):
        assert contrast_ratio(p[text], p["surface"]) >= 4.5
    with pytest.raises(ThemeError, match="is dark"):
        rs.request(project / NAME, style=tmp_path / "dark" / NAME, mode="light", out=tmp_path / "x")


def test_style_can_be_a_report_and_fonts_reach_the_theme(project, tmp_path):
    style = learn(project / NAME)
    assert compile_theme({**style["palette"], "fonts": {"title": "Georgia"}}, "light", "x")["textClasses"]["title"]["fontFace"] == "Georgia"
    assert rs.request(project / NAME, style=project, out=tmp_path / "copy")["exit"] == 0


def test_report_without_a_style_is_refused(project, tmp_path, capsys):
    report = project / NAME
    shutil.rmtree(report / "StaticResources" / "RegisteredResources", ignore_errors=True)
    for path in report.rglob("visuals/*/visual.json"):
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc.get("visual", {}).pop("objects", None)
        doc.get("visual", {}).pop("visualContainerObjects", None)
        path.write_text(json.dumps(doc), encoding="utf-8")
    for path in report.rglob("page.json"):
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc.pop("objects", None)
        path.write_text(json.dumps(doc), encoding="utf-8")
    assert main(["learn", str(report), "--out", str(tmp_path / "s.json")]) == 2
    assert "no style of its own" in capsys.readouterr().out and not (tmp_path / "s.json").exists()


@pytest.mark.parametrize("break_it", [
    lambda d: [], lambda d: {**d, "schema": "x"}, lambda d: {**d, "mode": "blue"}, lambda d: {**d, "palette": []},
    lambda d: {**d, "palette": {**d["palette"], "canvas": 5}}, lambda d: {**d, "palette": {**d["palette"], "extra": "#FFFFFF"}},
    lambda d: {**d, "palette": {**d["palette"], "dataColors": ["#FFFFFF"]}}, lambda d: {**d, "colours": "red"},
    lambda d: {**d, "palette": {**d["palette"], "fonts": {"title": 3}}}, lambda d: {**d, "palette": {**d["palette"], "learned": 1}}])
def test_malformed_style_blocks(project, tmp_path, break_it):
    path = tmp_path / "s.json"
    path.write_text(json.dumps(break_it(learn(project / NAME))), encoding="utf-8")
    with pytest.raises(ThemeError):
        load_style(path)
    assert gate.run(str(project), baseline=project, style=path)["verdict"] == "blocked"


def test_gate_style_flags_a_new_foreign_colour_only(project, tmp_path):
    head = tmp_path / "head"
    shutil.copytree(project, head)
    style = project
    assert gate.run(str(head), baseline=project, style=style)["verdict"] == "pass"
    _edit(_visual(head, "sales-by-country"), "#1F56BB", "#FF00FF")
    found = gate.run(str(head), baseline=project, style=style)
    assert [i["check"] for i in found["new"]] == ["style.off_style_colour"] and "#FF00FF" in found["new"][0]["message"]


def test_changed_units_are_a_note_not_a_style_failure(project, tmp_path):
    head = tmp_path / "head"
    shutil.copytree(project, head)
    path = _visual(head, "card-ab236b8f")
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["visual"].setdefault("objects", {}).setdefault("labels", [{"properties": {}}])[0]["properties"][
        "labelDisplayUnits"] = {"expr": {"Literal": {"Value": "1000D"}}}
    path.write_text(json.dumps(doc), encoding="utf-8")
    notes = meaning.compare(project / NAME, head / NAME)["notes"]
    assert [n["rule"] for n in notes] == ["number_format_changed"] and "1000D" in notes[0]["message"]
    result = gate.run(str(head), baseline=project, style_only=True)
    assert result["meaning"]["notes"] and not any(i["check"].startswith("meaning.") for i in result["new"])


# ---------------------------------------------------------------- fleet

def test_fleet_lists_only_exceptions_and_leaves_originals(project, tmp_path, capsys):
    folder = tmp_path / "reports"
    for name in ("a", "b"):
        shutil.copytree(EXAMPLE, folder / name)
    broken = folder / "c" / "Broken.Report"
    broken.mkdir(parents=True)
    (broken / "definition.pbir").write_text("{}", encoding="utf-8")
    before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    out = tmp_path / "out"
    assert main(["fleet", str(folder), "--style", str(project), "--out", str(out)]) == 1
    text = capsys.readouterr().out
    assert text.startswith("3 reports: 2 done") and "c/Broken.Report [refused]" in text and "a/Contoso" not in text
    assert {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()} == before
    assert json.loads((out / "fleet.json").read_text(encoding="utf-8"))["counts"]["refused"] == 1
    assert main(["fleet", str(folder), "--out", str(folder / "in")]) == 2
    assert main(["fleet", str(tmp_path / "none")]) == 2
    assert main(["fleet", str(folder), "--style", str(broken), "--out", str(tmp_path / "o2")]) == 2


def test_fleet_failed_validation_is_never_done(project, tmp_path):
    def bad(report, out, **_):
        return {"validation": {"state": "new_errors"}, "warnings": [], "integrity": "pass", "originalUnmodified": True,
                "coloursLeft": 0, "coloursChanged": 1, "open": "x", "exit": 2}
    result = fleet.fleet(project, tmp_path / "out", restyle=bad)
    assert result["counts"] == {"done": 0, "check": 0, "failed": 1, "refused": 0} and result["exit"] == 2


# ---------------------------------------------------------------- look

def _png(path, width=300, height=120, frame=None):
    """White window; `frame` = (left, right) columns with Desktop's dotted page edge."""
    rows = bytearray()
    for y in range(height):
        row = bytearray(b"\xff" * width * 3)
        for x in frame or ():
            if y % 4 < 2:
                row[x * 3:x * 3 + 3] = b"\x4b\x4b\x4b"
        rows += b"\0" + row
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(bytes(rows))) + chunk(b"IEND", b""))


class FakeDesktop:
    """Bridge stand-in: another person's window (pid 7) is always open."""

    def __init__(self, load=True, refuse=0, frame=(20, 232)):
        self.load, self.refuse, self.frame, self.opened, self.shots = load, refuse, frame, [], 0

    def _run(self, args):
        if args[0] == "open":
            path = Path(args[1])
            assert list(path.parent.rglob("cache.abf"))  # the copy has data
            self.opened.append(path)
            return 1, json.dumps({"launched": {"launchedProcessId": 100 + len(self.opened)}})  # exit 1 while loading
        assert args[args.index("--pid") + 1] == str(100 + len(self.opened))
        if self.refuse:
            self.refuse -= 1
            return 1, "not ready"
        self.shots += 1
        _png(Path(args[args.index("--output") + 1]), frame=self.frame)
        return 0, "{}"

    def status(self):
        mine = [{"pid": 100 + len(self.opened), "bridgeStatus": "connected" if self.load else "error",
                 "currentFilePath": str(self.opened[-1]) if self.load else None}] if self.opened else []
        return {"instances": [{"pid": 7, "bridgeStatus": "connected", "currentFilePath": "C:/other.pbip"}, *mine]}


@pytest.fixture
def closed(monkeypatch):
    pids = []
    monkeypatch.setattr(look, "_close", pids.append)
    monkeypatch.setattr(look.time, "sleep", lambda _s: None)
    return pids


def test_look_renders_changed_pages_from_copies_and_closes_only_its_windows(project, tmp_path, closed):
    head = tmp_path / "head"
    shutil.copytree(project, head, ignore=shutil.ignore_patterns(".pbi"))  # a restyled copy has no data
    _edit(_visual(head, "sales-by-country"), "#1F56BB", "#0B5FFF")
    port = FakeDesktop(refuse=2)
    result = look.look(head, project, tmp_path / "out", port=port)
    assert [p["name"] for p in result["pages"]] == ["Deep-dive insights"] and result["notes"] == []
    assert closed == [101, 102] and not any(p.exists() for p in port.opened)
    assert all(project not in p.parents and head not in p.parents for p in port.opened)
    assert png_size(Path(result["pages"][0]["after"])) == (213, 120)  # cropped to the page
    page = Path(result["html"]).read_text(encoding="utf-8")
    assert "before/01.png" in page and "after/01.png" in page
    assert len(result["reader_test"]["prompts"]) == 2


def test_look_same_report_opens_nothing(project, tmp_path, closed):
    port = FakeDesktop()
    assert look.look(project, project, tmp_path / "out", port=port)["pages"] == [] and not port.opened


def test_look_keeps_the_whole_window_when_the_page_is_not_found(project, tmp_path, closed):
    result = look.look(project, None, tmp_path / "out", ["Executive overview"], port=FakeDesktop(frame=None))
    assert png_size(Path(result["pages"][0]["after"])) == (300, 120)


def test_look_refusals(project, tmp_path, closed):
    with pytest.raises(BridgeUnavailable, match="did not load"):
        look.look(project, None, tmp_path / "a", port=FakeDesktop(load=False))
    assert closed == [101]
    with pytest.raises(BridgeUnavailable, match="not ready"):
        look.look(project, None, tmp_path / "b", port=FakeDesktop(refuse=99))
    with pytest.raises(ValueError, match="unknown page"):
        look.look(project, None, tmp_path / "c", ["Nope"], port=FakeDesktop())
    shutil.rmtree(project / "Contoso Retail.SemanticModel" / ".pbi")
    with pytest.raises(ValueError, match="no loaded data"):
        look.look(project, None, tmp_path / "d", port=FakeDesktop())


# ---------------------------------------------------------------- reader

@pytest.fixture
def folder(project, tmp_path):
    rows = [{"page": p, "name": i["name"], "before": f"b{n}.png", "after": f"a{n}.png"}
            for n, (p, i) in enumerate(look._pages(project / NAME).items(), 1)]
    assert len(reader.write_prompts(tmp_path, rows, project / NAME)) == 2
    return tmp_path


def _answer(folder, side, n, **changed):
    asked = json.loads((folder / "questions.json").read_text(encoding="utf-8"))
    (folder / f"answers-{side}-{n}.json").write_text(json.dumps({**dict.fromkeys(asked, "Europe"), **changed}), encoding="utf-8")


def test_reader_questions_and_verdicts(folder, capsys):
    text = (folder / "reader-after.txt").read_text(encoding="utf-8")
    assert "darker = higher" in text and "red, amber or green" in text and "b1.png" not in text
    for n in (1, 2, 3):
        _answer(folder, "before", n, p1q1="GM vs target")
        _answer(folder, "after", n, p1q1="gm vs target (red)")
    assert main(["reader", str(folder)]) == 0
    for n in (1, 2):
        _answer(folder, "after", n, p1q1="none")
    capsys.readouterr()
    assert main(["reader", str(folder)]) == 1
    changed = json.loads(capsys.readouterr().out)["changed"]
    assert [(c["id"], c["before"], c["after"]) for c in changed] == [("p1q1", "GM vs target", "none")]


def test_reader_never_passes_on_missing_or_split_answers(folder):
    with pytest.raises(ValueError, match="no answers-before"):
        reader.compare(folder)
    _answer(folder, "before", 1)
    _answer(folder, "before", 2, p1q1="Asia")  # the readers disagree about the original
    _answer(folder, "after", 1)
    result = reader.compare(folder)
    assert result["verdict"] == "blocked" and [u["id"] for u in result["unclear"]] == ["p1q1"]
    (folder / "answers-after-1.json").write_text("[1]", encoding="utf-8")
    assert _dispatch("vqs_reader", {"folder": str(folder)})["verdict"] == "blocked"
    (folder / "questions.json").write_text("[]", encoding="utf-8")
    assert _dispatch("vqs_reader", {"folder": str(folder)})["verdict"] == "blocked"


def test_reader_unreadable_is_not_an_answer(folder):
    _answer(folder, "before", 1)
    _answer(folder, "after", 1, p1q2="unreadable")
    assert reader.compare(folder)["verdict"] == "blocked"


def test_mcp_fleet_and_look(project, tmp_path):
    done = _dispatch("vqs_fleet", {"folder": str(project), "brand": "#0B5FFF", "out": str(tmp_path / "out")})
    assert done["verdict"] == "pass" and done["exceptions"] == [] and "reports" not in done
    assert _dispatch("vqs_look", {"report_dir": str(tmp_path / "missing")})["verdict"] == "blocked"
