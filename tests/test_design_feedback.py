"""The compact brief ranks actual defects and describes a useful next action."""
from __future__ import annotations

import json

from tests.test_wp66_agent_workflow import _report
from vqs import design


def test_rank_prefers_larger_measured_defect_before_lexical_id():
    def finding(key, gap):
        return {"finding_key": key, "severity": "review", "category": "outer_layout",
                "subtype": "tight_visual_gutter", "measured_discrepancy": {
                    "gap_px": gap, "min_gutter_px": 12}}
    minor = finding("a",10)
    major = finding("z",1)
    assert sorted([minor,major],key=design._rank)==[major,minor]


def test_action_contains_measured_gap_not_only_advice():
    f = {"subtype":"tight_visual_gutter", "remediation_hint":"Increase the gutter.",
         "measured_discrepancy":{"gap_px":2.5,"min_gutter_px":12}}
    action=design._action(f)
    assert "2.5 px" in action
    assert "12 px" in action
    assert "Increase the gutter" in action


def test_story_action_includes_precise_safe_pair_and_refuses_paths():
    f = {"recommendation":"Check the repeated insight.",
         "locations":["P1/chart1","P2/chart2","/private/path"]}
    text=design._story_action(f)
    assert "P1: chart1" in text and "P2: chart2" in text
    assert "/private" not in text


def test_proposal_next_step_does_not_ask_for_candidate_render_before_edit(tmp_path):
    report=_report(tmp_path,delta=6)
    result=design.run_design(report,tmp_path/"private",propose=True)
    assert result["outcome"]=="proposed"
    assert "materialize an isolated candidate" in result["next"]
    assert len(design._bytes(result))+1<=design.BUDGET


def test_invalid_geometry_never_returns_clean_noop(tmp_path):
    report=_report(tmp_path,delta=0)
    path=report/"definition/pages/P1/visuals/a/visual.json"
    doc=json.loads(path.read_text(encoding="utf-8-sig"))
    doc["position"]["width"]=0
    path.write_text(json.dumps(doc),encoding="utf-8")
    result=design.run_design(report,tmp_path/"private",propose=True)
    assert result["verdict"]=="blocked"
    assert result["outcome"]!="no_spacing_edit_needed"


def test_compact_feedback_deduplicates_premium_adds_file_and_ranks_story():
    evidence = {
        "visual_qa": {
            "source_sha256": "a" * 64,
            "spacing_audit": {"source_sha256": "a" * 64, "status": "fail", "finding_count": 1, "pages": []},
            "spacing_repair_plan": {
                "plan": {"operations": []},
                "held": [],
                "verification": {
                    "before_layout_finding_count": 1,
                    "after_layout_finding_count": 1,
                    "affected_pages": [],
                },
            },
            "unified_findings": {
                "findings": [
                    {
                        "finding_key": "k1",
                        "page_id": "Executive_overview",
                        "visual_id": "vis1",
                        "category": "source_fidelity",
                        "subtype": "title_format_unit_mismatch",
                        "severity": "fail",
                        "evidence_basis": "source_policy_violation",
                    }
                ]
            },
            "coverage": {"mandatory_missing": []},
        },
        "story_triage": {
            "status": "diagnosed",
            "review_verdict": "fail",
            "findings": [
                {"check": "insight.no_duplicate_grain", "status": "blocked", "decision_count": 0,
                 "recommendation": "Needs evidence.", "locations": []},
                {"check": "insight.no_cross_page_duplicate_grain", "status": "fail", "decision_count": 1,
                 "recommendation": "Check repeated chart.", "locations": ["P1/v1"]},
            ],
            "summary": {"unresolved_decisions": 1},
        },
        "premium": {
            "findings": [{}, {}, {}],
            "top_three": [
                {"rule": "color.category_series_collision", "page_id": "P1", "visual_id": "v1",
                 "importance": "high", "recommendation": "Fix collision."},
                {"rule": "color.category_series_collision", "page_id": "P1", "visual_id": "v1",
                 "importance": "high", "recommendation": "Fix collision."},
                {"rule": "color.palette_series_collision", "page_id": "P2", "visual_id": "v2",
                 "importance": "high", "recommendation": "Fix palette."},
            ],
        },
        "spacing_repair": {"status": "held"},
    }
    brief = design.compact_feedback(evidence, "b" * 64)
    assert brief["quality"]["top"][0]["file"] == "definition/pages/Executive_overview/visuals/vis1/visual.json"
    assert brief["story"]["top"][0]["check"] == "insight.no_cross_page_duplicate_grain"
    assert len(brief["story"]["premium_top"]) == 2
    assert [p["rule"] for p in brief["story"]["premium_top"]] == [
        "color.category_series_collision", "color.palette_series_collision"
    ]
    assert brief["story"]["premium_top"][0]["visual"] == "v1"
