"""T03 + v0.4.1 P2-1: nested let expressions resolve exact lexical scopes.

Routes: m_edges/within_let_cycles/check_model plus the installed
`vqs cycles` entry point. Well-formed nested lets (including bindings
around nested lets, sibling lets, and deep nesting) resolve cycles and
shadowing accurately; truncated, unbalanced, or excessively deep lets
still block with exit 2 (never a wrong graph).
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from vqs.powerbi.cycles import (
    ModelingError,
    check_model,
    find_cycles,
    m_edges,
    within_let_cycles,
)

VQS_BIN = shutil.which("vqs")
needs_vqs = pytest.mark.skipif(VQS_BIN is None,
                               reason="installed vqs entry point not on PATH")


def _model(root: Path, expressions: str) -> Path:
    model = root / "M.Model"
    (model / "tables").mkdir(parents=True, exist_ok=True)
    (model / "expressions.tmdl").write_text(expressions, encoding="utf-8")
    (model / "tables" / "T.tmdl").write_text("table T\n", encoding="utf-8")
    return model


def test_hidden_local_loop_detected() -> None:
    """Nested let inside bindings must never hide root a<->b cycles."""
    code = "let a = b, x = (let c = 1 in c), b = a in a"
    cycles = within_let_cycles(code)
    assert {frozenset(c) for c in cycles} == {frozenset({"a", "b"})}


def test_hidden_local_loop_model_detected(tmp_path: Path) -> None:
    """check_model detects local a<->b loop across an intervening nested let."""
    model = _model(tmp_path,
                   "expression Q = let a = b, x = (let c = 1 in c), "
                   "b = a in a\n")
    report = check_model(str(model))
    assert report["acyclic"] is False
    assert report["let_cycles"] != []


@needs_vqs
def test_installed_cycles_hidden_loop_exit_1(tmp_path: Path) -> None:
    """Installed CLI reports the real local cycle with exit 1."""
    model = _model(tmp_path,
                   "expression Q = let a = b, x = (let c = 1 in c), "
                   "b = a in a\n")
    completed = subprocess.run([VQS_BIN, "cycles", str(model)],
                               capture_output=True, text=True, timeout=120,
                               check=False)
    assert completed.returncode == 1, completed.stderr
    assert json.loads(completed.stdout)["acyclic"] is False


def test_false_global_loop_passes() -> None:
    """Root binding B after a nested let shadows global B -> no invented cycle."""
    queries = {"A": "let x = (let y = 1 in y), B = 1 in B", "B": "A"}
    assert m_edges(queries) == {"A": set(), "B": {"A"}}
    assert find_cycles(m_edges(queries)) == []


def test_false_global_loop_model_acyclic(tmp_path: Path) -> None:
    """check_model proves nested-let shadowing acyclic instead of false cycle."""
    model = _model(tmp_path,
                   "expression A = let x = (let y = 1 in y), B = 1 in B\n"
                   "expression B = A\n")
    report = check_model(str(model))
    assert report["acyclic"] is True
    assert report["m_cycles"] == []
    assert report["let_cycles"] == []


@needs_vqs
def test_installed_cycles_nested_shadow_exit_0(tmp_path: Path) -> None:
    """Installed CLI exits 0 on valid acyclic nested-let shadowing."""
    model = _model(tmp_path,
                   "expression A = let x = (let y = 1 in y), B = 1 in B\n"
                   "expression B = A\n")
    completed = subprocess.run([VQS_BIN, "cycles", str(model)],
                               capture_output=True, text=True, timeout=120,
                               check=False)
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["acyclic"] is True


def test_nonleading_nested_bindings_no_false_edge() -> None:
    """Nested scope split across fragment+rest still masks B."""
    queries = {"Q": "f(let x = (let y = 1 in y), B = 1 in B)",
               "B": "1"}
    assert m_edges(queries) == {"Q": set(), "B": set()}


def test_root_cycle_without_nesting_detected(tmp_path: Path) -> None:
    """Control: plain root a<->b loop still detected (exit 1)."""
    assert within_let_cycles("let a = b, b = a in a") == [["a", "b", "a"]]
    model = _model(tmp_path, "expression Q = let a = b, b = a in a\n")
    report = check_model(str(model))
    assert report["acyclic"] is False
    assert report["let_cycles"] != []


def test_local_global_same_name_cycle_detected(tmp_path: Path) -> None:
    """Control: outer B stays global, so A<->B is a real cycle."""
    queries = {"A": "B + (let B = 1 in B)", "B": "A"}
    assert find_cycles(m_edges(queries)) == [["A", "B", "A"]]
    model = _model(tmp_path,
                   "expression A = B + (let B = 1 in B)\n"
                   "expression B = A\n")
    assert check_model(str(model))["acyclic"] is False


def test_genuine_acyclic_nesting_passes(tmp_path: Path) -> None:
    """Control: sequential nesting with no loop stays acyclic."""
    assert m_edges({"Q": "(let b = 2 in b) + 1"}) == {"Q": set()}
    assert within_let_cycles("(let b = 2 in b) + 1") == []
    model = _model(tmp_path, "expression Q = (let b = 2 in b) + 1\n")
    assert check_model(str(model))["acyclic"] is True


def test_deep_nesting_resolves_and_excessive_depth_blocks() -> None:
    """Three-level nesting resolves cleanly; excessive depth (>64) fails closed."""
    code = "let a = (let b = (let c = 1 in c) in b) in a"
    assert m_edges({"Q": code}) == {"Q": set()}
    assert within_let_cycles(code) == []
    deep = "1"
    for idx in range(70):
        deep = f"(let v{idx} = {deep} in v{idx})"
    with pytest.raises(ModelingError, match="beyond supported depth"):
        m_edges({"Q": deep})
    with pytest.raises(ModelingError, match="beyond supported depth"):
        within_let_cycles(deep)


def test_trailing_outer_ref_after_nested_let_detected() -> None:
    """Trailing global B past the nested scope end stays an edge."""
    queries = {"A": "(let B = (let C = 1 in C) in B) + B", "B": "A"}
    assert find_cycles(m_edges(queries)) == [["A", "B", "A"]]


def test_trailing_outer_ref_model_detects_cycle(tmp_path: Path) -> None:
    """check_model detects real cross-query cycle past nested let."""
    model = _model(tmp_path,
                   "expression A = (let B = (let C = 1 in C) in B) + B\n"
                   "expression B = A\n")
    report = check_model(str(model))
    assert report["acyclic"] is False
    assert report["m_cycles"] == [["A", "B", "A"]]


@needs_vqs
def test_installed_cycles_trailing_outer_exit_1(tmp_path: Path) -> None:
    """Installed CLI reports trailing-outer cross-query cycle with exit 1."""
    model = _model(tmp_path,
                   "expression A = (let B = (let C = 1 in C) in B) + B\n"
                   "expression B = A\n")
    completed = subprocess.run([VQS_BIN, "cycles", str(model)],
                               capture_output=True, text=True, timeout=120,
                               check=False)
    assert completed.returncode == 1, completed.stderr
    assert json.loads(completed.stdout)["m_cycles"] == [["A", "B", "A"]]


def test_fragment_outer_ref_detected() -> None:
    """A global ref inside a nested binding resolves outward, not masked."""
    queries = {"A": "(let C = B + (let D = 1 in D) in C)", "B": "A"}
    assert find_cycles(m_edges(queries)) == [["A", "B", "A"]]


def test_middle_closed_later_segment_outer_ref_detected() -> None:
    """Past a delimited scope end, later refs are outer edges."""
    queries = {"A": "(let B = (let C = 1 in C) in B) + "
                    "(let D = B in D)",
               "B": "A"}
    assert find_cycles(m_edges(queries)) == [["A", "B", "A"]]


def test_let_in_body_inherits_enclosing_binding() -> None:
    """A nested let inside an enclosing `in` body sees enclosing B as local."""
    code = ("X + (let B = (let C = 1 in C) in B + "
            "let D = B in D)")
    assert m_edges({"A": code, "X": "1", "B": "1"}) == {
        "A": {"X"}, "X": set(), "B": set()}


def test_sibling_deeper_lets_trailing_outer_detected() -> None:
    """Sibling nested lets preserve trailing outer reference B."""
    queries = {"A": "(let x = (let y = 1 in y) + (let z = 1 in z), "
                    "B = 1 in B) + B",
               "B": "A"}
    assert find_cycles(m_edges(queries)) == [["A", "B", "A"]]


def test_sibling_deeper_lets_model_detects_cycle(tmp_path: Path) -> None:
    """check_model detects real A<->B cycle after sibling nested lets."""
    model = _model(tmp_path,
                   "expression A = (let x = (let y = 1 in y) + "
                   "(let z = 1 in z), B = 1 in B) + B\n"
                   "expression B = A\n")
    report = check_model(str(model))
    assert report["acyclic"] is False
    assert report["m_cycles"] == [["A", "B", "A"]]


def test_enclosing_binding_in_deeper_scope_masked() -> None:
    """Enclosing binding B referenced inside deeper let stays local."""
    queries = {"A": "(let B = 1, x = (let D = B in D) in x)", "B": "A"}
    assert m_edges(queries) == {"A": set(), "B": {"A"}}
    assert find_cycles(m_edges(queries)) == []


def test_enclosing_binding_model_acyclic(tmp_path: Path) -> None:
    """check_model proves enclosing binding inside deeper let acyclic."""
    model = _model(tmp_path,
                   "expression A = (let B = 1, x = (let D = B in D) "
                   "in x)\n"
                   "expression B = A\n")
    report = check_model(str(model))
    assert report["acyclic"] is True


def test_same_scope_sibling_in_fragment_masked() -> None:
    """Later same-scope sibling B referenced before nested let stays local."""
    queries = {"A": "(let x = B + (let y = 1 in y), B = 1 in B)",
               "B": "A"}
    assert m_edges(queries) == {"A": set(), "B": {"A"}}
    assert find_cycles(m_edges(queries)) == []


def test_same_scope_sibling_model_acyclic(tmp_path: Path) -> None:
    """check_model proves order-independent same-scope sibling ref acyclic."""
    model = _model(tmp_path,
                   "expression A = (let x = B + (let y = 1 in y), "
                   "B = 1 in B)\n"
                   "expression B = A\n")
    report = check_model(str(model))
    assert report["acyclic"] is True


def test_swallowed_middle_in_resolves() -> None:
    """Nested `let ... in ...` directly inside an enclosing binding resolves."""
    code = "Q + (let B = let C = 1 in C + 0 in B)"
    assert m_edges({"A": code, "Q": "1"}) == {"A": {"Q"}, "Q": set()}


def test_truncated_middle_scope_blocked() -> None:
    """Truncated scope with no `in` anywhere still blocks fail-closed."""
    code = "X + (let B = (let C = 1 in C) + B)"
    with pytest.raises(ModelingError, match="cannot be delimited"):
        m_edges({"A": code, "X": "1", "B": "1"})


@needs_vqs
def test_installed_cycles_truncated_let_exit_2(tmp_path: Path) -> None:
    """Installed CLI exits 2 (blocked) on truncated nested let missing `in`."""
    model = _model(tmp_path,
                   "expression A = X + (let B = (let C = 1 in C) + B)\n"
                   "expression X = 1\n")
    completed = subprocess.run([VQS_BIN, "cycles", str(model)],
                               capture_output=True, text=True, timeout=120,
                               check=False)
    assert completed.returncode == 2, completed.stderr
    assert json.loads(completed.stdout)["status"] == "blocked"
