from vqs.config import default_config
from vqs.pipeline import inspect_report

"""CLI/MCP lane tests (WP-02): config, shared engine, CLI surface.

The engine never raises on bad input: every adverse case below pins a
blocked envelope (or CLI exit 2), never a crash and never a silent pass.
CLI/MCP parity is asserted by comparing envelopes, not by snapshotting
implementation output.
"""
import json
from pathlib import Path

import pytest

POWERBI_FIX = Path(__file__).parent / "powerbi" / "fixtures"
REPORT = str(POWERBI_FIX / "mini_report")
MODEL = str(POWERBI_FIX / "mini_model" / "definition")
INTERFACES = Path(__file__).parent / "fixtures" / "vqs_agent_first" / "interfaces"

ENVELOPE_KEYS = {"schema_version", "tool", "run_id", "run_dir", "scope",
                 "verdict", "coverage", "findings", "evidence",
                 "blocked_reasons", "next_actions", "provenance"}


def _plan(**overrides):
    base = {
        "operations": [{"type": "theme.set", "target": "visual",
                        "value": "#0F2A44"}],
        "write_targets": ["/cand/report.Report"],
        "rollback": "git checkout -- report.Report",
    }
    base.update(overrides)
    return base


def test_config_defaults_when_absent(tmp_path, monkeypatch) -> None:
    from vqs.config import default_config, load_config

    monkeypatch.chdir(tmp_path)
    config, issues = load_config()
    assert issues == []
    assert config == default_config()
    assert config["data_permissions"] == {"allow_cloud": False,
                                          "allow_desktop": False}


def test_config_sample_loads() -> None:
    from vqs.config import load_config

    config, issues = load_config(INTERFACES / "goal17_vqs.json")
    assert issues == []
    assert config["supported_states"] == ["alt", "default"]
    assert config["data_permissions"]["allow_desktop"] is True
    assert config["oracles"] == [{"oracle_scope": "page",
                                 "run_scope": "page"}]


def test_config_rejects_bad_shapes(tmp_path: Path) -> None:
    from vqs.config import default_config, load_config

    bad = tmp_path / "vqs.json"
    bad.write_text(json.dumps({"bogus": 1, "supported_states": [],
                               "data_permissions": {"allow_cloud": "yes"}}),
                   encoding="utf-8")
    config, issues = load_config(bad)
    assert config == default_config()
    assert len(issues) == 3
    bad.write_text("{oops", encoding="utf-8")
    _config, issues = load_config(bad)
    assert len(issues) == 1
    _config, issues = load_config(tmp_path / "absent.json")
    assert len(issues) == 1


def test_inspect_measures_mini_report() -> None:

    envelope = inspect_report(REPORT, MODEL)
    assert ENVELOPE_KEYS <= set(envelope)
    assert envelope["tool"] == "vqs.inspect"
    assert envelope["verdict"] == "pass"
    assert "rules" in envelope["facts"]
    digest = envelope["provenance"]["source_sha256"]
    assert isinstance(digest, str) and len(digest) == 64
    assert envelope["provenance"]["model_sha256"] is not None
    assert envelope["findings"] == []
    assert envelope["next_actions"]


def test_inspect_bad_inputs_block() -> None:

    assert inspect_report("tests/powerbi/fixtures/absent")["verdict"] == "blocked"
    assert inspect_report("")["verdict"] == "blocked"
    assert inspect_report(None)["verdict"] == "blocked"
    assert inspect_report(REPORT, 123)["verdict"] == "blocked"




def test_review_facts_fail_case(tmp_path: Path) -> None:
    from vqs.pipeline import review_report

    facts = {"rules": {"typography.text_contrast": {
        "foreground": "#000000", "background": "#000000"}}}
    envelope = review_report(facts, default_config())
    assert envelope["verdict"] == "fail"
    assert envelope["findings"][0]["severity"] == "error"






def test_review_config_oracles_flow(tmp_path: Path) -> None:
    from vqs.config import load_config
    from vqs.pipeline import merge_review_facts, review_report

    config, _ = load_config(INTERFACES / "goal17_vqs.json")
    envelope = review_report(merge_review_facts({"rules": {}}, config), config)
    oracles = [f for f in envelope["findings"]
               if f["check"].startswith("oracle:")]
    assert [f["check"] for f in oracles] == ["oracle:0", "oracle:1"]
    # The bare question names no known measure (clarify, honestly
    # blocked); the equal-scope oracle pair passes.
    assert oracles[0]["status"] == "blocked"
    assert oracles[1]["status"] == "pass"
















def test_review_malformed_config_oracles_block(tmp_path: Path) -> None:
    from vqs.pipeline import merge_review_facts, review_report

    config = {"oracles": ["junk", 7], "questions": "not-a-list"}
    envelope = review_report(merge_review_facts({"rules": {}}, config), config)
    assert envelope["verdict"] == "blocked"
    oracles = [f for f in envelope["findings"]
               if f["check"].startswith("oracle:")]
    assert len(oracles) == 3
    assert all(f["status"] == "blocked" for f in oracles)








def test_inspect_non_utf8_bytes_block(tmp_path: Path) -> None:
    from vqs.powerbi.measure import measure_report

    model = tmp_path / "model"
    bad = model / "tables" / "T.tmdl"
    bad.parent.mkdir(parents=True)
    bad.write_bytes(b"table T\n\n\xff\xfe not utf-8")
    with pytest.raises(UnicodeDecodeError):
        measure_report(REPORT, str(model))
    envelope = inspect_report(REPORT, str(model))
    assert envelope["verdict"] == "blocked"


