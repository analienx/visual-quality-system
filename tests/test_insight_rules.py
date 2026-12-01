"""Rule tests: insight duplication (INS-01) and chart practice (CHT-01/02)."""
from copy import deepcopy
from pathlib import Path

import pytest

from vqs.design_rules import (
    decomposition_tree_dimensions,
    map_location_binding,
)
from vqs.design_rules import (
    insight_no_cross_page_duplicate_grain as _cross_page_duplicate,
)
from vqs.design_rules import (
    insight_no_duplicate_grain as _duplicate,
)

SALES = "Fact Sales.Revenue"
REGION = "Dim Store.Region"
CHANNEL = "Dim Store.Channel"
CATEGORY = "Dim Product.Category"
CONTRACT = "vqs.insight-comparison/2"


def insight_no_duplicate_grain(visuals):
    return _duplicate(visuals, comparison_contract=CONTRACT)


def insight_no_cross_page_duplicate_grain(visuals):
    return _cross_page_duplicate(visuals, comparison_contract=CONTRACT)


def _grain(page, visual, vtype, measures, dimensions, filtered=0):
    bindings = []
    for role, kind, refs in (("value", "Measure", measures),
                             ("category", "Column", dimensions)):
        for ref in refs:
            entity, _, prop = ref.rpartition(".")
            bindings.append({"role": role, "class": "measure" if kind == "Measure" else "dimension",
                             "kind": kind, "entity": entity, "property": prop,
                             "aggregation": None, "target_kind": kind})
    empty = {"state": "complete", "predicates": []}
    filters = {"report": empty, "page": empty,
               "visual": {"state": "unsupported", "predicates": []} if filtered else empty}
    return {"page": page, "visual": visual, "type": vtype,
            "measures": list(measures), "dimensions": list(dimensions),
            "valued_filters": filtered,
            "analysis": {"contract": CONTRACT,
                         "bindings": {"state": "complete", "items": bindings},
                         "filters": filters,
                         "presentation": {"state": "complete", "mode": "source_value"}}}


def test_additional_dimension_does_not_prove_duplicate() -> None:
    """A tree with an additional category answers a different question."""
    result = insight_no_duplicate_grain([
        _grain("P1", "sales-by-region", "map", [SALES], [REGION]),
        _grain("P1", "what-drives-sales", "decompositionTreeVisual",
               [SALES], [REGION, CATEGORY]),
        _grain("P1", "sales-by-channel", "donutChart", [SALES], [CHANNEL])])
    assert result["status"] == "pass"
    assert result["evidence"]["conflicts"] == []


def test_twin_cards_same_grain_fail() -> None:
    result = insight_no_duplicate_grain([
        _grain("P1", "card-a", "card", [SALES], []),
        _grain("P1", "card-b", "card", [SALES], [])])
    assert result["status"] == "fail"
    assert result["evidence"]["conflicts"][0]["kind"] == "same_grain"


def test_card_and_breakdown_pass() -> None:
    """A total beside its breakdown is coherence, not duplication."""
    result = insight_no_duplicate_grain([
        _grain("P1", "cardx", "card", [SALES], []),
        _grain("P1", "chart", "columnChart", [SALES], [REGION])])
    assert result["status"] == "pass"


def test_valued_filters_skip_pair() -> None:
    result = insight_no_duplicate_grain([
        _grain("P1", "card-a", "card", [SALES], []),
        _grain("P1", "card-b", "card", [SALES], [], filtered=1)])
    assert result["status"] == "unknown"
    assert result["evidence"]["skipped_filtered_pairs"] == 1


def test_cross_page_pairs_ignored() -> None:
    result = insight_no_duplicate_grain([
        _grain("P1", "card-a", "card", [SALES], []),
        _grain("P2", "card-b", "card", [SALES], [])])
    assert result["status"] == "pass"
    assert result["evidence"]["pairs_compared"] == 0


def test_grain_unknown_on_missing_or_invalid() -> None:
    assert insight_no_duplicate_grain(None)["status"] == "unknown"
    assert insight_no_duplicate_grain([])["status"] == "unknown"
    assert insight_no_duplicate_grain([{"page": "P1"}])["status"] == "unknown"


def test_tree_two_dimensions_pass() -> None:
    result = decomposition_tree_dimensions([{
        "page": "P1", "visual": "treevis", "analyze": [SALES],
        "explain_by": [REGION, CATEGORY], "unrecognized_roles": False}])
    assert result["status"] == "pass"


def test_tree_single_dimension_fails() -> None:
    result = decomposition_tree_dimensions([{
        "page": "P2", "visual": "thintree", "analyze": [SALES],
        "explain_by": [REGION], "unrecognized_roles": False}])
    assert result["status"] == "fail"
    assert result["evidence"]["conflicts"] == [{
        "kind": "too_few_dimensions", "page": "P2", "visual": "thintree",
        "distinct_dimensions": 1}]


def test_tree_duplicate_and_missing_analyze_fail() -> None:
    result = decomposition_tree_dimensions([
        {"page": "P1", "visual": "dup", "analyze": [SALES],
         "explain_by": [REGION, REGION, CATEGORY],
         "unrecognized_roles": False},
        {"page": "P1", "visual": "empty", "analyze": [],
         "explain_by": [REGION, CATEGORY], "unrecognized_roles": False}])
    kinds = [c["kind"] for c in result["evidence"]["conflicts"]]
    assert result["status"] == "fail"
    assert kinds == ["duplicate_dimension", "missing_analyze"]


def test_tree_unrecognized_roles_unknown() -> None:
    result = decomposition_tree_dimensions([{
        "page": "P1", "visual": "odd", "analyze": [], "explain_by": [],
        "unrecognized_roles": True}])
    assert result["status"] == "unknown"
    assert decomposition_tree_dimensions([])["status"] == "unknown"


def test_map_geo_pass_non_geo_fail() -> None:
    good = map_location_binding([{
        "page": "P1", "visual": "geomap", "type": "map",
        "locations": ["Dim Store.Country"],
        "categories": {"Dim Store.Country": "Country"}}])
    assert good["status"] == "pass"
    bad = map_location_binding([{
        "page": "P1", "visual": "urlmap", "type": "filledMap",
        "locations": ["Dim Store.Photo"],
        "categories": {"Dim Store.Photo": "ImageUrl"}}])
    assert bad["status"] == "fail"
    assert bad["evidence"]["conflicts"][0]["kind"] == "non_geographic_binding"


def test_map_without_location_fails() -> None:
    result = map_location_binding([{
        "page": "P2", "visual": "lostmap", "type": "map",
        "locations": [], "categories": {}}])
    assert result["status"] == "fail"
    assert result["evidence"]["conflicts"][0]["kind"] == "no_location_field"


def test_map_uncategorized_unknown() -> None:
    result = map_location_binding([{
        "page": "P1", "visual": "mapvis", "type": "map",
        "locations": [REGION], "categories": {REGION: None}}])
    assert result["status"] == "unknown"
    assert map_location_binding([])["status"] == "unknown"


def test_pipeline_runs_new_rules(tmp_path: Path) -> None:
    from vqs.pipeline import run_check
    facts = {"rules": {
        "insight.no_duplicate_grain": {"comparison_contract": CONTRACT, "visuals": [
            _grain("P1", "a", "card", [SALES], []),
            _grain("P1", "b", "card", [SALES], [])]},
        "chart.decomposition_tree_dimensions": {"trees": [
            {"page": "P1", "visual": "t", "analyze": [SALES],
             "explain_by": [REGION, CATEGORY],
             "unrecognized_roles": False}]}}}
    result = run_check(facts, tmp_path, run_id="insight-pipeline")
    assert result["verdict"] == "fail"
    assert {f["check"] for f in result["findings"]} == {
        "insight.no_duplicate_grain", "chart.decomposition_tree_dimensions"}

def test_same_grain_dimensioned_twins_fail() -> None:
    result = insight_no_duplicate_grain([
        _grain("P1", "chart-a", "columnChart", [SALES], [REGION]),
        _grain("P1", "chart-b", "barChart", [SALES], [REGION])])
    assert result["status"] == "fail"
    assert result["evidence"]["conflicts"][0]["kind"] == "same_grain"


def test_additional_dimension_is_distinct_in_reverse_order() -> None:
    pair = [[SALES], [REGION, CATEGORY]]
    flipped = insight_no_duplicate_grain([
        _grain("P1", "tree", "decompositionTreeVisual", *pair),
        _grain("P1", "map", "map", [SALES], [REGION])])
    assert flipped["status"] == "pass"
    assert flipped["evidence"]["conflicts"] == []


def test_tree_fail_survives_unrecognized_sibling() -> None:
    result = decomposition_tree_dimensions([
        {"page": "P1", "visual": "thin", "analyze": [SALES],
         "explain_by": [REGION], "unrecognized_roles": False},
        {"page": "P1", "visual": "odd", "analyze": [], "explain_by": [],
         "unrecognized_roles": True}])
    assert result["status"] == "fail"
    assert result["evidence"]["conflicts"][0]["kind"] == "too_few_dimensions"
    assert result["evidence"]["unverified"] == ["P1/odd"]


def test_map_fail_needs_every_column_non_geographic() -> None:
    mixed = map_location_binding([{
        "page": "P1", "visual": "map", "type": "map",
        "locations": [REGION, "Dim Store.Photo"],
        "categories": {REGION: None, "Dim Store.Photo": "ImageUrl"}}])
    assert mixed["status"] == "unknown"
    geo = map_location_binding([{
        "page": "P1", "visual": "map", "type": "map",
        "locations": [REGION, "Dim Store.Country"],
        "categories": {REGION: "ImageUrl", "Dim Store.Country": "Country"}}])
    assert geo["status"] == "pass"
    empty_cat = map_location_binding([{
        "page": "P1", "visual": "map", "type": "map",
        "locations": [REGION], "categories": {REGION: ""}}])
    assert empty_cat["status"] == "unknown"
    all_bad = map_location_binding([{
        "page": "P1", "visual": "map", "type": "map",
        "locations": [REGION, "Dim Store.Photo"],
        "categories": {REGION: "WebUrl", "Dim Store.Photo": "ImageUrl"}}])
    assert all_bad["status"] == "fail"


def test_unhashable_and_untyped_elements_are_unknown() -> None:
    assert map_location_binding([{
        "page": "P1", "visual": "map", "type": "map",
        "locations": [["nested"]], "categories": {}}])["status"] == "unknown"
    assert decomposition_tree_dimensions([{
        "page": "P1", "visual": "t", "analyze": [5],
        "explain_by": [], "unrecognized_roles": False}])["status"] == "unknown"

def test_cross_page_same_grain_fails() -> None:
    result = insight_no_cross_page_duplicate_grain([
        _grain("P1", "chart-a", "columnChart", [SALES], [REGION]),
        _grain("P2", "chart-b", "barChart", [SALES], [REGION])])
    assert result["status"] == "fail"
    conflict = result["evidence"]["conflicts"][0]
    assert conflict["kind"] == "same_grain"
    assert conflict["pages"] == ["P1", "P2"]
    assert conflict["visuals"] == ["P1/chart-a", "P2/chart-b"]
    assert conflict["types"] == ["barChart", "columnChart"]
    assert conflict["measures"] == [SALES]
    assert conflict["dimensions"] == [REGION]
    assert conflict["comparison_contract"] == CONTRACT
    assert len(conflict["signature_sha256"]) == 64


def test_cross_page_cards_and_same_page_pass() -> None:
    cards = insight_no_cross_page_duplicate_grain([
        _grain("P1", "card-a", "card", [SALES], []),
        _grain("P2", "card-b", "card", [SALES], [])])
    assert cards["status"] == "pass"
    same_page = insight_no_cross_page_duplicate_grain([
        _grain("P1", "a", "card", [SALES], []),
        _grain("P1", "b", "card", [SALES], [])])
    assert same_page["status"] == "pass"
    assert same_page["evidence"]["pairs_compared"] == 0
    assert insight_no_cross_page_duplicate_grain([])["status"] == "unknown"


def test_cross_page_additional_dimension_does_not_prove_duplicate() -> None:
    result = insight_no_cross_page_duplicate_grain([
        _grain("P1", "tree", "decompositionTreeVisual",
               [SALES], [REGION, CATEGORY]),
        _grain("P2", "map", "map", [SALES], [REGION])])
    assert result["status"] == "pass"
    assert result["evidence"]["conflicts"] == []


def test_legacy_duplicate_inputs_are_unverified() -> None:
    pair = [_grain("P", "a", "card", [SALES], []),
            _grain("P", "b", "card", [SALES], [])]
    for item in pair:
        item.pop("analysis")
    assert _duplicate(pair)["status"] == "unknown"
    assert _duplicate(pair, comparison_contract=CONTRACT)["status"] == "unknown"


def test_role_aggregation_and_presentation_changes_are_distinct() -> None:
    first = _grain("P", "a", "columnChart", [SALES], [REGION])
    second = deepcopy(first)
    second["visual"] = "b"
    second["analysis"]["bindings"]["items"][1]["role"] = "series"
    assert insight_no_duplicate_grain([first, second])["status"] == "pass"

    second = deepcopy(first)
    second["visual"] = "b"
    first["analysis"]["bindings"]["items"][0].update(kind="Aggregation", aggregation=0)
    second["analysis"]["bindings"]["items"][0].update(kind="Aggregation", aggregation=1)
    assert insight_no_duplicate_grain([first, second])["status"] == "pass"

    second = deepcopy(first)
    second["visual"] = "b"
    second["analysis"]["presentation"]["mode"] = "percent_of_total"
    assert insight_no_duplicate_grain([first, second])["status"] == "pass"


def test_filter_predicates_are_compared_in_each_scope() -> None:
    first = _grain("P", "a", "card", [SALES], [])
    predicate = {"operator": "in", "entity": "D", "property": "Region",
                 "values": ["'North'", "'South'"]}
    for scope in ("report", "page", "visual"):
        second = deepcopy(first)
        second["visual"] = "b"
        first["analysis"]["filters"][scope] = {
            "state": "complete", "predicates": [predicate]}
        second["analysis"]["filters"][scope] = {
            "state": "complete", "predicates": [{**predicate, "values": ["'South'", "'North'"]}]}
        assert insight_no_duplicate_grain([first, second])["status"] == "fail"
        second["analysis"]["filters"][scope]["predicates"][0]["values"] = ["'East'"]
        assert insight_no_duplicate_grain([first, second])["status"] == "pass"
        first["analysis"]["filters"][scope] = {"state": "complete", "predicates": []}


@pytest.mark.parametrize("bad", [None, [], 1, {"state": "complete", "items": [
    {"role": [], "class": "measure", "kind": "Measure", "entity": "S",
     "property": "M", "aggregation": None}]}])
def test_malformed_binding_evidence_is_unknown(bad) -> None:
    first = _grain("P", "a", "card", [SALES], [])
    second = _grain("P", "b", "card", [SALES], [])
    second["analysis"]["bindings"] = bad
    assert insight_no_duplicate_grain([first, second])["status"] == "unknown"


def test_failure_retains_unverified_sibling_pairs() -> None:
    first = _grain("P", "a", "card", [SALES], [])
    second = _grain("P", "b", "card", [SALES], [])
    unknown = _grain("P", "c", "card", [SALES], [])
    unknown["analysis"]["presentation"] = {"state": "unsupported", "mode": None}
    result = insight_no_duplicate_grain([first, second, unknown])
    assert result["status"] == "fail"
    assert len(result["evidence"]["conflicts"]) == 1
    assert len(result["evidence"]["unverified_pairs"]) == 2
    assert result["evidence"]["unverified_pairs"][0]["missing_components"] == ["presentation"]


def test_aggregation_without_function_is_unverified() -> None:
    first = _grain("P", "a", "card", [SALES], [])
    second = _grain("P", "b", "card", [SALES], [])
    second["analysis"]["bindings"]["items"][0].update(kind="Aggregation", aggregation=None)
    assert insight_no_duplicate_grain([first, second])["status"] == "unknown"


@pytest.mark.parametrize("changed", ["legacy", "binding"])
def test_contradictory_evidence_is_unknown_through_pipeline(tmp_path: Path, changed: str) -> None:
    from vqs.pipeline import run_check

    first = _grain("P", "a", "card", [SALES], [])
    second = _grain("P", "b", "card", [SALES], [])
    if changed == "legacy":
        second["measures"] = ["Fact Sales.Profit"]
    else:
        second["analysis"]["bindings"]["items"][0]["property"] = "Profit"
    facts = {"rules": {"insight.no_duplicate_grain": {
        "comparison_contract": CONTRACT, "visuals": [first, second]}}}
    result = run_check(facts, tmp_path, run_id="contradictory")
    assert result["findings"][0]["status"] == "blocked"


def test_aggregate_target_kind_is_compared() -> None:
    first = _grain("P", "a", "card", [SALES], [])
    second = _grain("P", "b", "card", [SALES], [])
    first["analysis"]["bindings"]["items"][0].update(
        kind="Aggregation", aggregation=0, target_kind="Column")
    second["analysis"]["bindings"]["items"][0].update(
        kind="Aggregation", aggregation=0, target_kind="Measure")
    assert insight_no_duplicate_grain([first, second])["status"] == "pass"


def test_wrong_shaped_aggregate_target_is_unknown() -> None:
    first = _grain("P", "a", "card", [SALES], [])
    second = _grain("P", "b", "card", [SALES], [])
    second["analysis"]["bindings"]["items"][0]["target_kind"] = []
    assert insight_no_duplicate_grain([first, second])["status"] == "unknown"


def test_proved_conflict_with_unverified_pair_cannot_be_waived(tmp_path: Path) -> None:
    from vqs import gate
    from vqs.pipeline import run_check
    from vqs.repair.decisions import waived_checks
    from vqs.repair.synthesize import synthesize_plan

    pair = [_grain("P1", "a", "columnChart", [SALES], [REGION]),
            _grain("P2", "b", "columnChart", [SALES], [REGION]),
            _grain("P2", "c", "columnChart", [SALES], [REGION])]
    pair[2]["analysis"]["presentation"] = {"state": "unsupported", "mode": None}
    facts = {"rules": {"insight.no_cross_page_duplicate_grain": {
        "comparison_contract": CONTRACT, "visuals": pair}}}
    findings = run_check(facts, tmp_path, run_id="mixed")['findings']
    decisions = synthesize_plan(findings, facts, source_sha256="a" * 64)["decisions"]
    assert {d["status"] for d in decisions} == {"needs_owner_decision", "unsupported"}
    subjects = [d["subject"] for d in decisions if d["status"] == "needs_owner_decision"]
    assert waived_checks(findings, facts, subjects) == []
    items = gate._items(findings, facts)
    unsupported = [item for item in items if item["status"] == "blocked"]
    assert unsupported
    comparison = gate.compare({"items": items}, None,
                              waived=[item["subject"] for item in items])
    assert all(item in comparison["new"] for item in unsupported)


def test_unverified_only_pairs_do_not_offer_accept_option(tmp_path: Path) -> None:
    from vqs.pipeline import run_check
    from vqs.repair.synthesize import synthesize_plan

    first = _grain("P", "a", "card", [SALES], [])
    second = _grain("P", "b", "card", [SALES], [])
    second["analysis"]["presentation"] = {"state": "unsupported", "mode": None}
    facts = {"rules": {"insight.no_duplicate_grain": {
        "comparison_contract": CONTRACT, "visuals": [first, second]}}}
    findings = run_check(facts, tmp_path, run_id="unknown-only")["findings"]
    decisions = synthesize_plan(findings, facts)["decisions"]
    assert len(decisions) == 1
    assert decisions[0]["status"] == "unsupported"
    assert "options" not in decisions[0]
