"""Read-only PBIR source inventory and identity. No Desktop, query, or image needed.

:func:`read_report_files` is the single unified reader for report folders:
every other emitter consumes it instead of walking PBIR itself. It returns
parsed documents plus explicit per-file issues (unreadable JSON, malformed
shape, missing required metadata) and a full file inventory with digests —
including files VQS cannot parse, whose bytes repair rules must preserve.

:func:`source_inventory` resolves the report's own definition.pbir dataset
reference to exactly one sibling model: unrelated sibling models never
affect identity. Registered static resources (themes, images) are
rendering-affecting source and are hashed; user-local ``.pbi`` settings
and runtime caches are excluded. Field scope follows the reference
validator: queryState, sortDefinition, filterConfig, objects.*, selector
metadata. Bookmark snapshots (name, targets, active section, filter
entities, groups) and per-page visual interactions are exposed as
static facts for repair invariants; dynamic interaction *effects*
still need a live host.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path, PureWindowsPath
from typing import Any

SOURCE_EXTENSIONS = frozenset({".json", ".tmdl", ".pbism", ".pbir"})
IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".svg", ".bmp",
                              ".webp"})
KNOWN_SCHEMA_MAJORS = {"page": 2, "visualcontainer": 2,
                       "pagesmetadata": 1}
_FABRIC_ITEM = ("https://developer.microsoft.com/json-schemas/fabric/item/")
PINNED_REPORT_SCHEMA = (_FABRIC_ITEM +
                        "report/definition/report/3.3.0/schema.json")
VERSION_METADATA_SCHEMA = (_FABRIC_ITEM +
                           "report/definition/versionMetadata/1.0.0/schema.json")
# T01/T02: metadata contract identity and report content format are
# separate axes. Only these exact canonical $schema URLs are claimed
# supported (host + document path + full patch); anything else —
# foreign hosts, wrong paths, malformed segments, unlisted patches —
# blocks. Never fetch caller-supplied schema URLs during review.
SUPPORTED_REPORT_SCHEMAS = frozenset({
    _FABRIC_ITEM + "report/definition/report/2.0.0/schema.json",
    _FABRIC_ITEM + "report/definition/report/2.1.0/schema.json",
    _FABRIC_ITEM + "report/definition/report/3.0.0/schema.json",
    _FABRIC_ITEM + "report/definition/report/3.1.0/schema.json",
    _FABRIC_ITEM + "report/definition/report/3.2.0/schema.json",
    PINNED_REPORT_SCHEMA,
    # Empirically observed written by Power BI Desktop 2.160.1151.0 (26.11)
    # on native Save (hosted probe run 47938550030, artifact 16114155595).
    _FABRIC_ITEM + "report/definition/report/3.4.0/schema.json",
})
SUPPORTED_VERSION_METADATA_SCHEMAS = frozenset({VERSION_METADATA_SCHEMA})
# Supported report content formats, as padded (major, minor, patch).
# Real exports carry content 2.0.0 under versionMetadata schema 1.0.0;
# "1.0" was never a valid content version and is rejected.
SUPPORTED_CONTENT_VERSIONS = frozenset({(2, 0, 0)})
VALID_VISUAL_GROUP_MODES = frozenset({"ScaleMode", "ScrollMode"})
_VERSION_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")


def _schema_major(schema: object) -> tuple[str, int | None]:
    """Parse a Fabric $schema URL into (entity, major version)."""
    if not isinstance(schema, str):
        return "", None
    marker = "/definition/"
    if marker not in schema:
        return "", None
    entity = schema.split(marker, 1)[1].split("/", 1)[0].casefold()
    version = schema.rsplit("/", 2)[-2] if schema.count("/") >= 2 else ""
    major, _, _ = version.partition(".")
    return entity, int(major) if major.isdigit() else None


def _read_json_file(
    path: Path, *, _record_bytes: Callable[[bytes], None] | None = None,
) -> tuple[dict | None, str | None]:
    try:
        raw = path.read_bytes()
        if _record_bytes is not None:
            _record_bytes(raw)
        # Match Path.read_text's historical UTF-8 BOM and universal-newline
        # semantics, but parse the very bytes recorded in the inventory.
        data = json.loads(raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n"))
    except OSError as exc:
        return None, f"unreadable: {exc}"
    except ValueError as exc:
        return None, f"invalid JSON: {exc}"
    if not isinstance(data, dict):
        return None, "expected a JSON object"
    return data, None


def is_visual_group(visual: dict) -> bool:
    """True when a PBIR visualContainer declares a valid visualGroup."""
    if not isinstance(visual, dict) or "visual" in visual:
        return False
    group = visual.get("visualGroup")
    if not isinstance(group, dict):
        return False
    if group.get("groupMode") not in VALID_VISUAL_GROUP_MODES:
        return False
    return not ("displayName" in group and not isinstance(group["displayName"], str))


def _exact_coord(value: Any) -> int | float:
    """Convert a Fraction back to exact int when integral, else float."""
    if value.denominator == 1:
        return int(value.numerator)
    return float(value)


def resolve_visual_canvas_geometry(
    page_visuals: dict[str, dict[str, Any]], visual_id: str,
) -> dict[str, Any]:
    """Authoritative canvas-space geometry resolver across PBIR visualGroup ancestry.

    Preserves ``local_position`` verbatim for source edits while computing
    canvas-space ``canvas_position`` by accumulating ``parentGroupName`` offsets
    with exact rational arithmetic. Tracks ``effective_hidden`` (including hidden
    ancestor groups) and fails closed on dangling parents, non-group parents,
    cycles, missing coordinates, or non-zero rotation ``angle`` transforms.
    """
    import math
    from fractions import Fraction

    def _finite_frac(value: Any) -> Fraction | None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if not math.isfinite(value):
            return None
        return Fraction(str(value))

    def _has_rotation(pos_obj: dict[str, Any]) -> bool:
        angle = pos_obj.get("angle")
        if angle is None:
            return False
        ang = _finite_frac(angle)
        return ang is None or ang != 0

    item = page_visuals.get(visual_id)
    if not isinstance(item, dict):
        return {
            "local_position": None, "canvas_position": None,
            "group_chain": [], "effective_hidden": False,
            "error": "visual_missing",
        }
    pos = item.get("position")
    if not isinstance(pos, dict):
        return {
            "local_position": None, "canvas_position": None,
            "group_chain": [], "effective_hidden": item.get("isHidden") is True,
            "error": "position_missing",
        }
    local_pos = dict(pos)
    x = _finite_frac(pos.get("x"))
    y = _finite_frac(pos.get("y"))
    w = _finite_frac(pos.get("width"))
    h = _finite_frac(pos.get("height"))
    if x is None or y is None or w is None or h is None or w < 0 or h < 0:
        return {
            "local_position": local_pos, "canvas_position": None,
            "group_chain": [], "effective_hidden": item.get("isHidden") is True,
            "error": "position_invalid",
        }
    z_frac = _finite_frac(pos.get("z"))
    z = _exact_coord(z_frac) if z_frac is not None else 0
    effective_hidden = item.get("isHidden") is True
    group_chain: list[str] = []
    seen: set[str] = {visual_id}
    parent_name = item.get("parentGroupName")
    if parent_name is not None and _has_rotation(pos):
        return {
            "local_position": local_pos, "canvas_position": None,
            "group_chain": [], "effective_hidden": effective_hidden,
            "error": "unsupported_group_rotation",
        }
    while parent_name is not None:
        if not isinstance(parent_name, str) or not parent_name:
            return {
                "local_position": local_pos, "canvas_position": None,
                "group_chain": group_chain, "effective_hidden": effective_hidden,
                "error": "parent_group_invalid",
            }
        if parent_name in seen:
            return {
                "local_position": local_pos, "canvas_position": None,
                "group_chain": group_chain, "effective_hidden": effective_hidden,
                "error": "parent_group_cycle",
            }
        seen.add(parent_name)
        parent = page_visuals.get(parent_name)
        if not isinstance(parent, dict):
            return {
                "local_position": local_pos, "canvas_position": None,
                "group_chain": group_chain, "effective_hidden": effective_hidden,
                "error": "parent_group_missing",
            }
        if not is_visual_group(parent):
            return {
                "local_position": local_pos, "canvas_position": None,
                "group_chain": group_chain, "effective_hidden": effective_hidden,
                "error": "parent_group_not_a_group",
            }
        group_chain.append(parent_name)
        if parent.get("isHidden") is True:
            effective_hidden = True
        ppos = parent.get("position")
        if not isinstance(ppos, dict):
            return {
                "local_position": local_pos, "canvas_position": None,
                "group_chain": group_chain, "effective_hidden": effective_hidden,
                "error": "parent_group_position_missing",
            }
        if _has_rotation(ppos):
            return {
                "local_position": local_pos, "canvas_position": None,
                "group_chain": group_chain, "effective_hidden": effective_hidden,
                "error": "unsupported_group_rotation",
            }
        px = _finite_frac(ppos.get("x"))
        py = _finite_frac(ppos.get("y"))
        if px is None or py is None:
            return {
                "local_position": local_pos, "canvas_position": None,
                "group_chain": group_chain, "effective_hidden": effective_hidden,
                "error": "parent_group_position_invalid",
            }
        x += px
        y += py
        parent_name = parent.get("parentGroupName")
    canvas_pos: dict[str, Any] = {
        "x": _exact_coord(x),
        "y": _exact_coord(y),
        "width": _exact_coord(w),
        "height": _exact_coord(h),
        "z": z,
    }
    if "tabOrder" in pos:
        canvas_pos["tabOrder"] = pos["tabOrder"]
    return {
        "local_position": local_pos,
        "canvas_position": canvas_pos,
        "group_chain": group_chain,
        "effective_hidden": effective_hidden,
        "error": None,
    }


def resolve_visual_position(
    page_visuals: dict[str, dict[str, Any]], visual_id: str,
) -> tuple[dict[str, float] | None, str | None]:
    """Resolve a visual's canvas-space position across PBIR visualGroup parents."""
    geom = resolve_visual_canvas_geometry(page_visuals, visual_id)
    if geom["error"] is not None or geom["canvas_position"] is None:
        return None, geom["error"] or "position_invalid"
    cp = geom["canvas_position"]
    return {
        "x": float(cp["x"]), "y": float(cp["y"]),
        "width": float(cp["width"]), "height": float(cp["height"]),
        "z": float(cp["z"]),
    }, None


def _visual_shape_problems(visual: dict) -> tuple[str | None, list[str]]:
    """Structural PBIR visual problems: (fatal detail, incomplete fields).

    Valid JSON with a wrong-typed core container (``visual.query`` = 7,
    ``visualType`` = []) is as unusable as invalid JSON: consumers would
    crash on it, so the first element marks the visual unreadable.
    Microsoft PBIR visualContainer schemas allow either ``visual`` or
    ``visualGroup`` (never both); malformed ``visualGroup`` or
    ``parentGroupName`` fields fail closed.
    Role-level problems (non-object role content, non-array or non-object
    projections) keep the visual, because measure/insights record scoped
    diagnostics for them, but are reported as incomplete metadata.
    """
    if "parentGroupName" in visual and (
            not isinstance(visual["parentGroupName"], str)
            or not visual["parentGroupName"]):
        return "parentGroupName must be a non-empty string", []
    has_visual = "visual" in visual
    has_group = "visualGroup" in visual
    if has_visual and has_group:
        return "visual container cannot declare both visual and visualGroup", []
    if has_group:
        group = visual.get("visualGroup")
        if not isinstance(group, dict):
            return "visualGroup must be a JSON object", []
        if group.get("groupMode") not in VALID_VISUAL_GROUP_MODES:
            return "visualGroup.groupMode must be ScaleMode or ScrollMode", []
        if "displayName" in group and not isinstance(group["displayName"], str):
            return "visualGroup.displayName must be a string", []
        return None, []
    node = visual.get("visual")
    if not isinstance(node, dict):
        return None, []  # reported separately as missing "visual"
    if "visualType" in node and not isinstance(node["visualType"], str):
        return "visual.visualType must be a string", []
    # Present-but-null counts too: consumers read these with
    # ``.get(key, {})``, which returns the stored None.
    for key in ("query", "objects", "visualContainerObjects"):
        if key in node and not isinstance(node[key], dict):
            return f"visual.{key} must be a JSON object", []
    query = node.get("query")
    if not isinstance(query, dict) or "queryState" not in query:
        return None, []
    state = query["queryState"]
    if not isinstance(state, dict):
        return "visual.query.queryState must be a JSON object", []
    incomplete: list[str] = []
    for role, content in state.items():
        if content is None:
            continue
        if not isinstance(content, dict):
            incomplete.append(f"visual.query.queryState.{role}")
            continue
        projections = content.get("projections")
        if projections is None:
            continue
        if (not isinstance(projections, list)
                or any(not isinstance(item, dict) for item in projections)):
            incomplete.append(f"visual.query.queryState.{role}.projections")
    return None, incomplete


def _read_index_file(
    path: Path, *,
    read_document: Callable[[Path], tuple[dict | None, str | None]] = _read_json_file,
) -> tuple[list[str] | None, list[dict[str, Any]]]:
    """Read one page-order index file; (ids, issues), ids None when absent.

    A present file must be a JSON object whose ``pageOrder`` is a list
    of strings; anything else is ``pages_index_invalid`` (blocking).
    """
    rel = path.as_posix()
    if not path.is_file():
        return None, []
    data, error = read_document(path)
    if error is not None:
        return None, [{"rule": "pages_index_invalid", "path": rel,
                       "detail": error}]
    order = data.get("pageOrder")
    if order is None and "pageOrder" not in data:
        # S02: a present index without pageOrder is valid; no order
        # is declared and physical pages fall back to display names.
        return [], []
    if not isinstance(order, list) or not all(isinstance(p, str) for p in order):
        return None, [{"rule": "pages_index_invalid", "path": rel,
                       "detail": "pageOrder must be a list of strings"}]
    entity, major = _schema_major(data.get("$schema"))
    if entity and entity in KNOWN_SCHEMA_MAJORS and major != KNOWN_SCHEMA_MAJORS[entity]:
        return None, [{"rule": "unsupported_schema", "path": rel,
                       "schema": data.get("$schema")}]
    return list(order), []


def _pad3(parts: tuple[int, ...]) -> tuple[int, int, int]:
    """Compare version prefixes on equal footing (1.0 == 1.0.0)."""
    full = tuple(parts[:3]) + (0, 0, 0)
    return (full[0], full[1], full[2])


def _version_contract_problem(data: dict) -> str | None:
    """S03: versionMetadata needs an exact supported $schema plus content 2.0.0.

    T01: the $schema names the metadata contract (exactly versionMetadata
    1.0.0); ``version`` names the report content format (exactly 2.0.0,
    spelled "2.0" or "2.0.0"). The two are never equated.
    """
    schema = data.get("$schema")
    if (not isinstance(schema, str)
            or schema.strip() not in SUPPORTED_VERSION_METADATA_SCHEMAS):
        return f"unsupported versionMetadata $schema {schema!r}"
    version = data.get("version")
    if not isinstance(version, str):
        return "version must be a string"
    match = _VERSION_RE.fullmatch(version.strip())
    if match is None:
        return "version must look like 2.0 or 2.0.0"
    claimed = tuple(int(group) for group in match.groups()
                    if group is not None)
    if _pad3(claimed) not in SUPPORTED_CONTENT_VERSIONS:
        return f"unsupported report content version {version!r}"
    return None


def _display_name(pages: dict[str, dict[str, Any]], page_id: str) -> str:
    name = pages.get(page_id, {}).get("displayName")
    return name if isinstance(name, str) else page_id


def _select_page_index(
    root: Path, *,
    read_document: Callable[[Path], tuple[dict | None, str | None]] = _read_json_file,
) -> tuple[list[str], str, list[dict[str, Any]]]:
    """Listed ids from the winning index file (dangling included).

    Shared by the resolvable-order loader and the raw declared-order
    reader so identity comparison sees exactly what the index
    declares, including entries with no directory behind them.
    """
    canonical, issues = _read_index_file(
        root / "definition" / "pages" / "pages.json", read_document=read_document)
    if canonical is not None or issues:
        return list(canonical or []), "canonical", issues
    legacy, legacy_issues = _read_index_file(
        root / "definition" / "pages.json", read_document=read_document)
    issues = list(legacy_issues)
    if legacy is not None or legacy_issues:
        issues.append({"rule": "legacy_pages_index",
                       "path": "definition/pages.json"})
        return list(legacy or []), "legacy", issues
    return [], "unindexed", []


def listed_page_order(report_dir: str | Path) -> list[str]:
    """Raw declared page ids from the winning index (dangling included)."""
    listed, _origin, _issues = _select_page_index(Path(report_dir))
    return listed


def load_page_index(report_dir: str | Path, pages: dict[str, dict[str, Any]]
                    ) -> tuple[list[str], str, list[dict[str, Any]]]:
    """Order page ids from the canonical index, legacy index, or names.

    Returns ``(order, origin, issues)`` with origin one of
    ``canonical``/``legacy``/``unindexed``. The canonical
    ``definition/pages/pages.json`` wins when present; the legacy
    ``definition/pages.json`` is honored with a non-blocking
    ``legacy_pages_index`` notice; with neither, physical pages order
    by display name (no issue: the index is optional per the PBIR
    spec). Unlisted physical pages append in display-name order, so a
    defective unlisted page can never be silently omitted (R02);
    listed-but-missing names are ignored per Microsoft (S02), so the
    inventory vouches only for physical pages; unlisted physical
    pages still append and are never omitted;
    duplicated order ids are ``page_order_duplicate`` (blocking);
    listed ids that cannot become evidence filenames are
    ``page_order_unsafe`` (blocking, same predicate as
    capture._safe_page_id).
    """
    listed, origin, issues = _select_page_index(Path(report_dir))
    return _order_pages(pages, listed, origin, issues)


def _order_pages(
    pages: dict[str, dict[str, Any]], listed: list[str], origin: str,
    issues: list[dict[str, Any]],
) -> tuple[list[str], str, list[dict[str, Any]]]:
    seen: set[str] = set()
    for page_id in listed:
        if page_id in seen:
            issues.append({"rule": "page_order_duplicate", "page": page_id})
        seen.add(page_id)
        if (not isinstance(page_id, str) or not page_id
                or page_id != page_id.strip() or page_id.startswith(".")
                or "/" in page_id or "\\" in page_id or ":" in page_id):
            issues.append({"rule": "page_order_unsafe", "page": page_id})
    order = [page_id for page_id in listed if page_id in pages]
    # S02: index names with no page are ignored per Microsoft; only
    # physical pages form the inventory (unlisted append below).
    unlisted = sorted((page_id for page_id in pages if page_id not in seen),
                      key=lambda page_id: _display_name(pages, page_id))
    return order + unlisted, origin, issues


def read_report_files(report_dir: str | Path) -> dict[str, Any]:
    """Parse a report folder once; malformed files become issues, never raise.

    Returns ``report``/``pages``/``visuals`` documents keyed by id,
    ``bookmarks`` (bookmark docs keyed by file id) and ``bookmark_groups``
    (raw group entries), ``files`` (every file with its digest or null
    when unreadable), and ``issues`` (unreadable JSON, wrong shapes,
    missing required metadata, unsupported schema majors). Page order
    follows the canonical ``definition/pages/pages.json`` index when
    present, else the legacy ``definition/pages.json`` index (flagged),
    else display-name order; see :func:`load_page_index`.
    """
    root = Path(report_dir)
    files: dict[str, str | None] = {}
    issues: list[dict[str, Any]] = []
    pages: dict[str, dict[str, Any]] = {}
    visuals: dict[tuple[str, str], dict[str, Any]] = {}
    report_doc: dict[str, Any] | None = None
    order: list[str] = []
    bookmarks: dict[str, dict[str, Any]] = {}
    bookmark_groups: list[dict[str, Any]] = []
    try:
        paths = sorted(p for p in root.rglob("*") if p.is_file() and not p.is_symlink())
    except OSError as exc:
        return {"report": None, "pages": {}, "visuals": {}, "order": [],
                "bookmarks": {}, "bookmark_groups": [],
                "files": {}, "issues": [{"rule": "report_unreadable",
                                         "detail": str(exc)}]}
    files = {path.relative_to(root).as_posix(): None for path in paths}
    parsed_paths: set[str] = set()

    def read_document(path: Path) -> tuple[dict | None, str | None]:
        rel = path.relative_to(root).as_posix()
        if rel not in files:
            return _read_json_file(path)
        # Record the same physical read even for invalid JSON. A failed
        # read stays unknown, not a second potentially different snapshot.
        parsed_paths.add(rel)

        def record(raw: bytes) -> None:
            files[rel] = hashlib.sha256(raw).hexdigest()

        return _read_json_file(path, _record_bytes=record)

    version_path = root / "definition" / "version.json"
    version_doc: dict[str, Any] | None = None
    if version_path.is_file():
        data, error = read_document(version_path)
        if error is not None:
            issues.append({"rule": "version_unreadable",
                           "path": "definition/version.json", "detail": error})
        else:
            problem = _version_contract_problem(data)
            if problem is not None:
                issues.append({"rule": "version_invalid",
                               "path": "definition/version.json",
                               "detail": problem})
            else:
                version_doc = data
    else:
        issues.append({"rule": "version_missing",
                       "path": "definition/version.json"})
    report_path = root / "definition" / "report.json"
    if report_path.is_file():
        data, error = read_document(report_path)
        if error is not None:
            issues.append({"rule": "report_doc_unreadable", "detail": error})
        else:
            missing = [key for key in ("$schema", "themeCollection")
                       if key not in data]
            mistyped = [key for key, kind in
                        (("$schema", str), ("layoutOptimization", str),
                         ("themeCollection", dict))
                        if key in data and not isinstance(data[key], kind)]
            if missing or mistyped:
                issues.append({"rule": "report_doc_invalid",
                               "path": "definition/report.json",
                               "missing": missing, "mistyped": mistyped})
            if isinstance(data, dict):
                # Flagged but still readable: validation issues must
                # never silently drop report content (filters, config).
                report_doc = data
            if not missing and not mistyped:
                # S01/T02: exact supported-identity contract; only the
                # allowlisted canonical report $schema URLs (exact host,
                # path, and patch) are claimed supported.
                schema = data.get("$schema")
                if (not isinstance(schema, str)
                        or schema.strip() not in SUPPORTED_REPORT_SCHEMAS):
                    issues.append({"rule": "unsupported_report_version",
                                   "path": "definition/report.json",
                                   "schema": data.get("$schema")})
    else:
        issues.append({"rule": "report_doc_missing",
                       "path": "definition/report.json"})
    bookmarks_root = root / "definition" / "bookmarks"
    if bookmarks_root.is_dir():
        index_path = bookmarks_root / "bookmarks.json"
        if index_path.is_file():
            data, error = read_document(index_path)
            if error is not None:
                issues.append({"rule": "bookmark_index_unreadable",
                               "path": "definition/bookmarks/bookmarks.json",
                               "detail": error})
            elif not isinstance(data.get("groups"), list):
                issues.append({"rule": "bookmark_index_invalid",
                               "path": "definition/bookmarks/bookmarks.json"})
            else:
                bookmark_groups = [entry for entry in data["groups"]
                                   if isinstance(entry, dict)]
        for bookmark_path in sorted(bookmarks_root.glob("*.bookmark.json")):
            rel = bookmark_path.relative_to(root).as_posix()
            key = bookmark_path.name.removesuffix(".bookmark.json")
            data, error = read_document(bookmark_path)
            if error is not None:
                issues.append({"rule": "bookmark_doc_unreadable", "path": rel,
                               "detail": error})
                continue
            if not isinstance(data.get("name"), str):
                issues.append({"rule": "bookmark_metadata_incomplete",
                               "path": rel, "missing": "name"})
            if not isinstance(data.get("displayName"), str):
                issues.append({"rule": "bookmark_metadata_incomplete",
                               "path": rel, "missing": "displayName"})
            bookmarks[key] = data
    pages_root = root / "definition" / "pages"
    page_dirs = sorted(p.name for p in pages_root.iterdir()
                       if p.is_dir() and not p.is_symlink()) if pages_root.is_dir() else []
    for page_id in page_dirs:
        page_path = pages_root / page_id / "page.json"
        if not page_path.is_file():
            issues.append({"rule": "page_doc_missing", "page": page_id})
            continue
        page, error = read_document(page_path)
        if error is not None:
            issues.append({"rule": "page_doc_unreadable", "page": page_id, "detail": error})
            continue
        if not isinstance(page.get("displayName"), str):
            issues.append({"rule": "page_metadata_incomplete", "page": page_id,
                           "missing": "displayName"})
        if (not isinstance(page.get("width"), (int, float))
                or not isinstance(page.get("height"), (int, float))):
            issues.append({"rule": "page_metadata_incomplete", "page": page_id,
                           "missing": "width/height"})
        entity, major = _schema_major(page.get("$schema"))
        if entity and entity in KNOWN_SCHEMA_MAJORS and major != KNOWN_SCHEMA_MAJORS[entity]:
            issues.append({"rule": "unsupported_schema", "page": page_id,
                           "schema": page.get("$schema")})
        pages[page_id] = page
        visuals_root = pages_root / page_id / "visuals"
        if not visuals_root.is_dir():
            continue
        for visual_dir in sorted(p for p in visuals_root.iterdir()
                                 if p.is_dir() and not p.is_symlink()):
            visual_path = visual_dir / "visual.json"
            key = (page_id, visual_dir.name)
            if not visual_path.is_file():
                issues.append({"rule": "visual_doc_missing", "page": page_id,
                               "visual": visual_dir.name})
                continue
            visual, error = read_document(visual_path)
            if error is not None:
                issues.append({"rule": "visual_doc_unreadable", "page": page_id,
                               "visual": visual_dir.name, "detail": error})
                continue
            shape_error, incomplete = _visual_shape_problems(visual)
            if shape_error is not None:
                issues.append({"rule": "visual_doc_unreadable", "page": page_id,
                               "visual": visual_dir.name, "detail": shape_error})
                continue
            for field in incomplete:
                issues.append({"rule": "visual_metadata_incomplete", "page": page_id,
                               "visual": visual_dir.name, "missing": field})
            if not isinstance(visual.get("name"), str):
                issues.append({"rule": "visual_metadata_incomplete", "page": page_id,
                               "visual": visual_dir.name, "missing": "name"})
            if not isinstance(visual.get("position"), dict):
                issues.append({"rule": "visual_metadata_incomplete", "page": page_id,
                               "visual": visual_dir.name, "missing": "position"})
            if not isinstance(visual.get("visual"), dict) and not is_visual_group(visual):
                issues.append({"rule": "visual_metadata_incomplete", "page": page_id,
                               "visual": visual_dir.name, "missing": "visual"})
            entity, major = _schema_major(visual.get("$schema"))
            if entity and entity in KNOWN_SCHEMA_MAJORS and major != KNOWN_SCHEMA_MAJORS[entity]:
                issues.append({"rule": "unsupported_schema", "page": page_id,
                               "visual": visual_dir.name, "schema": visual.get("$schema")})
            visuals[key] = visual
        page_visuals = {
            vid: visuals[(pid, vid)]
            for (pid, vid) in sorted(visuals)
            if pid == page_id
        }
        for vid, vdoc in page_visuals.items():
            if vdoc.get("parentGroupName") is not None:
                geom = resolve_visual_canvas_geometry(page_visuals, vid)
                if geom["error"] is not None:
                    issues.append({
                        "rule": "visual_group_invalid",
                        "page": page_id,
                        "visual": vid,
                        "detail": geom["error"],
                    })
    listed, origin, index_issues = _select_page_index(root, read_document=read_document)
    order, _origin, index_issues = _order_pages(pages, listed, origin, index_issues)
    issues.extend(index_issues)
    # Preserve the full sorted inventory, including opaque resources, ignored
    # indexes, and files whose format the parser does not understand.
    for path in paths:
        rel = path.relative_to(root).as_posix()
        if rel not in parsed_paths:
            try:
                files[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                files[rel] = None
    return {"report": report_doc, "version": version_doc, "pages": pages,
            "visuals": visuals, "order": order, "bookmarks": bookmarks,
            "bookmark_groups": bookmark_groups, "files": files,
            "issues": issues}


def resolve_model_dir(report: str | Path) -> str | None:
    """Model dir named by the report dataset reference, else None.

    F09/D1: the report source is the single authority for its model.
    """
    model_dir, _rule, _detail = _resolve_model_dir(Path(report))
    return str(model_dir) if model_dir is not None else None


def _hash_model_dir(model_dir: Path) -> str | None:
    """Hash sorted TMDL bytes under a model dir; None when absent/empty.

    Same walk as :func:`vqs.pipeline._model_digest` (kept separate to
    avoid a pipeline import cycle); the two must agree byte for byte.
    """
    try:
        files = sorted(p for p in model_dir.rglob("*.tmdl") if p.is_file()
                       and not p.is_symlink())
    except OSError:
        return None
    if not files:
        return None
    digest = hashlib.sha256()
    for path in files:
        try:
            content = path.read_bytes()
        except OSError:
            return None
        digest.update(path.relative_to(model_dir).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(content)
        digest.update(b"\0")
    return digest.hexdigest()


def resolved_model_digest(report: str | Path) -> tuple[str | None, str | None, str | None]:
    """Resolve the report model and digest it; (digest, rule, detail).

    Returns the model TMDL digest, or (None, rule, detail) with the
    :func:`_resolve_model_dir` miss rule (absent/unresolved/remote).
    Relocation guards compare this digest across original and
    candidate instead of trusting directory names.
    """
    model_dir, rule, detail = _resolve_model_dir(Path(report))
    if model_dir is None:
        return None, rule, detail
    digest = _hash_model_dir(model_dir)
    if digest is None:
        return None, "model_reference_unresolved", (
            f"referenced model has no readable TMDL: {model_dir}")
    return digest, None, None


def model_definition_source_dir(model: Path) -> Path | None:
    """Find the canonical TMDL source root for an already resolved model."""
    definition = model / "definition"
    root = definition if definition.is_dir() else model
    return root if root.is_dir() and any(root.rglob("*.tmdl")) else None


def _resolve_model_dir(report: Path) -> tuple[Path | None, str | None, str | None]:
    """Resolve definition.pbir byPath; (dir, rule, detail) with a null dir on miss.

    A missing PBIR is absence of a claim (model_reference_absent);
    an unreadable or dangling reference is unresolved (blocking).
    """
    pbir_path = report / "definition.pbir"
    if not pbir_path.is_file():
        return (None, "model_reference_absent",
                "definition.pbir missing: model source excluded from identity")
    try:
        data = json.loads(pbir_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return None, "model_reference_unresolved", f"definition.pbir unreadable: {exc}"
    # Valid JSON with the wrong shape (array, string, nested non-objects)
    # is an unresolved reference, never an AttributeError crash.
    if not isinstance(data, dict):
        return (None, "model_reference_unresolved",
                "definition.pbir is not a JSON object")
    dataset_ref = data.get("datasetReference", {}) or {}
    if not isinstance(dataset_ref, dict):
        dataset_ref = {}
    ref = dataset_ref.get("byPath", {}) or {}
    target = ref.get("path", "") if isinstance(ref, dict) else ""
    if not isinstance(target, str) or not target or "\x00" in target:
        if isinstance(dataset_ref.get("byConnection"), dict):
            return (None, "model_reference_remote",
                    ("definition.pbir uses datasetReference.byConnection: "
                     "remote models stay outside static identity"))
        return (None, "model_reference_unresolved",
                "definition.pbir has no datasetReference.byPath")
    candidate = (report / target).resolve()
    model_root = model_definition_source_dir(candidate)
    if model_root is None:
        return (None, "model_reference_unresolved",
                f"referenced model has no TMDL: {target}")
    return model_root, None, None


def source_inventory(report: str | Path) -> dict[str, Any]:
    """Fingerprint report + referenced-model source; unrelated siblings excluded.

    Returns ``digest`` (report JSON/PBIR, registered images, referenced-model
    TMDL/JSON), ``model_dir`` (resolved path or null), ``report_files`` and
    ``model_files`` (relative paths hashed), and ``issues`` (unresolved
    model reference, unreadable files). ``.pbi`` user settings never count.
    """
    report_path = Path(report).resolve()
    model_dir, model_rule, model_detail = _resolve_model_dir(report_path)
    issues: list[dict[str, Any]] = []
    if model_rule is not None:
        issues.append({"rule": model_rule, "detail": model_detail})
    digest = hashlib.sha256()
    report_files: list[str] = []
    # Match the established Windows PBIR digest on every platform. Path
    # ordering otherwise differs on Linux (case-sensitive component sort),
    # even though the source file bytes are identical.
    for path in sorted(report_path.rglob("*"),
                       key=lambda p: (PureWindowsPath(p.relative_to(report_path).as_posix()),
                                      p.relative_to(report_path).as_posix())):
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(report_path)
        if ".pbi" in rel.parts:
            continue
        suffix = path.suffix.lower()
        in_resources = "StaticResources" in rel.parts
        if suffix in SOURCE_EXTENSIONS or (in_resources and suffix in IMAGE_EXTENSIONS):
            report_files.append(rel.as_posix())
            try:
                content = path.read_bytes()
            except OSError as exc:
                issues.append({"rule": "source_file_unreadable",
                               "path": rel.as_posix(), "detail": str(exc)})
                continue
            digest.update(rel.as_posix().encode("utf-8"))
            digest.update(b"\0")
            digest.update(content)
            digest.update(b"\0")
    model_files: list[str] = []
    if model_dir is not None:
        for path in sorted(model_dir.rglob("*"),
                           key=lambda p: (PureWindowsPath(p.relative_to(model_dir).as_posix()),
                                          p.relative_to(model_dir).as_posix())):
            if not path.is_file() or path.is_symlink():
                continue
            rel = path.relative_to(model_dir)
            if ".pbi" in rel.parts or path.suffix.lower() not in SOURCE_EXTENSIONS:
                continue
            model_files.append(rel.as_posix())
            try:
                content = path.read_bytes()
            except OSError as exc:
                issues.append({"rule": "source_file_unreadable",
                               "path": rel.as_posix(), "detail": str(exc)})
                continue
            digest.update(b"model\0")
            digest.update(rel.as_posix().encode("utf-8"))
            digest.update(b"\0")
            digest.update(content)
            digest.update(b"\0")
    return {"digest": digest.hexdigest(),
            "model_dir": str(model_dir) if model_dir else None,
            "report_files": report_files, "model_files": model_files,
            "issues": issues}


def source_digest(report: Path) -> str:
    """Fingerprint report plus referenced-model source (see source_inventory)."""
    return str(source_inventory(report)["digest"])


def _literals(node: object, prefix: str = "", limit: int = 50) -> list[dict]:
    result: list[dict] = []
    def walk(value: object, key: str, depth: int) -> None:
        if len(result) >= limit or depth > 16:
            return
        if isinstance(value, dict):
            literal = value.get("Literal")
            if isinstance(literal, dict) and "Value" in literal:
                text = str(literal["Value"])
                if len(text) <= 180:
                    result.append({"path": key + ".Literal.Value", "value": text})
                return
            for name, child in value.items():
                walk(child, f"{key}.{name}" if key else name, depth + 1)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, f"{key}[{index}]", depth + 1)
    walk(node, prefix, 0)
    return result


def visual_context(
    item: dict,
    *,
    page_visuals: dict[str, dict[str, Any]] | None = None,
) -> dict:
    geom: dict[str, Any] | None = None
    if page_visuals is not None and isinstance(item.get("name"), str):
        geom = resolve_visual_canvas_geometry(page_visuals, item["name"])
    is_grouped = isinstance(item.get("parentGroupName"), str)
    effective_hidden = (
        bool(geom["effective_hidden"])
        if geom is not None
        else item.get("isHidden") is True
    )
    resolved_pos = (
        geom["canvas_position"]
        if (geom is not None and is_grouped and geom["canvas_position"] is not None)
        else item["position"]
    )
    if is_visual_group(item):
        group = item["visualGroup"]
        out: dict[str, Any] = {
            "visual_id": item["name"],
            "visual_type": "visualGroup",
            "container_kind": "visualGroup",
            "group_mode": group["groupMode"],
            "display_name": group.get("displayName", ""),
            "position": resolved_pos,
            "field_bindings": {},
            "sort_definition": None,
            "configured_visual_properties": [],
            "configured_container_properties": [],
            "evidence_limits": {"pixel_readability": "requires a fresh rendered image",
                                "data_values": "requires an authorized semantic-model query",
                                "missing_property": "may be inherited from theme or Desktop defaults"},
        }
        if is_grouped:
            out["parent_group"] = item["parentGroupName"]
            out["local_position"] = dict(item["position"])
            if geom is not None and geom["canvas_position"] is not None:
                out["canvas_position"] = dict(geom["canvas_position"])
                out["group_chain"] = list(geom["group_chain"])
        if item.get("isHidden") is True:
            out["is_hidden"] = True
        if effective_hidden:
            out["effective_hidden"] = True
        return out
    visual = item.get("visual", {})
    roles = visual.get("query", {}).get("queryState", {})
    # Malformed roles/projections are already fatal visual_metadata_incomplete
    # issues for report_context; never crash on them here.
    bindings = {
        name: [{"query_ref": projection.get("queryRef", ""), "field": projection.get("field", {}),
                "active": projection.get("active", True)}
               for projection in (spec.get("projections") or [])
               if isinstance(projection, dict)]
        for name, spec in roles.items() if isinstance(spec, dict)
    }
    out = {"visual_id": item["name"], "visual_type": visual.get("visualType", ""),
           "position": resolved_pos, "field_bindings": bindings,
           "sort_definition": visual.get("query", {}).get("sortDefinition"),
           "configured_visual_properties": _literals(visual.get("objects", {}), "visual.objects"),
           "configured_container_properties": _literals(
               visual.get("visualContainerObjects", {}), "visual.visualContainerObjects"),
           "evidence_limits": {"pixel_readability": "requires a fresh rendered image",
                               "data_values": "requires an authorized semantic-model query",
                               "missing_property": "may be inherited from theme or Desktop defaults"}}
    if is_grouped:
        out["parent_group"] = item["parentGroupName"]
        out["local_position"] = dict(item["position"])
        if geom is not None and geom["canvas_position"] is not None:
            out["canvas_position"] = dict(geom["canvas_position"])
            out["group_chain"] = list(geom["group_chain"])
    if item.get("isHidden") is True:
        out["is_hidden"] = True
    if effective_hidden:
        out["effective_hidden"] = True
    return out


def report_context(report: Path, *,
                   allow_unresolved_model: bool = False) -> dict:
    """Read native PBIR page/visual inventory without asserting design approval.

    Raises ValueError listing every metadata problem instead of KeyError on
    the first missing field; callers map it to blocked, never to approval.

    ``allow_unresolved_model`` is only for relocated repair
    candidates whose byPath model stays pinned at the original
    location (the sealed repair records the original model digest
    and sealed verify re-checks it): the candidate copy cannot
    resolve a model that was never relocated with it, and that
    must not block a visual-only repair whose identity basis is
    the pin rather than candidate-side resolution.
    """
    model_rules = ("model_reference_remote", "model_reference_unresolved")
    found = read_report_files(report)
    _model_dir, model_rule, model_detail = _resolve_model_dir(Path(report))
    if model_rule in model_rules:
        found["issues"].append({"rule": model_rule, "detail": model_detail})
    fatal = [issue for issue in found["issues"]
             if issue["rule"] in ("report_unreadable", "report_doc_unreadable",
                                  "report_doc_missing", "report_doc_invalid",
                                  "pages_index_invalid", "page_order_duplicate",
                                  "page_order_unsafe",
                                  "page_doc_unreadable",
                                  "page_metadata_incomplete",
                                  "visual_doc_unreadable",
                                  "visual_metadata_incomplete",
                                  "visual_group_invalid",
                                  "page_doc_missing",
                                  "visual_doc_missing", "unsupported_schema",
                                  "unsupported_report_version",
                                  "version_missing", "version_unreadable",
                                  "version_invalid",
                                  "model_reference_remote",
                                  "model_reference_unresolved")
             and not (allow_unresolved_model
                      and issue["rule"] in model_rules)]
    if fatal:
        def _fatal_tag(issue: dict[str, Any]) -> str:
            rule = issue["rule"]
            if "page" in issue or "visual" in issue:
                return f'{rule}:{issue.get("page", "?")}/{issue.get("visual", "")}'
            loc = issue.get("path") or "?"
            extra = issue.get("schema") if "schema" in issue else issue.get("detail")
            return f"{rule}:{loc} ({extra!r})" if extra is not None else f"{rule}:{loc}"

        detail = "; ".join(sorted({_fatal_tag(i) for i in fatal}))
        order = ", ".join(found["order"])
        raise ValueError(
            f"Report metadata invalid: {detail} "
            f"(declared page order: {order})")
    pages = []
    for page_id in found["order"]:
        page = found["pages"].get(page_id)
        if page is None:
            continue
        items = [(vid, found["visuals"][(page_id, vid)])
                 for (pid, vid) in sorted(found["visuals"]) if pid == page_id]
        page_visuals = dict(items)
        pages.append({"id": page_id, "display_name": page["displayName"],
                      "canvas": [page["width"], page["height"]],
                      "visuals": [visual_context(item, page_visuals=page_visuals)
                                  for _, item in items]})
    return {"schema": 1, "kind": "PBIR source metadata, not visual or data approval",
            "source_sha256": source_digest(Path(report)), "pages": pages}
