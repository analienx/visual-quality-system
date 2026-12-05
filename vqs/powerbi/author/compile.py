"""Microsoft-metadata-bound cosmetic repair gate, BEFORE candidate creation.

The existing VQS typed recipe binder remains authoritative for selectors,
PBIR paths and old literals. Official Microsoft catalog/property information
provides *additional* capability evidence; it never invents PBIR operations.
Only a deliberately narrow set of provable literal types is authorized.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from ...repair.execute import RepairError, tree_digest
from ...repair.recipes import (
    FORMAT_OPS,
    LEAF_OPS,
    PADDING_NATIVE_TYPES,
    RecipeError,
    bind_operation,
    padding_literal,
)
from ...visual.composition import _default_literal_slot, _title_typography
from . import metadata

CONTRACT = "vqs.metadata-repair-gate/1"
DECIMAL = re.compile(r"(0|[1-9][0-9]{0,14})\Z")
# PBIR QueryLiteralExpression.Value canonical boolean literals ("true" / "false").
BOOL_LITERALS = frozenset({"true", "false"})
# PBIR double literal for a text size, e.g. "12D" or "10.5D" (1-999 pt).
SIZE_LITERAL = re.compile(r"[1-9][0-9]{0,2}(\.[0-9]{1,2})?D\Z")
# Microsoft catalog types observed for size terminals (CLI 0.5.0). Both
# "formatting" and "numeric" are accepted for either property: the
# observed type varies by visual, so pinning one per property would
# refuse genuine catalog answers.
SIZE_TYPES = {"fontSize": frozenset({"formatting", "numeric"}),
              "textSize": frozenset({"formatting", "numeric"})}
SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,119}\Z")
# PBIR formatting layers the typed VQS binder addresses (`bind_leaf`,
# `validate_format_path`) and the measurer emits (`vco.` cohorts are
# visualContainerObjects). The gate must admit the same layers, or an
# owner-answered container-title size is refused here as an unknown path
# shape rather than judged on Microsoft's own capability evidence — and
# because a refusal rejects the whole plan, that discarded every other
# answered edit in the run.
FORMAT_LAYERS = frozenset({"objects", "visualContainerObjects"})


def _refusal(reason: str, index: int | None = None) -> dict[str, Any]:
    return {"contract": CONTRACT, "status": "blocked",
            "reason": reason, "operation_index": index,
            "mutates_report": False}


def _evaluate_operation(
    index: int,
    op: Any,
    root: Path,
    lookup: Any,
) -> tuple[dict[str, Any] | None, str | None]:
    """Evaluate a single plan operation; returns (record, None) or (None, reason)."""
    if not isinstance(op, dict):
        return None, "operation not an object"
    kind = op.get("type")
    if kind not in LEAF_OPS | FORMAT_OPS:
        return {
            "index": index,
            "status": "not_applicable",
            "reason": "non-formatting operation governed by typed VQS gate",
        }, None
    selector = op.get("selector")
    if not isinstance(selector, dict):
        return None, "source selector missing"
    page, visual = selector.get("page"), selector.get("visual")
    if (not isinstance(page, str) or not SEGMENT.fullmatch(page)
            or not isinstance(visual, str) or not SEGMENT.fullmatch(visual)):
        return None, "source page/visual selector unsafe"
    rel = f"definition/pages/{page}/visuals/{visual}/visual.json"
    try:
        source_bytes = (root / rel).read_bytes()
        source_doc = json.loads(source_bytes.decode("utf-8-sig"))
        if not isinstance(source_doc, dict):
            raise TypeError("visual source is not a JSON object")
        if source_doc.get("name") != visual:
            raise ValueError("visual ID disagrees with selected path")
        bound = bind_operation(op, source_doc)
        visual_info = source_doc.get("visual")
        if not isinstance(visual_info, dict):
            raise TypeError("selected source is not a PBIR visual")
        visual_type = visual_info.get("visualType")
        if not isinstance(visual_type, str):
            raise TypeError("selected source lacks visualType")
        path = op.get("path")
        if not isinstance(path, list) or "properties" not in path:
            raise ValueError("formatting property path not proven")
        anchor = path.index("properties")
        if (len(path) < 4 or path[0] != "visual"
                or path[1] not in FORMAT_LAYERS
                or path[2] is None or not isinstance(path[2], str)
                or anchor not in (4, 5) or anchor + 1 >= len(path)):
            raise ValueError("formatting object path outside metadata pilot")
        object_name, property_name = path[2], path[anchor + 1]
        if not isinstance(property_name, str):
            raise TypeError("formatting property name invalid")
    except (OSError, ValueError, KeyError, IndexError, RecipeError,
            UnicodeError, TypeError) as exc:
        return None, f"source/recipe binding rejected: {exc}"
    try:
        catalog = lookup("catalog.describe", visual_type)
        if (not isinstance(catalog, dict)
                or catalog.get("status") != "pass"
                or not isinstance(catalog.get("data"), dict)
                or catalog["data"].get("deprecated") is not False
                or not isinstance(catalog.get("sha256"), str)
                or len(catalog["sha256"]) != 64):
            return None, "visual catalog unknown or deprecated"
        prop = lookup("formatting.describe_property", visual_type,
                      object_name, property_name)
        if (not isinstance(prop, dict)
                or prop.get("status") != "pass"
                or not isinstance(prop.get("data"), dict)
                or not isinstance(prop["data"].get("property"), dict)
                or not isinstance(prop["data"]["property"].get("type"), str)
                or not isinstance(prop.get("sha256"), str)
                or len(prop["sha256"]) != 64):
            return None, "property unsupported in Microsoft capability catalog"
        field_type = prop["data"]["property"]["type"]
    except Exception as exc:  # noqa: BLE001 - untrusted metadata port
        return None, f"Microsoft metadata lookup crashed: {type(exc).__name__}"
    # PBIR QueryLiteralExpression.Value is a string even for integer/bool.
    # The recipe binder separately verifies canonical decimal 0-15 for
    # precision terminals; only explicitly attested encodings are admitted.
    new_value = bound.get("new")
    if kind == "format.unset_override":
        new_value = bound.get("old")
    elif kind == "format.declare_explicit":
        new_value = bound.get("effective")
    precision = (
        field_type == "integer"
        and property_name in {"labelPrecision", "precision"}
        and isinstance(new_value, str)
        and DECIMAL.fullmatch(new_value) is not None
        and int(new_value) <= 15
    )
    size = (
        kind in FORMAT_OPS
        and field_type in SIZE_TYPES.get(property_name, frozenset())
        and isinstance(new_value, str)
        and SIZE_LITERAL.fullmatch(new_value) is not None
    )
    bool_prop = (
        field_type == "bool"
        and isinstance(new_value, str)
        and new_value in BOOL_LITERALS
        and isinstance(bound.get("old"), str)
        and bound.get("old") in BOOL_LITERALS
    )
    padding = (
        kind == "container.padding.set" and object_name == "padding"
        and prop["data"].get("_source") == "visualContainerObjects"
        and field_type == "numeric"
        and padding_literal(bound.get("old")) is not None
        and padding_literal(new_value) is not None
    )
    # The leaf recipe already checks the exact old scalar and 6D..96D
    # replacement. Admit only the native default container-title path,
    # never an arbitrary typography property or selector-based declaration.
    title_size = False
    if (kind == "typography.size"
            and path == ["visual", "visualContainerObjects", "title", 0, "properties",
                         "fontSize", "expr", "Literal", "Value"]
            and visual_type.casefold() in PADDING_NATIVE_TYPES
            and prop["data"].get("_source") == "visualContainerObjects"
            and field_type in SIZE_TYPES["fontSize"]):
        vco = visual_info.get("visualContainerObjects")
        old = bound.get("old")
        title_size = (_default_literal_slot(vco, "title", "fontSize") is not None
                      and _title_typography(vco)[0] is True
                      and isinstance(old, str) and re.fullmatch(r"[1-9][0-9]?D", old) is not None
                      and 6 <= int(old[:-1]) <= 96 and op.get("old") == old
                      and isinstance(new_value, str) and re.fullmatch(r"[1-9][0-9]?D", new_value) is not None
                      and 6 <= int(new_value[:-1]) <= 96)
    supported = precision or size or bool_prop or padding or title_size
    if not supported:
        return None, f"Microsoft {field_type!r} property encoding not proven"
    return {
        "index": index, "status": "supported", "type": kind,
        "page": page, "visual": visual, "visual_type": visual_type,
        "property": f"{object_name}.{property_name}",
        "source_visual_sha256": hashlib.sha256(source_bytes).hexdigest(),
        "catalog_sha256": catalog["sha256"],
        "property_sha256": prop["sha256"],
        "old": bound.get("old"), "new": new_value,
    }, None


def _op_conflict_key(op: Any) -> tuple[str, str, tuple[Any, ...]] | None:
    """Identity key for operations touching the same visual property path."""
    if not isinstance(op, dict):
        return None
    sel = op.get("selector")
    path = op.get("path")
    if (not isinstance(sel, dict)
            or not isinstance(sel.get("page"), str)
            or not isinstance(sel.get("visual"), str)
            or not isinstance(path, list)):
        return None
    return (sel["page"], sel["visual"], tuple(path))


def partition_plan(
    plan: dict[str, Any], original: str, attestation: dict[str, Any],
) -> dict[str, Any]:
    """Partition a VQS-proposed plan into executable ops and held decisions.

    Independent verified operations (e.g. geometry/spacing or supported
    formatting ops) remain executable when another operation in the same
    proposed plan is blocked at the Microsoft metadata gate. Held
    operations are returned explicitly with their exact refusal reason
    (never silently dropped). Does not mutate the report.
    """
    if attestation.get("validation_provider") != "microsoft":
        return {
            "contract": CONTRACT,
            "status": "not_applicable",
            "executable_plan": plan,
            "held_operations": [],
            "mutates_report": False,
        }
    try:
        source_sha = tree_digest(original)
    except (RepairError, OSError) as exc:
        return {
            "contract": CONTRACT,
            "status": "blocked",
            "reason": f"source report is not safely readable: {exc}",
            "executable_plan": None,
            "held_operations": [],
            "mutates_report": False,
        }
    operations = plan.get("operations", [])
    if not isinstance(operations, list):
        return {
            "contract": CONTRACT,
            "status": "blocked",
            "reason": "plan operations unavailable",
            "executable_plan": None,
            "held_operations": [],
            "mutates_report": False,
        }
    root = Path(original)
    cache: dict[tuple[str, ...], dict[str, Any]] = {}

    def lookup(capability: str, *names: str) -> dict[str, Any]:
        key = (capability, *names)
        if key not in cache:
            cache[key] = metadata.query(attestation, capability, *names)
        return cache[key]

    kept_pairs: list[tuple[int, dict[str, Any]]] = []
    held: list[dict[str, Any]] = []
    held_keys: set[tuple[str, str, tuple[Any, ...]]] = set()

    for index, op in enumerate(operations):
        rec, err = _evaluate_operation(index, op, root, lookup)
        if err is not None:
            key = _op_conflict_key(op)
            if key is not None:
                held_keys.add(key)
            held.append({
                "index": index,
                "type": op.get("type") if isinstance(op, dict) else None,
                "selector": op.get("selector") if isinstance(op, dict) else None,
                "path": op.get("path") if isinstance(op, dict) else None,
                "reason": err,
                "decision": "held_unsupported_operation",
            })
        else:
            assert rec is not None and isinstance(op, dict)
            kept_pairs.append((index, op))

    # Also hold any kept operation targeting the exact same (page, visual, path)
    # as a blocked operation so one property is never partially mutated.
    final_ops: list[dict[str, Any]] = []
    for index, op in kept_pairs:
        key = _op_conflict_key(op)
        if key is not None and key in held_keys:
            held.append({
                "index": index,
                "type": op.get("type"),
                "selector": op.get("selector"),
                "path": op.get("path"),
                "reason": "co-dependent with a held operation on the same property path",
                "decision": "held_unsupported_operation",
            })
            continue
        final_ops.append(op)

    if not held:
        return {
            "contract": CONTRACT,
            "status": "pass",
            "source_tree_sha256": source_sha,
            "executable_plan": plan,
            "held_operations": [],
            "mutates_report": False,
        }
    if not final_ops:
        return {
            "contract": CONTRACT,
            "status": "blocked",
            "reason": held[0]["reason"],
            "source_tree_sha256": source_sha,
            "executable_plan": None,
            "held_operations": held,
            "mutates_report": False,
        }

    write_targets = sorted({
        target
        for op in final_ops
        for target in (op.get("writes") or [])
        if isinstance(target, str) and target
    })
    affected_pages = sorted({
        str(op["selector"]["page"])
        for op in final_ops
        if isinstance(op.get("selector"), dict)
        and isinstance(op["selector"].get("page"), str)
    })
    exec_plan = {
        **plan,
        "operations": final_ops,
        "write_targets": write_targets,
        "affected_pages": affected_pages,
    }
    return {
        "contract": CONTRACT,
        "status": "partial",
        "source_tree_sha256": source_sha,
        "executable_plan": exec_plan,
        "held_operations": held,
        "mutates_report": False,
    }


def evaluate(
    plan: dict[str, Any], original: str, attestation: dict[str, Any],
) -> dict[str, Any]:
    """Fail closed for Microsoft-selected formatting edits; no filesystem writes.

    Source tree identity is bound to each receipt and handed to the executor,
    which must pin the same bytes again before creating candidate artifacts.
    Only explicitly attested PBIR literal encodings (precision integer, size,
    and canonical bool) are authorized.
    """
    if attestation.get("validation_provider") != "microsoft":
        return {"contract": CONTRACT, "status": "not_applicable",
                "reason": "native-only validation; no Microsoft capability proof",
                "mutates_report": False}
    try:
        source_sha = tree_digest(original)
    except (RepairError, OSError) as exc:
        return _refusal(f"source report is not safely readable: {exc}")
    root = Path(original)
    records: list[dict[str, Any]] = []
    cache: dict[tuple[str, ...], dict[str, Any]] = {}
    operations = plan.get("operations", [])
    if not isinstance(operations, list):
        return _refusal("plan operations unavailable")

    def lookup(capability: str, *names: str) -> dict[str, Any]:
        key = (capability, *names)
        if key not in cache:
            cache[key] = metadata.query(attestation, capability, *names)
        return cache[key]

    for index, op in enumerate(operations):
        rec, err = _evaluate_operation(index, op, root, lookup)
        if err is not None:
            return _refusal(err, index)
        assert rec is not None
        records.append(rec)
    receipt = {"contract": CONTRACT, "status": "pass",
               "source_tree_sha256": source_sha,
               "skill_sha256": attestation.get("skill", {}).get("snapshot", {}).get("sha256"),
               "cli_version": attestation.get("cli", {}).get("version"),
               "operations": records, "mutates_report": False}
    receipt["sha256"] = hashlib.sha256(
        json.dumps(receipt, sort_keys=True, ensure_ascii=False,
                   allow_nan=False).encode("utf-8")).hexdigest()
    return receipt
