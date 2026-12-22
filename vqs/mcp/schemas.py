"""Tool schemas and strict argument validation for the MCP server."""
from __future__ import annotations

from typing import Any

# Published only for the compact vqs_run tool on modern MCP protocols.
# Other tools and the legacy full-envelope route keep their own contracts.
_SHA256 = {"type": ["string", "null"], "pattern": "^[0-9a-f]{64}$"}
_OPTION = {"type": "object", "additionalProperties": False,
           "required": ["id", "label", "effect"],
           "properties": {"id": {"type": "string"}, "label": {"type": "string"},
                          "effect": {"type": "string", "enum": ["apply", "defer", "waive"]}}}
_QUESTION = {"type": "object", "additionalProperties": False,
             "required": ["decision_id", "check", "question", "options"],
             "properties": {"decision_id": {"type": "string"}, "check": {"type": "string"},
                            "question": {"type": "string"},
                            "options": {"type": "array", "items": _OPTION}}}
_GROUP = {"type": "object", "additionalProperties": False,
          "required": ["decision_id", "label", "members", "options"],
          "properties": {"decision_id": {"type": "string"}, "label": {"type": "string"},
                         "members": {"type": "array", "items": {"type": "string"}},
                         "options": {"type": "array", "items": _OPTION}}}
_COLLECTION_NAMES = ("needs_review", "decision_groups", "evidence_blockers", "changes")
RUN_SUMMARY_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False,
    "required": ["schema", "tool", "status", "reason_code", "verdict", "outcome",
                 "run_id", "result_ref", "source_sha256", "model_sha256",
                 "decision_source_sha256", "needs_review", "decision_groups",
                 "evidence_blockers", "changes", "counts", "digests", "adopt"],
    "properties": {
        "schema": {"const": "vqs.run-summary/2"},
        "tool": {"const": "vqs.run"},
        "status": {"type": "string", "enum": ["verified", "blocked",
                                              "private_details_required", "compact_overflow"]},
        "reason_code": {"type": ["string", "null"],
                        "enum": [None, "preflight_blocked", "receipt_missing",
                                 "receipt_unverifiable", "unsupported_result_shape",
                                 "unsafe_display_fields", "response_over_budget"]},
        "verdict": {"type": "string", "enum": ["pass", "fail", "blocked"]},
        "outcome": {"type": "string",
                    "enum": ["accepted", "accepted_with_waivers", "proposal_ready",
                             "regressed", "improved_not_accepted", "no_safe_fix",
                             "not_accepted", "failed", "blocked"]},
        "run_id": {"type": ["string", "null"]},
        "result_ref": {"type": ["object", "null"], "additionalProperties": False,
                       "required": ["schema", "run_id", "path", "sha256"],
                       "properties": {"schema": {"const": "vqs.run-result/1"},
                                      "run_id": {"type": "string"},
                                      "path": {"const": "result.json"},
                                      "sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"}}},
        "source_sha256": _SHA256,
        "model_sha256": _SHA256,
        "decision_source_sha256": _SHA256,
        "needs_review": {"type": "array", "items": _QUESTION},
        "decision_groups": {"type": "array", "items": _GROUP},
        "evidence_blockers": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["check", "blocker_id", "classification"],
            "properties": {"check": {"type": "string"},
                           "blocker_id": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                           "classification": {"const": "unsupported"}}}},
        "changes": {"type": "object", "additionalProperties": False,
                    "required": ["verification", "files"],
                    "properties": {
                        "verification": {"type": "string",
                                         "enum": ["verified", "not_run", "blocked", "unavailable"]},
                        "files": {"type": "array", "items": {
                            "type": "object", "additionalProperties": False,
                            "required": ["change_id", "kind", "before_sha256",
                                         "after_sha256", "json_change_count"],
                            "properties": {
                                "change_id": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                                "kind": {"type": "string", "enum": ["add", "delete", "modify"]},
                                "before_sha256": _SHA256, "after_sha256": _SHA256,
                                "json_change_count": {"type": "integer", "minimum": 0}}}},
                        "edits": {"type": "array", "items": {
                            "type": "object", "additionalProperties": False,
                            "required": ["page", "visual", "property", "from", "to"],
                            "properties": {
                                "page": {"type": ["string", "null"]},
                                "visual": {"type": ["string", "null"]},
                                "property": {"type": "string"},
                                "from": {"type": "string"},
                                "to": {"type": "string"}}}},
                        "edits_omitted": {"type": "integer", "minimum": 0}}},
        "consistency": {"type": "object", "additionalProperties": False,
                        "required": ["subject", "status", "review", "advisory"],
                        "properties": {
                            "subject": {"type": "string", "enum": ["candidate", "original"]},
                            "status": {"type": "string", "enum": ["measured", "unknown"]},
                            "review": {"type": "integer", "minimum": 0},
                            "advisory": {"type": "integer", "minimum": 0}}},
        "counts": {"type": "object", "additionalProperties": False,
                   "required": list(_COLLECTION_NAMES),
                   "properties": {name: {"type": "integer", "minimum": 0}
                                  for name in _COLLECTION_NAMES}},
        "digests": {"type": "object", "additionalProperties": False,
                    "required": list(_COLLECTION_NAMES),
                    "properties": {name: {"type": "string", "pattern": "^[0-9a-f]{64}$"}
                                   for name in _COLLECTION_NAMES}},
        "adopt": {"type": ["object", "null"], "additionalProperties": False,
                  "required": ["tool", "run_id", "scope", "owner_approval_required"],
                  "properties": {
                      "tool": {"const": "vqs_promote"}, "run_id": {"type": "string"},
                      "scope": {"const": "static"}, "owner_approval_required": {"const": True}}},
    },
}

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
         "gallery=true instead writes an HTML sketch of the report's layout in every palette for the person to "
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
         "See the report: renders pages in Power BI Desktop and returns cropped pictures, before and after when "
         "baseline is given (then only changed pages). Windows only, about 12 seconds per picture. Works on "
         "temporary copies. Open the pictures and compare them; VQS does not judge them."),
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["report_dir"],
                     "properties": {"report_dir": {"type": "string"}, "baseline": {"type": "string"},
                                    "pages": _STRINGS, "out": {"type": "string"}}}},
    {"name": "vqs_reader", "tool": "vqs.reader",
     "description": (
         "After vqs_look: compares what small models read on the pages before and after, from the answers-before-*.json "
         "and answers-after-*.json files saved in its folder. A changed answer means the page now says something else."),
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["folder"],
                     "properties": {"folder": {"type": "string"}}}},
    {"name": "vqs_gate", "tool": "vqs.gate",
     "description": (
         "Did a change make the report worse? Read-only comparison of report_dir with the original (baseline). "
         "Fails on new consistency problems, lost or unreadable red/amber/green signals and colour scales that "
         "contradict the page text; meaning.notes lists changed fields, filters, sorting, visuals and model. "
         "style_only=true fails on those too. style = a report or `vqs learn` file whose colours are allowed."),
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["report_dir", "baseline"],
                     "properties": {"report_dir": {"type": "string"}, "baseline": {"type": "string"},
                                    "style_only": {"type": "boolean"}, "style": {"type": "string"}}}},
    {"name": "vqs_inspect", "tool": "vqs.inspect",
     "description": "Measure check-ready facts for a PBIR report.",
     "inputSchema": {
         "type": "object",
         "properties": {
             "report_dir": {"type": "string"},
             "model_dir": {"type": ["string", "null"]},
             "config_path": {"type": ["string", "null"]}},
         "required": ["report_dir"],
         "additionalProperties": False}},
    {"name": "vqs_review", "tool": "vqs.review",
     "description": "Review measured sources to a sealed verdict.",
     "inputSchema": {
         "type": "object",
         "properties": {
             "report_dir": {"type": ["string", "null"]},
             "model_dir": {"type": ["string", "null"]},
             "facts": {"type": ["object", "null"]},
             "scope": {"type": "string", "enum": ["static", "desktop",
                                                 "release"]},
             "state": {"type": "string"},
             "config_path": {"type": ["string", "null"]},
             "run_root": {"type": "string"},
             "run_id": {"type": ["string", "null"]},
             "resume_from": {"type": ["string", "null"]}},
         "required": [],
         "additionalProperties": False}},
    {"name": "vqs_propose", "tool": "vqs.propose",
     "description": "Triage a sealed review run into typed candidates.",
     "inputSchema": {
         "type": "object",
         "properties": {
             "run_root": {"type": "string"},
             "run_id": {"type": "string"},
             "facts": {"type": ["object", "null"]}},
         "required": ["run_root", "run_id"],
         "additionalProperties": False}},
    {"name": "vqs_repair", "tool": "vqs.repair",
     "description": "Validate a repair plan, execute it, and seal the run.",
     "inputSchema": {
         "type": "object",
         "properties": {
             "plan_path": {"type": "string"},
             "original": {"type": "string"},
             "candidate_root": {"type": "string"},
             "run_root": {"type": ["string", "null"]},
             "run_id": {"type": ["string", "null"]},
             "authoring_backend": {"type": "string",
                                   "enum": ["auto", "microsoft", "direct"]},
             "authoring_timeout": {"type": "integer"},
             "authoring_allow_warnings": {"type": "boolean"},
             "authoring_assurance": {"type": "string",
                                      "enum": ["portable", "production"]}},
         "required": ["plan_path", "original", "candidate_root"],
         "additionalProperties": False}},
    {"name": "vqs_verify", "tool": "vqs.verify",
     "description": "Verify a candidate differs solely by declared edits.",
     "inputSchema": {
         "type": "object",
         "properties": {
             "run_root": {"type": ["string", "null"]},
             "run_id": {"type": ["string", "null"]},
             "original": {"type": ["string", "null"]},
             "candidate": {"type": ["string", "null"]},
             "edits": {"type": ["array", "null"],
                        "items": {"type": "object"}},
             "approved_removals": {"type": ["array", "null"],
                                  "items": {"type": "string"}}},
         "required": [],
         "additionalProperties": False}},
    {"name": "vqs_run_status", "tool": "vqs.run_status",
     "description": "Report a sealed run's status and event trail.",
     "inputSchema": {
         "type": "object",
         "properties": {
             "run_root": {"type": "string"},
             "run_id": {"type": "string"}},
         "required": ["run_root", "run_id"],
         "additionalProperties": False}},
    {"name": "vqs_verify_runtime", "tool": "vqs.verify-runtime",
     "description": "Verify a sealed repair candidate live in Desktop; never the original.",
     "inputSchema": {
         "type": "object",
         "properties": {
             "run_root": {"type": "string"},
             "run_id": {"type": "string"},
             "pid": {"type": ["integer", "null"]},
             "scale": {"type": "integer"},
             "wait_seconds": {"type": "integer"},
             "reload_first": {"type": "boolean"},
             "runtime_run_id": {"type": ["string", "null"]}},
         "required": ["run_root", "run_id"],
         "additionalProperties": False}},
    {"name": "vqs_promote", "tool": "vqs.promote",
     "description": ("Promote a verified candidate onto the original with an owner "
                     "consent string (recorded consent, not identity proof). The scope "
                     "gates the evidence: static is static-only; desktop needs bound "
                     "runtime verification plus a passing recheck; release stays "
                     "blocked without trusted reviewer authority."),
     "inputSchema": {
         "type": "object",
         "properties": {
             "run_root": {"type": "string"},
             "run_id": {"type": "string"},
             "owner_approval": {"type": "string"},
             "runtime_run_id": {"type": ["string", "null"]},
             "backup_dir": {"type": ["string", "null"]},
             "desktop_recheck": {"type": "boolean"},
             "promote_run_id": {"type": ["string", "null"]},
             "scope": {"type": ["string", "null"],
                       "enum": ["static", "desktop", "release"]}},
         "required": ["run_root", "run_id", "owner_approval"],
         "additionalProperties": False}},
    {"name": "vqs_run", "tool": "vqs.run",
     "outputSchema": RUN_SUMMARY_OUTPUT_SCHEMA,
     "description": (
         "Agent-led Power BI coordinator. Modern MCP returns the sealed, path-free "
         "vqs.run-summary/2 contract: schema, status, reason_code, result_ref, "
         "needs_review, decision_groups, evidence_blockers, counts, digests and "
         "conditional adopt. A verified receipt is not report-level acceptance: "
         "the verdict covers VQS review checks only, and changes.edits "
         "lists what was edited (page, visual, property, from, to); consistency "
         "counts the whole-report xray findings still on the candidate. Run vqs_xray "
         "for whole-report consistency findings with exact fixes, then vqs gate "
         "against the original. "
         "Use mode=repair to inspect, "
         "synthesize supported edits, apply only to a disposable candidate, "
         "verify the diff, and remeasure quality. Owner choices appear in "
         "needs_review (decision_id + options), with common typography choices "
         "in decision_groups. Missing evidence appears in evidence_blockers. Show "
         "them to the owner and re-run with decisions={schema: "
         "'vqs.decision-answers/1', owner, source_sha256, answers: "
         "[{decision_id, option}]}. Never choose options on the owner's behalf. "
         "Native checks need authorized Desktop capabilities. Never overwrites "
         "the original or auto-promotes."
     ),
     "inputSchema": {
         "type": "object",
         "properties": {
             "report_dir": {"type": ["string", "null"]},
             "model_dir": {"type": ["string", "null"]},
             "facts": {"type": ["object", "null"]},
             "mode": {"type": "string",
                      "enum": ["review", "propose", "repair"]},
             "scope": {"type": "string",
                       "enum": ["static", "desktop", "release"]},
             "config_path": {"type": ["string", "null"]},
             "run_root": {"type": "string"},
             "run_id": {"type": ["string", "null"]},
             "resume_from": {"type": ["string", "null"]},
             "candidate_root": {"type": ["string", "null"]},
             "plan_path": {"type": ["string", "null"]},
             "fixer_id": {"type": ["string", "null"]},
             "reviewer": {"type": ["string", "null"]},
             "specialist_provider": {"type": ["string", "null"]},
             "pid": {"type": ["integer", "null"]},
             "renders_dir": {"type": ["string", "null"]},
             "authoring_backend": {"type": "string",
                                   "enum": ["auto", "microsoft", "direct"]},
             "live_answers": {"type": "boolean"},
             "decisions": {"type": ["object", "null"]}},
         "required": ["run_root"],
         "additionalProperties": False}},
    {"name": "vqs_theme", "tool": "vqs.theme",
     "description": ("Inspect, preview or audit an adaptive theme; apply writes "
                     "only to the explicitly chosen new disposable candidate."),
     "inputSchema": {
         "type": "object",
         "properties": {
             "action": {"type": "string",
                        "enum": ["presets", "inspect", "preview", "apply", "audit"]},
             "report_dir": {"type": ["string", "null"]},
             "candidate_root": {"type": ["string", "null"]},
             "mode": {"type": ["string", "null"], "enum": ["light", "dark", None]},
             "palette_preset": {"type": ["string", "null"]},
             "palette_path": {"type": ["string", "null"]}},
         "required": ["action"],
         "additionalProperties": False}},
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
    {"name": "vqs_design", "tool": "vqs.design",
     "description": "Compact story and quality findings, supported disposable candidate repairs, remaining defects and local evidence. Source-only by default; desktop=true opts into local rendering and candidate comparison. No separate AI provider or promotion. Set propose=true to only plan (incompatible with desktop=true).",
     "inputSchema": {"type": "object",
                     "properties": {"report_dir": {"type": "string"},
                                    "out": {"type": "string"},
                                    "propose": {"type": "boolean"},
                                    "desktop": {"type": "boolean"},
                                    "bundle_dir": {"type": "string"},
                                    "regions_dir": {"type": "string"},
                                    "intent_contract": {"type": "object"}},
                     "required": ["report_dir", "out"], "additionalProperties": False}},
    {"name": "vqs_visual_qa", "tool": "vqs.visual_qa",
     "description": "Run coordinated intelligent Visual QA: capture plan, G0 spacing/fidelity, pixel QA, occlusion, suspect routing, unified findings, and safe repair plan.",
     "inputSchema": {
         "type": "object",
         "properties": {
             "report_dir": {"type": "string"},
             "bundle_dir": {"type": ["string", "null"]},
             "regions_dir": {"type": ["string", "null"]},
             "baseline_bundle": {"type": ["string", "null"]},
             "spacing_policy": {"type": ["object", "null"]},
             "pixel_policy": {"type": ["object", "null"]},
             "data_bounds": {"type": ["object", "null"]},
             "measure_formats": {"type": ["object", "null"]},
             "cache_path": {"type": ["string", "null"]},
             "reviewer": {"type": ["string", "null"]},
             "specialist_provider": {"type": ["string", "null"]},
             "scale": {"type": "integer", "enum": [1, 2]},
             "desktop_version": {"type": ["string", "null"]},
             "viewport": {"type": ["string", "null"]},
             "data_snapshot_sha256": {"type": ["string", "null"]}},
         "required": ["report_dir"],
         "additionalProperties": False}},
)

# Legacy and non-coordinator JSON object outputs. The modern vqs_run tool
# advertises RUN_SUMMARY_OUTPUT_SCHEMA above (including preflight refusals).
# Other tool response shapes remain unchanged.
OUTPUT_SCHEMA = {"type": "object", "additionalProperties": True,
                 "properties": {
                     "verdict": {"type": "string"},
                     "outcome": {"type": ["string", "null"]},
                     "run_id": {"type": ["string", "null"]},
                     "run_dir": {"type": ["string", "null"]},
                     "candidate": {"type": ["string", "null"]},
                     "next_actions": {"type": "array", "items": {"type": "string"}},
                     "blocked_reasons": {"type": "array", "items": {"type": "string"}}}}

# What an agent sees by default. The rest stays callable; VQS_MCP_TOOLS=all lists it too.
MAIN_TOOLS = ("vqs_xray", "vqs_set", "vqs_restyle", "vqs_fleet", "vqs_gate", "vqs_look")


def listed_tools(everything: bool) -> list[dict[str, Any]]:
    return [spec for spec in TOOL_SPECS if everything or spec["name"] in MAIN_TOOLS]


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
