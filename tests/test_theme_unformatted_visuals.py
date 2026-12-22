"""Theming a visual that has no formatting yet must not look like a selector change."""
import json

from vqs.theme import _invariant_snapshot


def _report(root, visual):
    folder = root / "definition" / "pages" / "p" / "visuals" / "v"
    folder.mkdir(parents=True)
    (folder / "visual.json").write_text(json.dumps({"name": "v", "visual": visual}), encoding="utf-8")
    return root


def test_first_color_is_not_a_selector_change_but_a_new_selector_is(tmp_path):
    color = {"labels": [{"properties": {"color": "#112233"}}]}
    scoped = {"labels": [{"properties": {"color": "#112233"}, "selector": {"metadata": "Sales"}}]}
    plain = _invariant_snapshot(_report(tmp_path / "a", {"visualType": "card"}))
    colored = _invariant_snapshot(_report(tmp_path / "b", {"visualType": "card", "objects": color}))
    selected = _invariant_snapshot(_report(tmp_path / "c", {"visualType": "card", "objects": scoped}))
    assert plain == colored
    assert plain != selected  # negative control: an added selector still blocks
    assert selected != colored  # and so does a removed one
