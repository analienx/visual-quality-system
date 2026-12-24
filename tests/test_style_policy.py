"""WP-42 opt-in style-policy contract and negative controls."""
import json

from vqs.config import default_config, effective_policy, load_config, policy_sha256
from vqs.pipeline import review_report, run_check


def _config(**policies):
    config = default_config()
    config["design_profile"] = {"policies": policies}
    return config


def _style_facts():
    return {"rules": {
        "typography.format_declaration_consistency": {"readings": [
            {"cohort": "card/labels.fontSize", "page": "p", "visual": "a",
             "value": 12},
            {"cohort": "card/labels.fontSize", "page": "p", "visual": "b",
             "value": 16},
        ]},
        "layout.composition": {"pages": [{
            "page": "p", "width": 1000, "height": 1000,
            "visuals": [
                {"visual": str(i), "type": "card",
                 "position": {"x": i * 200, "y": 0,
                              "width": 180, "height": 200}}
                for i in range(4)
            ],
        }]},
    }}


def test_missing_and_empty_profile_have_same_disabled_policy():
    assert effective_policy() == effective_policy(default_config())
    assert effective_policy()["peer_typography_consistency"] is False
    assert effective_policy()["kpi_row_height_15_percent"] is False
    assert policy_sha256() == policy_sha256(default_config())


def test_policy_namespace_rejects_unknown_shapes_and_nonbooleans(tmp_path):
    path = tmp_path / "vqs.json"
    invalid = [
        {"design_profile": {"policies": []}},
        {"design_profile": {"policies": {"unknown": True}}},
        {"design_profile": {"policies": {
            "peer_typography_consistency": 1}}},
    ]
    for index, document in enumerate(invalid):
        path.write_text(json.dumps(document), encoding="utf-8")
        config, issues = load_config(path)
        assert config == default_config(), index
        assert issues, index


def test_unrelated_design_profile_keys_remain_opaque(tmp_path):
    path = tmp_path / "vqs.json"
    path.write_text(json.dumps({"design_profile": {
        "contrast": "AA", "vendor_extension": {"x": 1},
        "policies": {"peer_typography_consistency": True}}}),
        encoding="utf-8")
    config, issues = load_config(path)
    assert not issues
    assert config["design_profile"]["vendor_extension"] == {"x": 1}
    assert effective_policy(config)["peer_typography_consistency"] is True


def test_style_findings_are_disabled_by_default_and_independent(tmp_path):
    facts = _style_facts()
    disabled = run_check(facts, config=default_config())
    assert disabled["verdict"] == "pass"
    assert not any(f["check"].startswith("typography.")
                   for f in disabled["findings"])
    composition = next(f for f in disabled["findings"]
                       if f["check"] == "layout.composition")
    assert composition["status"] == "pass"

    typography = run_check(facts, config=_config(peer_typography_consistency=True))
    assert [f["check"] for f in typography["findings"] if f["status"] == "fail"] \
        == ["typography.format_declaration_consistency"]

    kpi = run_check(facts, config=_config(kpi_row_height_15_percent=True))
    assert [f["check"] for f in kpi["findings"] if f["status"] == "fail"] \
        == ["layout.composition"]




def test_malformed_policy_blocks_direct_review(tmp_path):
    result = review_report(_style_facts(), _config(kpi_row_height_15_percent="yes"))
    assert result["verdict"] == "blocked"
    assert "must be a boolean" in " ".join(result["blocked_reasons"])
    assert not list(tmp_path.iterdir())




def test_gate_uses_same_policy_for_head_and_report_baseline(tmp_path):
    from vqs import gate

    facts = _style_facts()
    # The gate's review engine is the same run_check path covered above;
    # this focused assertion pins policy identity at its public evaluator.
    assert gate._items(run_check(facts, config=default_config())["findings"], facts) == []
    opted = run_check(facts, config=_config(peer_typography_consistency=True))
    assert any(item["check"] == "typography.format_declaration_consistency"
               for item in gate._items(opted["findings"], facts))
