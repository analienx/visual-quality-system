"""Tool schemas and strict argument validation for the MCP server."""
from __future__ import annotations

from typing import Any

_STRINGS = {"type": "array", "items": {"type": "string"}}
TOOL_SPECS: tuple[dict[str, Any], ...] = (
    {"name": "vqs_set", "tool": "vqs.set",
     "description": (
         "Edit formatting in report_dir IN PLACE (use a working copy), many edits per call, all-or-nothing, "
         "with proof, Microsoft validation and an undo path in the result. edits: 'VISUAL object.property=value', "
         "e.g. 'p1_kpi1 labels.labelPrecision=1' (PAGE/VISUAL if a name repeats). apply: ['all'] or rule names "
         "from vqs_xray brief. pages: name prefixes for apply. undo: the undo path of an earlier call."),
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["report_dir"],
                     "properties": {"report_dir": {"type": "string"}, "edits": _STRINGS, "apply": _STRINGS,
                                    "pages": _STRINGS, "dry_run": {"type": "boolean"},
                                    "undo": {"type": "string"}}}},
    {"name": "vqs_restyle", "tool": "vqs.restyle",
     "description": (
         "Recolour a whole report in one call: a themed, validated COPY from a palette name (e.g. petrol-gold; a "
         "wrong name lists them all), 1-3 brand colours ('#0B5FFF,#FF7A00') or style = the path of a report whose look to copy "
         "(or a file from `vqs learn`). The original is never changed. "
         "report_dir may be a .pbix: the result is a new .pbix with its data. gallery=true instead writes an HTML sketch of the report's layout in every palette for the person to "
         "choose from. Result: copy, open, coloursLeft, warnings to check in Power BI Desktop."),
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["report_dir"],
                     "properties": {"report_dir": {"type": "string"}, "palette": {"type": "string"},
                                    "brand": {"type": "string"}, "style": {"type": "string"},
                                    "mode": {"type": "string", "enum": ["light", "dark"]},
                                    "out": {"type": "string"}, "gallery": {"type": "boolean"}}}},
    {"name": "vqs_fleet", "tool": "vqs.fleet",
     "description": (
         "vqs_restyle for every report under a folder: checked copies in out, and only the exceptions a person has "
         "to look at in the result. About 4 seconds per report."),
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["folder"],
                     "properties": {"folder": {"type": "string"}, "palette": {"type": "string"},
                                    "brand": {"type": "string"}, "style": {"type": "string"},
                                    "mode": {"type": "string", "enum": ["light", "dark"]},
                                    "out": {"type": "string"}}}},
    {"name": "vqs_look", "tool": "vqs.look",
     "description": (
         "See the report: renders pages in Power BI Desktop, inspects them for Desktop visual errors via Windows UI "
         "Automation (reported in visual_errors), and returns cropped pictures, before and after when baseline is "
         "given (then only pages the change can reach, with the visuals that look different). Windows only, about 12 "
         "seconds per picture. Works on temporary copies. Open the pictures and compare them; VQS reports Desktop "
         "visual errors, changed visuals and emptied charts, not visual design."),
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["report_dir"],
                     "properties": {"report_dir": {"type": "string"}, "baseline": {"type": "string"},
                                    "pages": _STRINGS, "out": {"type": "string"}}}},
    {"name": "vqs_gate", "tool": "vqs.gate",
     "description": (
         "Did a change make the report worse? Read-only comparison of report_dir with the original (baseline). "
         "Fails on what readers would newly misunderstand (such as a chart that repeats one number in every bar), new consistency problems, lost or unreadable red/amber/green signals and colour scales that "
         "contradict the page text; meaning.notes lists changed words, fields, filters, sorting, visuals and model, "
         "meaning.formulas every changed formula with the visuals that show it. "
         "style_only=true fails on those too. style = a report or `vqs learn` file whose colours are allowed."),
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["report_dir", "baseline"],
                     "properties": {"report_dir": {"type": "string"}, "baseline": {"type": "string"},
                                    "style_only": {"type": "boolean"}, "style": {"type": "string"}}}},
    {"name": "vqs_check", "tool": "vqs.check",
     "description": (
         "What would readers of this report misunderstand? Read-only. `findings` are certain rule hits (hidden filters, "
         "titles that name another field, cut bar axes, ...). `judge` is a short sheet of what every page shows, how it is "
         "made and what it hides: answer the question at its top yourself, because rules miss most misunderstandings. "
         "It is a start, not the whole review: also read the formulas, data queries and relationships "
         "(.tmdl) yourself. about=[names of numbers, visuals or "
         "pages] answers instead where a number comes from and how it is calculated: every page, visual, filter and slicer "
         "it depends on, the complete formulas step by step, tables, relationships and security roles."),
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["report_dir"],
                     "properties": {"report_dir": {"type": "string"}, "about": _STRINGS}}},
    {"name": "vqs_xray", "tool": "vqs.xray",
     "description": (
         "Read-only static PBIR whole-report map: page layout overview, cross-page style/gridline "
         "differences, semantic color conflicts and multi-color bar observations, fitToContent table width "
         "observations, spacing audit, and optional baseline changed_pages diff (including referenced model "
         "changes) for targeted Desktop recapture. findings[] gives each issue a stable id and, where "
         "the correct value is certain, an exact JSON-pointer fix to apply to your own working copy; "
         "rerun xray, then gate against the original. Static only: no_static_alerts never implies good design. "
         "Start with brief=true: one short text with every visual, its current formatting and the findings; a large "
         "report gets one line per page, then pages=[name prefixes] shows the visuals of those pages."
     ),
     "inputSchema": {
         "type": "object",
         "properties": {
             "report_dir": {"type": "string"},
             "brief": {"type": "boolean"},
             "pages": {"type": "array", "items": {"type": "string"}},
             "baseline": {"type": ["string", "null"]}},
         "required": ["report_dir"],
         "additionalProperties": False}},
)

OUTPUT_SCHEMA = {"type": "object", "additionalProperties": True,
                 "properties": {
                     "verdict": {"type": "string"},
                     "outcome": {"type": ["string", "null"]},
                     "run_id": {"type": ["string", "null"]},
                     "run_dir": {"type": ["string", "null"]},
                     "candidate": {"type": ["string", "null"]},
                     "next_actions": {"type": "array", "items": {"type": "string"}},
                     "blocked_reasons": {"type": "array", "items": {"type": "string"}}}}





_BY_NAME = {spec["name"]: spec for spec in TOOL_SPECS}


def _matches(value: Any, expected: Any) -> bool:
    if isinstance(expected, list):
        return any(_matches(value, item) for item in expected)
    if expected == "string":
        return isinstance(value, str)
    if expected == "object":
        return isinstance(value, dict)
    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "array":
        return isinstance(value, list)
    return True


def validate_call(name: Any, arguments: Any) -> tuple[dict | None, str | None]:
    """Validate a tools/call; (spec, None) or (None, error message)."""
    if not isinstance(name, str) or name not in _BY_NAME:
        return None, f"unknown tool: {name!r}"
    if not isinstance(arguments, dict):
        return None, "arguments must be an object"
    schema = _BY_NAME[name]["inputSchema"]
    for key in arguments:
        if key not in schema["properties"]:
            return None, f"unknown argument: {key!r}"
    for key in schema.get("required", []):
        if key not in arguments:
            return None, f"missing argument: {key!r}"
    for key, value in arguments.items():
        prop = schema["properties"][key]
        if not _matches(value, prop.get("type", "string")):
            return None, f"argument {key!r} has the wrong type"
        if "enum" in prop and value not in prop["enum"]:
            return None, f"argument {key!r} is not an allowed value"
        items = prop.get("items")
        if (isinstance(value, list) and isinstance(items, dict)
                and any(not _matches(item, items.get("type", "string"))
                        for item in value)):
            return None, f"argument {key!r} has a wrongly typed element"
    return _BY_NAME[name], None
