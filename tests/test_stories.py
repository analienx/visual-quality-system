"""Configured questions and oracles: same scope or no pass, ambiguous ones clarified."""
from vqs.stories.oracles import ambiguity_check, oracle_matches


def test_oracle_requires_identical_scope() -> None:
    assert oracle_matches("a", "a")["verdict"] == "pass"
    assert oracle_matches("a", "b")["verdict"] == "fail"
    assert oracle_matches("", "a")["verdict"] == "blocked"


def test_ambiguous_questions_need_clarification() -> None:
    assert ambiguity_check("Revenue trend?", ["Revenue"])["verdict"] == "answerable"
    assert ambiguity_check("Why did it happen?", ["Revenue"])["verdict"] == "needs_clarification"
    assert ambiguity_check("Revenue vs target?", ["Revenue"])["verdict"] == "needs_clarification"
    assert ambiguity_check("Revenue vs Q1 target?", ["Revenue"], ["Q1 target"])["verdict"] == "answerable"
    assert ambiguity_check("", ["Revenue"])["verdict"] == "blocked"
