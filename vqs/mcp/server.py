"""Stdio JSON-RPC transport for VQS agent tools (no third-party deps).

Reads newline-delimited JSON-RPC 2.0 requests from stdin, writes one
response per request to stdout, and exits 0 on EOF. Only JSON-RPC
traffic goes to stdout; nothing is ever logged there. Tool verdicts
(including blocked) are normal results, never transport errors:
``isError`` is reserved for malformed calls the schemas reject.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from vqs import __version__
from vqs.mcp.schemas import OUTPUT_SCHEMA, TOOL_SPECS, validate_call

LEGACY_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
MODERN_VERSION = "2026-07-28"
SUPPORTED_VERSIONS = (*LEGACY_VERSIONS, MODERN_VERSION)
VERSION_META = "io.modelcontextprotocol/protocolVersion"
CAPABILITIES_META = "io.modelcontextprotocol/clientCapabilities"
SERVER_META = "io.modelcontextprotocol/serverInfo"
SERVER_NAME = "vqs-mcp"
_VERDICTS = {0: "pass", 1: "fail", 2: "blocked"}
# Clients put this in front of the model, so MCP agents need no AGENTS.md setup.
INSTRUCTIONS = """VQS checks and improves Power BI reports (PBIR, .pbip, .pbix).
Work on a copy or a committed project, never the only original.
After every change you make to a visual, page, filter, title, measure or table, with whatever tool: vqs_gate against
the original. It names every problem the change added, e.g. a new chart that repeats one number in every bar.
Fix it, do not hand it over (switched-off relationship: a measure with USERELATIONSHIP, or switch it on if the task is to repair).
Without a copy of the original, use vqs_check. For "is it clear?" or "where does this number come from?" start with vqs_check (judge, about), then read the
formulas, data queries and relationships yourself: no findings does not mean no problems.
To change the look:
1. vqs_xray brief=true: every visual with its current formatting, and what is inconsistent.
2. vqs_set apply=["all"] dry_run=true, then without dry_run: the exact fixes; or your own edits.
   For a recolour, dark mode, brand colours or "make it look like report X" (style) use vqs_restyle once
   instead of editing visuals; vqs_fleet does a whole folder.
3. vqs_gate against the original (style_only=true if only styling should change).
4. vqs_look with the original as baseline (Windows): open the after picture of every page, not a sample, and compare.
Show "blocked" reasons and warnings to the person; never promote or overwrite on your own."""


def _dispatch(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Run one validated tool call through the shared engine."""
    from vqs.evidence import decode_cache_scope

    with decode_cache_scope():  # one tool call is one run
        return _dispatch_call(name, arguments)


def _blocked(tool: str, reason: str) -> dict[str, Any]:
    return {"tool": tool, "verdict": "blocked", "blocked_reasons": [reason]}


def _dispatch_call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name == "vqs_restyle":
        from vqs.restyle import default_out, request
        from vqs.restyle_gallery import write_gallery

        out = Path(arguments["out"]) if arguments.get("out") else None
        try:
            if arguments.get("gallery"):
                return {"tool": "vqs.restyle", "verdict": "pass", "note": "layout sketch, not a Power BI render",
                        "gallery": str(write_gallery(Path(arguments["report_dir"]), out or default_out(), None))}
            result = request(arguments["report_dir"], palette=arguments.get("palette"),
                             brand=arguments.get("brand"), mode=arguments.get("mode"),
                             style=arguments.get("style"), out=out)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return _blocked("vqs.restyle", str(exc))
        kept = result["statusText"]
        return {"tool": "vqs.restyle", "verdict": _VERDICTS[result["exit"]], **result,
                "statusText": kept[:12], "statusTextTotal": len(kept)}
    if name == "vqs_set":
        from vqs.agent_edit import set_properties, undo

        report, edits, apply = arguments["report_dir"], arguments.get("edits") or [], arguments.get("apply") or []
        if arguments.get("undo"):
            lines, code = undo(report, arguments["undo"])
        elif not edits and not apply:
            return _blocked("vqs.set", "give edits, apply or undo")
        else:
            lines, code = set_properties(report, edits, apply=apply, pages=arguments.get("pages"),
                                         dry_run=arguments.get("dry_run", False))
        return {"tool": "vqs.set", "verdict": _VERDICTS[code], "lines": lines}
    if name == "vqs_check":
        from vqs.check import check, question

        if arguments.get("about"):
            from vqs.trail import about

            try:
                return {"tool": "vqs.check", "verdict": "pass", "about": about(arguments["report_dir"], arguments["about"])}
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
                return _blocked("vqs.check", str(exc))
        result = check(arguments["report_dir"])
        return result if result["verdict"] == "blocked" else {**result, "judge": question(
            arguments["report_dir"], limit=60_000, findings=result.get("findings") or [])}
    if name == "vqs_gate":
        from vqs import gate

        return gate.compact(gate.run(arguments["report_dir"], baseline=Path(arguments["baseline"]),
                                     style_only=arguments.get("style_only", False), style=arguments.get("style")))
    if name in ("vqs_fleet", "vqs_look"):
        from vqs import fleet, look

        out = Path(arguments["out"]) if arguments.get("out") else None
        try:
            if name == "vqs_look":
                return look.look(arguments["report_dir"], arguments.get("baseline"), out, arguments.get("pages"))
            result = fleet.fleet(arguments["folder"], out, **{k: arguments.get(k) for k in ("palette", "brand", "mode", "style")})
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return _blocked(name.replace("_", "."), str(exc))
        return {"verdict": {**_VERDICTS, 1: "needs_review"}[result["exit"]], **fleet.exceptions(result)}
    if name == "vqs_xray" and arguments.get("brief"):
        from vqs.agent_edit import brief_result

        if arguments.get("baseline"):
            return _blocked("vqs.xray", "baseline does not work with brief")
        try:
            text, verdict = brief_result(arguments["report_dir"], pages=arguments.get("pages"))
        except ValueError as exc:
            return _blocked("vqs.xray", str(exc))
        return {"tool": "vqs.xray", "verdict": verdict, "brief": text}
    from vqs.xray import xray_report

    if arguments.get("pages"):
        return _blocked("vqs.xray", "pages only works with brief")
    return xray_report(arguments["report_dir"], baseline=arguments.get("baseline"))


def _modern_request(message: dict[str, Any]) -> tuple[bool, str | None]:
    params = message.get("params")
    meta = params.get("_meta") if isinstance(params, dict) else None
    if not isinstance(meta, dict) or VERSION_META not in meta:
        return False, None
    requested = meta.get(VERSION_META)
    if requested != MODERN_VERSION:
        return True, requested if isinstance(requested, str) else str(requested)
    if not isinstance(meta.get(CAPABILITIES_META), dict):
        return True, "invalid_client_capabilities"
    info = meta.get("io.modelcontextprotocol/clientInfo")
    if (not isinstance(info, dict)
            or not isinstance(info.get("name"), str)
            or not info["name"].strip()
            or not isinstance(info.get("version"), str)
            or not info["version"].strip()):
        return True, "invalid_client_info"
    return True, None


def _server_identity() -> dict[str, str]:
    return {"name": SERVER_NAME, "version": __version__}


def handle_message(message: Any,
                   session: dict[str, Any] | None = None) -> dict | None:
    """Handle one parsed JSON-RPC message; None for notifications and
    response/error frames (S18: strict lifecycle order and envelope).

    R23: tools/list and tools/call need a live session (initialize
    followed by the initialized notification); without one they are
    rejected with -32002 before touching anything. Session state
    rides the call — this module keeps no session globals.
    """
    if not isinstance(message, dict):
        return {"jsonrpc": "2.0", "id": None,
                "error": {"code": -32600, "message": "Invalid Request"}}
    if message.get("jsonrpc") != "2.0":
        if "id" not in message:
            return None  # invalid notification: ignore, never answer
        return {"jsonrpc": "2.0", "id": message.get("id"),
                "error": {"code": -32600, "message": "Invalid Request"}}
    if "method" not in message:
        return None  # response/error frame: never answer, no side effects
    method = message.get("method")
    request_id = message.get("id", None)
    modern, modern_error = _modern_request(message)
    if method == "server/discover":
        return {"jsonrpc": "2.0", "id": request_id,
                "result": {"resultType": "complete",
                           "supportedVersions": list(SUPPORTED_VERSIONS),
                           "capabilities": {"tools": {}},
                           "instructions": INSTRUCTIONS,
                           "ttlMs": 300000, "cacheScope": "public",
                           "_meta": {SERVER_META: _server_identity()}}}
    if modern and modern_error is not None:
        if modern_error in ("invalid_client_capabilities", "invalid_client_info"):
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32602, "message": modern_error}}
        return {"jsonrpc": "2.0", "id": request_id,
                "error": {"code": -32022,
                          "message": "Unsupported protocol version",
                          "data": {"requested": modern_error,
                                   "supported": list(SUPPORTED_VERSIONS)}}}
    if "id" not in message:
        if (session is not None and method == "notifications/initialized"
                and session.get("initialized")):
            session["notified"] = True
        return None  # notification: no response, even for unknown methods
    if method == "initialize":
        params = message.get("params")
        version = params.get("protocolVersion") if isinstance(params, dict) else None
        fields = params if isinstance(params, dict) else {}
        client_info = fields.get("clientInfo")
        if version not in LEGACY_VERSIONS:
            # Preserve the conservative fail-closed legacy handshake.
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32602,
                              "message": f"Unsupported protocolVersion {version!r}; "
                                         f"supported: {', '.join(LEGACY_VERSIONS)}"}}
        name = client_info.get("name") if isinstance(client_info, dict) else None
        version_text = (client_info.get("version")
                        if isinstance(client_info, dict) else None)
        if (not isinstance(fields.get("capabilities"), dict)
                or not isinstance(client_info, dict)
                or not isinstance(name, str) or not name.strip()
                or not isinstance(version_text, str)
                or not version_text.strip()):
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32602,
                              "message": "initialize requires capabilities "
                                         "and clientInfo {name, version} "
                                         "as nonempty strings"}}
        if session is not None:
            session["initialized"] = True
            session["protocolVersion"] = version
            session["clientInfo"] = {"name": client_info["name"],
                                     "version": client_info["version"]}
        return {"jsonrpc": "2.0", "id": request_id,
                "result": {"protocolVersion": version,
                           "capabilities": {"tools": {}},
                           "instructions": INSTRUCTIONS,
                           "serverInfo": {"name": SERVER_NAME,
                                          "version": __version__}}}
    if (method in ("tools/list", "tools/call")
            and not modern
            and (session is None or not session.get("initialized")
                 or not session.get("notified"))):
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32002,
                              "message": "Server not initialized; send initialize "
                                         "and notifications/initialized first"}}
    if method == "tools/list":
        negotiated = (MODERN_VERSION if modern
                      else session.get("protocolVersion", "2024-11-05")
                      if session is not None else "2024-11-05")
        include_output = negotiated in ("2025-06-18", "2025-11-25",
                                        MODERN_VERSION)
        listed = [{"name": spec["name"],
                   "description": spec["description"],
                   "inputSchema": spec["inputSchema"],
                   **({"outputSchema": OUTPUT_SCHEMA}
                      if include_output else {})}
                  for spec in TOOL_SPECS]
        result: dict[str, Any] = {"tools": listed}
        if modern:
            result.update(resultType="complete", ttlMs=300000,
                          cacheScope="public",
                          _meta={SERVER_META: _server_identity()})
        return {"jsonrpc": "2.0", "id": request_id, "result": result}
    if method == "tools/call":
        params = message.get("params")
        if not isinstance(params, dict):
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32602, "message": "Invalid params"}}
        spec, error = validate_call(params.get("name"),
                                    params.get("arguments", {}))
        if error is not None:
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32602, "message": error}}
        assert spec is not None
        negotiated = (MODERN_VERSION if modern else
                      session.get("protocolVersion", "2024-11-05")
                      if session is not None else "2024-11-05")
        compact = negotiated in ("2025-06-18", "2025-11-25",
                                 MODERN_VERSION)
        arguments = params.get("arguments", {})
        try:
            output = _dispatch(spec["name"], arguments)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32603, "message": f"Internal error: {exc}"}}
        wire = json.dumps(output, ensure_ascii=False)
        result: dict[str, Any] = {"content": [
            {"type": "text", "text": wire}]}
        if compact:
            result["structuredContent"] = output
        if modern:
            result.update(resultType="complete",
                          _meta={SERVER_META: _server_identity()})
        return {"jsonrpc": "2.0", "id": request_id, "result": result}
    return {"jsonrpc": "2.0", "id": request_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"}}


def serve(reader: Any = None, writer: Any = None) -> int:
    """Serve one stdio session; streams are injectable for tests."""
    from vqs.cli import speak_utf8

    speak_utf8(sys.stdin, sys.stdout)
    reader = sys.stdin if reader is None else reader
    writer = sys.stdout if writer is None else writer
    session: dict[str, Any] = {}
    for line in reader:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            writer.write(json.dumps(
                {"jsonrpc": "2.0", "id": None,
                 "error": {"code": -32700,
                           "message": "Parse error"}}) + "\n")
            writer.flush()
            continue
        response = handle_message(message, session)
        if response is not None:
            writer.write(json.dumps(response, ensure_ascii=False) + "\n")
            writer.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    """Launch the stdio server; argv must be empty (no shell tool, no flags)."""
    if argv:
        sys.stderr.write("vqs-mcp takes no arguments; speak JSON-RPC on stdio\n")
        return 2
    return serve()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
