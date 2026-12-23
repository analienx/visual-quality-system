"""Pipeline: measured facts to sealed verdict with no unknown-to-pass coercion."""
from __future__ import annotations

from vqs.pipeline import run_check


def _facts(**overrides):
    facts = {
        "rules": {
            "axis.display_values_not_distinct": {
                "numeric_ticks": [1.0, 2.0], "displayed_labels": ["1", "2"]},
            "typography.text_contrast": {
                "foreground": "#000000", "background": "#ffffff"},
            "axis.category_label_space": {
                "label_widths_px": [40.0, 40.0], "available_width_px": 200.0},
            "palette.semantic_consistency": {
                "assignments": [{"state": "good", "color": "#00ff00", "page": "p1"},
                                {"state": "good", "color": "#00ff00", "page": "p2"}]},
            "encoding.metric_unit_consistency": {
                "readings": [{"measure": "sales", "unit": "USD", "page": "p1"}]},
            "typography.format_declaration_consistency": {
                "readings": [{"cohort": "slicer/header.textSize", "visual": "a",
                              "page": "p1", "value": None}]},
        },
        "oracles": [
            {"question": "Total revenue?", "known_measures": ["revenue"]},
            {"oracle_scope": "abc", "run_scope": "abc"},
        ],
    }
    facts.update(overrides)
    return facts




def test_failing_rule_fails_run(tmp_path):
    facts = _facts()
    facts["rules"]["typography.text_contrast"] = {
        "foreground": "#777777", "background": "#888888"}
    result = run_check(facts)
    assert result["verdict"] == "fail"
    contrast = next(f for f in result["findings"]
                    if f["check"] == "typography.text_contrast")
    assert contrast["status"] == "fail"


def test_unknown_facts_block_without_coercion(tmp_path):
    facts = _facts()
    facts["rules"]["axis.display_values_not_distinct"] = {
        "numeric_ticks": None, "displayed_labels": None}
    result = run_check(facts)
    assert result["verdict"] == "blocked"


def test_unknown_rule_id_blocks_and_names_rule(tmp_path):
    result = run_check({"rules": {"chart.judgment": {}}})
    assert result["verdict"] == "blocked"
    assert result["findings"][0]["check"] == "chart.judgment"


def test_scope_mismatch_fails_clarification_blocks(tmp_path):
    mismatch = run_check({"oracles": [{"oracle_scope": "a", "run_scope": "b"}]})
    assert mismatch["verdict"] == "fail"
    vague = run_check({"oracles": [{"question": "How are we doing?",
                                    "known_measures": ["revenue"]}]})
    assert vague["verdict"] == "blocked"


def test_non_object_facts_block_without_run(tmp_path):
    from vqs.config import default_config
    from vqs.pipeline import review_report

    result = review_report(["not", "facts"], default_config())
    assert result["verdict"] == "blocked"
    assert result["blocked_reasons"] == ["facts must be an object"]




def test_scalar_params_block_instead_of_raising(tmp_path):
    hostile = {
        "axis.display_values_not_distinct": {"numeric_ticks": 5, "displayed_labels": 5},
        "axis.category_label_space": {"label_widths_px": 5, "available_width_px": 5},
        "encoding.metric_unit_consistency": {"readings": 5},
        "palette.semantic_consistency": {"assignments": 5},
    }
    for index, (rule_id, params) in enumerate(hostile.items()):
        result = run_check({"rules": {rule_id: params}})
        assert result["verdict"] == "blocked", rule_id
        assert result["findings"][0]["status"] == "blocked", rule_id


def test_non_string_oracle_question_blocks(tmp_path):
    result = run_check({"oracles": [{"question": 5, "known_measures": ["m"]}]})
    assert result["verdict"] == "blocked"


def test_empty_facts_block_with_no_findings(tmp_path):
    result = run_check({})
    assert result["verdict"] == "blocked"
    assert result["findings"] == []


def test_malformed_oracle_entries_block(tmp_path):
    for index, oracles in enumerate((["not-an-entry"], [{"unrelated": True}], "not-a-list")):
        result = run_check({"oracles": oracles})
        assert result["verdict"] == "blocked", oracles


def test_malformed_rule_entries_block(tmp_path):
    result = run_check({"rules": ["not-an-object"]})
    assert result["verdict"] == "blocked"
    assert result["findings"][0]["check"] == "rules"
    result = run_check({"rules": {"typography.text_contrast": "params"}})
    assert result["verdict"] == "blocked"






def _write_docx(path, *, with_document=True):
    import zipfile

    types = ('<?xml version="1.0" encoding="UTF-8"?>'
             '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Override PartName="/word/document.xml" ContentType="application/xml"/>'
             "</Types>")
    body = ('<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>Hi</w:t></w:r></w:p></w:body></w:document>")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", types)
        if with_document:
            archive.writestr("word/document.xml", body)








def _write_model(model_dir):
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "sales.tmdl").write_text(
        "table Sales\n\tcolumn Amount\n\tmeasure Total = SUM(Sales[Amount])\n"
        "\tmeasure Bare =\n", encoding="utf-8")
    return str(model_dir)


def test_resolved_bindings_pass(tmp_path):
    model = _write_model(tmp_path / "model")
    entry = {"model_dir": model,
             "bindings": [{"query_ref": "Sales.Amount"},
                          {"query_ref": "Sales.Total"}]}
    result = run_check({"models": [entry]})
    assert result["verdict"] == "pass"
    assert result["findings"][0]["check"] == "model:0"


def test_unknown_binding_fails(tmp_path):
    model = _write_model(tmp_path / "model")
    entry = {"model_dir": model, "bindings": [{"query_ref": "Nope.X"}]}
    result = run_check({"models": [entry]})
    assert result["verdict"] == "fail"
    assert result["findings"][0]["detail"]["checks"][0]["rule"] == \
        "missing_dimension_or_measure"


def test_expressionless_measure_blocks(tmp_path):
    model = _write_model(tmp_path / "model")
    entry = {"model_dir": model, "bindings": [{"query_ref": "Sales.Bare"}]}
    result = run_check({"models": [entry]})
    assert result["verdict"] == "blocked"


def test_stale_freshness_fails_missing_role_blocks(tmp_path):
    model = _write_model(tmp_path / "model")
    stale = {"model_dir": model, "bindings": [{"query_ref": "Sales.Amount"}],
             "freshness": {"bound_sha256": "a", "current_sha256": "b",
                           "label": "snap"}}
    assert run_check({"models": [stale]})["verdict"] == "fail"
    norole = {"model_dir": model, "bindings": [{"query_ref": "Sales.Amount"}],
              "rls_role": ""}
    assert run_check({"models": [norole]})["verdict"] == "blocked"


def test_missing_and_malformed_models_block(tmp_path):
    absent = run_check({"models": [{"model_dir": str(tmp_path / "nope"),
                                    "bindings": []}]})
    assert absent["verdict"] == "blocked"
    no_dir = run_check({"models": [{"bindings": []}]})
    assert no_dir["verdict"] == "blocked"
    not_list = run_check({"models": {"model_dir": "x"}})
    assert not_list["verdict"] == "blocked"
    assert not_list["findings"][0]["check"] == "models"
    model = _write_model(tmp_path / "model")
    vacuous = run_check({"models": [{"model_dir": model, "bindings": []}]})
    assert vacuous["verdict"] == "blocked"




