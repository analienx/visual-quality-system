"""Ordinary .pbix files: only the report changes, and a file that is not what it claims is refused in plain words."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from vqs import web
from vqs.check import check, question
from vqs.cli import main
from vqs.fleet import find_reports
from vqs.gate import run as gate
from vqs.mcp.server import _dispatch
from vqs.pbix import PbixError, pack, unpack
from vqs.powerbi.author import mscli
from vqs.trail import about

EXAMPLE = next((Path(__file__).parents[1] / "examples" / "contoso-retail-verified").glob("*.Report"))
TYPES = ('\ufeff<?xml version="1.0" encoding="utf-8"?><Types><Default Extension="json" ContentType=""/>'
         '<Override PartName="/SecurityBindings" ContentType=""/><Override PartName="/DataModel" ContentType=""/></Types>')
DATA = bytes(range(256)) * 5000


def write(path: Path, model: bytes = DATA, extra: dict[str, bytes] | None = None, report: Path | None = EXAMPLE) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Version", "1.32".encode("utf-16-le"))
        archive.writestr("[Content_Types].xml", TYPES.encode())
        archive.writestr("DataModel", model, compress_type=zipfile.ZIP_STORED)
        archive.writestr("SecurityBindings", b"signed for one user")
        for file in sorted(report.rglob("*")) if report else []:
            if file.is_file() and file.name not in ("definition.pbir", ".platform"):
                archive.write(file, "Report/" + file.relative_to(report).as_posix())
        for name, body in (extra or {}).items():
            archive.writestr(name, body)
    return path


@pytest.fixture
def pbix(tmp_path, monkeypatch):
    monkeypatch.setattr(mscli, "validate", lambda _: {"status": "missing", "note": "not on PATH"})
    return write(tmp_path / "Sales 2026.pbix")


def test_restyle_changes_only_the_report(pbix, tmp_path, capsys):
    before = pbix.read_bytes()
    assert main(["restyle", str(pbix), "--brand", "#7A1FA2", "--mode", "dark", "--out", str(tmp_path / "out")]) == 2  # not validated
    new = tmp_path / "out" / "Sales 2026 dark.pbix"
    assert str(new) in capsys.readouterr().out
    assert pbix.read_bytes() == before
    with zipfile.ZipFile(pbix) as old, zipfile.ZipFile(new) as now:
        assert now.testzip() is None
        assert now.read("DataModel") == DATA and now.getinfo("DataModel").compress_type == zipfile.ZIP_STORED
        assert now.read("Version") == old.read("Version")
        assert "SecurityBindings" not in now.namelist()
        types = now.read("[Content_Types].xml")
        assert types.startswith(b"\xef\xbb\xbf") and b"SecurityBindings" not in types and b'"/DataModel"' in types
        assert {n for n in old.namelist() if n.endswith("visual.json")} == {n for n in now.namelist() if n.endswith("visual.json")}
        assert not {n for n in now.namelist() if n.endswith((".pbir", ".bim"))}
    result = gate(str(new), baseline=pbix, style_only=True)
    assert result["verdict"] == "pass" and result["report"] == str(new) and result["baseline"] == str(pbix)


def test_a_closed_data_model_is_said_when_a_number_is_followed(pbix):
    text = about(pbix, ["Executive overview"])
    assert "PAGE Executive overview" in text and "not readable here" in text


def test_unpack_and_pack_give_back_the_same_report(pbix, tmp_path):
    same = pack(pbix, unpack(pbix, tmp_path / "x"), tmp_path / "same.pbix")
    with zipfile.ZipFile(pbix) as old, zipfile.ZipFile(same) as now:
        for name in set(old.namelist()) - {"SecurityBindings", "[Content_Types].xml"}:
            assert now.read(name) == old.read(name), name


def test_gate_sees_another_data_model(pbix, tmp_path):
    other = write(tmp_path / "other.pbix", model=DATA + b"x")
    assert gate(str(other), baseline=pbix)["verdict"] == "pass"
    strict = gate(str(other), baseline=pbix, style_only=True)
    assert strict["verdict"] == "fail" and "model" in strict["new"][0]["message"]


def test_nothing_is_overwritten(pbix, tmp_path, capsys):
    target = tmp_path / "taken.pbix"
    target.write_bytes(b"mine")
    assert main(["restyle", str(pbix), "--out", str(target)]) == 2
    assert "already exists" in capsys.readouterr().out and target.read_bytes() == b"mine"
    assert main(["restyle", str(pbix), "--out", str(pbix)]) == 2


@pytest.mark.parametrize("name", ["Report/../../evil.json", "Report/a\\..\\evil.json", "Report/C:/evil.json", "Report//evil.json",
                                  "Report/definition/con:stream", "Report/definition/ends. /x.json"])
def test_unsafe_names_are_refused(tmp_path, name):
    bad = write(tmp_path / "bad.pbix", extra={"Report/PLACE": b"{}"})
    raw, place = bad.read_bytes(), b"Report/PLACE"
    bad = write(tmp_path / "bad2.pbix", extra={name: b"{}"}) if "\\" not in name else bad
    if "\\" in name:  # zipfile rewrites a backslash on Windows, an attacker does not
        name = "Report/..\\e"
        assert len(name) < len(place)
        bad.write_bytes(raw.replace(place, name.encode().ljust(len(place), b"x")))
    with pytest.raises(PbixError, match=r"unsafe file name|same file name"):
        unpack(bad, tmp_path / "x")
    assert not list(tmp_path.rglob("*evil*"))


def test_files_that_cannot_be_used_say_why(tmp_path, monkeypatch):
    def reason(path):
        for result in (gate(str(path), baseline=path), check(path), web.open_report(str(path))):
            text = result.get("reason") or result["error"]
            assert "Traceback" not in text
        return text

    protected = tmp_path / "p.pbix"
    protected.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 600)
    assert "encrypted" in reason(protected)
    junk = tmp_path / "junk.pbix"
    junk.write_bytes(b"PK\x03\x04 not really")
    assert "not a readable .pbix" in reason(junk)
    assert "older format" in reason(write(tmp_path / "old.pbix", report=None, extra={"Report/Layout": b"{}"}))
    assert "no Power BI report" in reason(write(tmp_path / "none.pbix", report=None))
    assert "file not found" in reason(tmp_path / "missing.pbix")
    good = write(tmp_path / "cut.pbix")
    raw = bytearray(good.read_bytes())
    at = raw.index(b"Report/definition/report.json") + 40
    raw[at:at + 40] = b"\0" * 40
    good.write_bytes(raw)
    assert "damaged" in reason(good)
    monkeypatch.setattr("vqs.pbix._MAX_REPORT", 1000)
    assert "too large" in reason(write(tmp_path / "bomb.pbix"))


def test_malformed_report_inside_blocks(tmp_path):
    folder = tmp_path / "broken.Report"
    page = folder / "definition" / "pages" / "p1"
    page.mkdir(parents=True)
    for body in ("[]", '{"objects": [1], "filterConfig": {"filters": [3, {"isHiddenInViewMode": true, "filter": {"Where": [1]}}]}}'):
        (folder / "definition" / "report.json").write_text(body, encoding="utf-8")
        (page / "page.json").write_text(body, encoding="utf-8")
        file = write(tmp_path / "broken.pbix", report=folder)
        assert check(file)["verdict"] in ("blocked", "pass")
        assert "error" in web.open_report(str(file))


def test_a_command_for_projects_says_what_to_do(pbix, capsys):
    assert main(["set", str(pbix), "--apply", "all"]) == 2
    assert "Save as > Power BI project" in capsys.readouterr().out


def test_fleet_and_agents_take_pbix(pbix, tmp_path):
    assert find_reports(tmp_path) == [pbix]
    result = _dispatch("vqs_restyle", {"report_dir": str(pbix), "brand": "#0B5FFF", "out": str(tmp_path / "agent.pbix")})
    assert result["open"] == str(tmp_path / "agent.pbix") and zipfile.is_zipfile(result["open"])
    assert _dispatch("vqs_check", {"report_dir": str(pbix)})["verdict"] in ("pass", "needs_review")
    assert "Sales 2026.Report" in _dispatch("vqs_xray", {"report_dir": str(pbix), "brief": True})["brief"]


def test_the_web_page_uses_the_same_engine(pbix, tmp_path):
    found = web.open_report(str(pbix))
    assert found["name"] == "Sales 2026.pbix" and len(found["pages"]) > 1 and {x["mode"] for x in found["looks"]} == {"light", "dark"}
    drawn = web.sketch(str(pbix), found["pages"][0], {"brand": "#FFE000", "mode": "light"})
    assert drawn["svg"].startswith("<svg") and "<script" not in drawn["svg"] and "#FFE000 is hard to see" in drawn["notes"][0]
    assert "error" in web.sketch(str(pbix), found["pages"][0], {"brand": "blue", "mode": "light"})
    target = tmp_path / "new.pbix"
    done = web.make(str(pbix), str(target), {"style": str(pbix)})
    assert done["ok"] and zipfile.is_zipfile(target)
    json.dumps([found, drawn, done])  # plain data for the page


def test_formulas_come_from_a_saved_model_script(tmp_path):
    from vqs.check import _formulas, _model
    from vqs.pbix import SCRIPTS, _saved_scripts

    script = ("createOrReplace\r\n\r\n\tmodel Model\r\n\r\n\t\ttable T\r\n\r\n\t\t\tmeasure Goal = ```\r\n\t\t\t\t\t[Won] -- not the plan\r\n"
              "\t\t\t\t\t* 0.6\r\n\t\t\t\t\t```\r\n\t\t\tmeasure Won = SUM(T[Sales])\r\n\r\n\t\t\tpartition T = m\r\n\t\t\t\tsource = Sql.Database(\"secret-server\")\r\n")
    with zipfile.ZipFile(tmp_path / "a.zip", "w") as archive:
        archive.writestr("TMDLScripts/Script%201.tmdl", script.encode("utf-16-le"))
        archive.writestr("TMDLScripts/broken.tmdl", b"\xff\xfe\x00")
    with zipfile.ZipFile(tmp_path / "a.zip") as archive:
        _saved_scripts(archive, tmp_path / SCRIPTS)
    dax, _, _, note = _model(None, tmp_path / "R.Report")
    text = "\n".join(_formulas(dax, note, {"Goal", "Gone"}))
    assert "Goal = [Won] * 0.6" in text and "Won = SUM(T[Sales])" in text and "no formula found for: Gone" in text
    assert "secret-server" not in text and "may be older" in text


@pytest.mark.parametrize("schema,known", [
    ({"model": {"tables": [{"name": "T", "measures": [{"name": "Goal", "expression": ["[Won]", "* 0.6"]}, {"name": "Won", "expression": "SUM(T[Sales])"}]}]}}, True),
    ({"model": {"tables": [3, {"name": "T", "measures": {"Goal": 1}, "columns": [None]}], "relationships": "none"}}, False),
    ({"model": []}, False), ([], False), (None, False)])
def test_a_template_works_like_a_file_and_shows_its_formulas(pbix, tmp_path, schema, known):
    from vqs.check import formulas

    body = b"\x00\xd8 not json" if schema is None else json.dumps(schema).encode("utf-16-le")
    template = write(tmp_path / "Sales.pbit", extra={"DataModelSchema": body})
    assert find_reports(tmp_path) == [pbix, template]
    assert formulas(unpack(template, tmp_path / "x")) == ({"Goal": "[Won] * 0.6", "Won": "SUM(T[Sales])"} if known else {})
    assert check(template)["verdict"] in ("pass", "needs_review") and question(template)
    try:
        assert "PAGE Executive overview" in about(template, ["Executive overview"])
    except ValueError as exc:
        assert not known and "malformed" in str(exc)
    if known:
        assert "Goal = [Won] * 0.6" in about(template, ["Goal"])
        assert main(["restyle", str(template), "--brand", "#7A1FA2", "--out", str(tmp_path / "out")]) == 2  # not validated
        new = tmp_path / "out" / "Sales light.pbit"
        with zipfile.ZipFile(new) as now:
            assert now.read("DataModelSchema") == body
        assert gate(str(new), baseline=template, style_only=True)["verdict"] == "pass"


def test_a_template_is_not_turned_into_another_kind_of_file(tmp_path, capsys):
    from vqs.look import look

    template = write(tmp_path / "Sales.pbit")
    assert main(["restyle", str(template), "--brand", "#7A1FA2", "--out", str(tmp_path / "new.pbix")]) == 2
    assert "must end in .pbit" in capsys.readouterr().out and not (tmp_path / "new.pbix").exists()
    with pytest.raises(ValueError, match="holds no data"):
        look(template, port=object())
