"""The vqs command line."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from .install import package_version


def _page_list(text: str | None) -> list[str] | None:
    """`--pages a,b` as a list; an empty value stays a blank entry, which is refused later."""
    return None if text is None else [p for p in text.split(",") if p.strip()] or [""]


def _private_run_root() -> Path:
    """User-private state directory; never write default runs into a checkout."""
    if os.name == "nt":
        location = os.environ.get("LOCALAPPDATA")
        root = Path(location) if location else Path.home() / "AppData" / "Local"
        return root / "VQS" / "runs"
    location = os.environ.get("XDG_STATE_HOME")
    root = Path(location) if location else Path.home() / ".local" / "state"
    return root / "vqs" / "runs"


def _doctor() -> int:
    """Print the capability report; always exit 0, never gate."""
    from vqs.doctor import report

    print(json.dumps(report(), indent=2, ensure_ascii=False))
    return 0


def _tool_config(path: Path | None) -> tuple[dict, list[str]]:
    from vqs.config import load_config

    return load_config(path)


def _gate(args) -> int:
    """Pull-request gate: fail only on findings the change introduces."""
    from vqs import gate

    config, issues = _tool_config(args.config)
    if issues:
        print(json.dumps({"tool": "vqs.gate", "verdict": "blocked",
                          "reason": "; ".join(issues)}))
        return 2
    decisions = None
    if args.decisions is not None:
        try:
            decisions = json.loads(args.decisions.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            print(json.dumps({"tool": "vqs.gate", "verdict": "blocked",
                              "reason": f"unreadable decision answers: {exc}"}))
            return 2
    result = gate.run(str(args.report), baseline=args.baseline,
                      model=str(args.model) if args.model else None,
                      decisions=decisions, config=config, style_only=args.style_only, style=args.style)
    root = args.sarif_root or Path.cwd()
    emitted = False
    try:
        if args.emit_baseline is not None and result["verdict"] != "blocked":
            # Meaning findings describe a change, not a revision, so a baseline never stores them.
            items = [i for i in result["new"] + result["unchanged"] + result["waived"]
                     if not i["check"].startswith("meaning.")]
            args.emit_baseline.write_text(json.dumps({
                "schema": gate.BASELINE_SCHEMA, "report": Path(result["report"]).name,
                 "source_sha256": result["source_sha256"],
                 "policy": result["policy"], "geometry": result["geometry"],
                "items": sorted(({"subject": i["subject"], "check": i["check"],
                                  "status": i["status"],
                                  **({"magnitude": i["magnitude"]} if "magnitude" in i else {})}
                                 for i in items),
                                key=lambda i: i["subject"])},
                sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n",
                encoding="utf-8")
            emitted = True
        # A blocked gate still writes SARIF: missing evidence is the most
        # severe outcome and CI must be able to annotate it.
        if args.sarif is not None:
            args.sarif.write_text(json.dumps(gate.sarif(result, root), indent=2)
                                  + "\n", encoding="utf-8")
        if args.out is not None:
            args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False)
                                + "\n", encoding="utf-8")
    except OSError as exc:
        print(json.dumps({"tool": "vqs.gate", "verdict": "blocked",
                          "reason": f"{type(exc).__name__}: {exc}"}))
        return 2
    if args.github:
        for line in gate.github_annotations(result, root):
            print(line)
    compact = gate.compact(result)
    if emitted:
        compact["baseline_written"] = str(args.emit_baseline)
    print(gate.render_text(compact) if args.format == "text" else json.dumps(compact, indent=2, ensure_ascii=False))
    code = {"pass": 0, "fail": 1}.get(result["verdict"], 2)
    # Capturing a baseline is its own operation, not a comparison: with
    # no --baseline to compare against, `compare` calls every existing
    # finding "new", so the documented "store a baseline" command would
    # otherwise exit 1 and fail the CI step that just succeeded.
    if emitted and args.baseline is None:
        code = 0
    return code


def _mcp() -> int:
    """Launch the stdio MCP server on this process's stdio."""
    from vqs.mcp.server import serve

    return serve()


def _write_theme_out(out: Path | None, payload: dict) -> None:
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    print(text)


def _theme(args: argparse.Namespace) -> int:
    """Adaptive theme engine (issue #80); candidate-only writes."""
    from .theme import (
        ThemeError,
        apply_theme,
        audit_candidate,
        inspect_report,
        load_palette,
        palette_contrast_check,
        palette_presets,
        preview_plan,
    )

    try:
        if args.theme_action == "presets":
            _write_theme_out(args.out, {"status": "pass",
                "presets": list(palette_presets()),
                "default": "executive-blue",
                "modes": ["light", "dark"]})
            return 0
        if args.theme_action == "inspect":
            payload = inspect_report(args.report)
            _write_theme_out(args.out, payload)
            return 0
        if args.theme_action == "audit":
            payload = audit_candidate(args.candidate)
            _write_theme_out(args.out, payload)
            return {"pass": 0, "fail": 1, "unknown": 2}[payload["status"]]
        palette = load_palette(args.mode, args.palette, args.palette_preset)
        violations = palette_contrast_check(palette)
        if violations:
            payload = {"status": "blocked", "command": args.theme_action,
                       "mode": args.mode,
                       "reason": "palette contrast check failed",
                       "violations": violations}
            _write_theme_out(args.out, payload)
            return 2
        if args.theme_action == "preview":
            payload = preview_plan(args.report, args.mode, palette)
            payload["palettePreset"] = (args.palette_preset if args.palette is None
                                        else "custom")
            _write_theme_out(args.out, payload)
            return 0
        if args.theme_action == "apply":
            payload = apply_theme(args.report, args.mode, palette,
                                  args.candidate_root)
            payload["palettePreset"] = (args.palette_preset if args.palette is None
                                        else "custom")
            print(json.dumps(payload, indent=2, ensure_ascii=False))
            return 0
        print(json.dumps({"status": "blocked",
                          "reason": f"unknown theme action {args.theme_action}"}))
        return 2
    except (ThemeError, OSError, ValueError, KeyError, TypeError) as exc:
        payload = {"status": "blocked",
                   "reason": f"{type(exc).__name__}: {exc}"}
        out = getattr(args, "out", None)
        if out is not None:
            try:
                _write_theme_out(out, payload)
            except OSError:
                print(json.dumps(payload))
        else:
            print(json.dumps(payload))
        return 2


def speak_utf8(*streams: Any) -> None:
    """Files, pipes and agents get UTF-8. Windows would use an old character set and fail on a name like Tržby → 2026."""
    for stream in streams:
        if hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")


def main(argv: list[str] | None = None) -> int:
    from .evidence import decode_cache_scope

    speak_utf8(sys.stdout, sys.stderr)
    with decode_cache_scope():  # one command is one run
        return _main(argv)


def _main(argv: list[str] | None = None) -> int:
    from .theme import palette_presets

    parser = argparse.ArgumentParser(
        prog="vqs", formatter_class=argparse.RawDescriptionHelpFormatter,
        description=("Visual Quality System - better-looking, more consistent Power BI reports\n\n"
                     "Main commands:\n"
                     "  vqs restyle REPORT --gallery          compare palettes on your own layout\n"
                     "  vqs restyle REPORT --palette NAME     themed copy; the original is never changed\n"
                     "  vqs restyle REPORT --brand \"#0B5FFF\"  the same, from your brand colours\n"
                     "  vqs restyle REPORT --style BEST       the same, copying the look of another report\n"
                     "  vqs fleet FOLDER --style BEST         every report in a folder; lists the exceptions\n"
                     "  vqs check REPORT                      will readers understand it, in plain words\n"
                     "  vqs check REPORT --ask                the same as a question for any AI\n"
                     "  vqs check REPORT --about \"NAME\"       where a number comes from, step by step\n"
                     "  vqs xray REPORT                       what is inconsistent (--brief for agents)\n"
                     "  vqs set COPY --apply all --dry-run    exact fixes on a working copy, with undo\n"
                     "  vqs gate HEAD --baseline BASE         did a change make the report worse\n"
                     "  vqs look COPY --baseline ORIGINAL     pictures before and after (Windows)\n"
                     "  vqs agents-md FOLDER                  teach AI agents when and how to use VQS"))
    parser.add_argument("--version", action="version",
                        version=f"vqs {package_version() or 'unknown'}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND",
                                     title="All commands")
    restyle_cmd = commands.add_parser(
        "restyle", help="Themed, validated COPY of a report in one command (original untouched)")
    restyle_cmd.add_argument("report", type=Path, help=".pbix, .pbit, .pbip or *.Report folder; a .pbix gives a new .pbix")
    restyle_palette = restyle_cmd.add_mutually_exclusive_group()
    restyle_palette.add_argument("--palette", choices=palette_presets(), default=None,
                                 help="Packaged palette (default executive-blue; see `vqs theme presets`)")
    restyle_palette.add_argument("--brand", metavar='"#HEX[,#HEX[,#HEX]]"', default=None,
                                 help="Build a palette from 1-3 brand colours; the first leads the data colours")
    restyle_palette.add_argument("--style", type=Path, metavar="FILE", default=None,
                                 help="House style: a file from `vqs learn`, or simply the report to copy the look from")
    restyle_cmd.add_argument("--mode", choices=("light", "dark"), default=None,
                             help="Default light; a --style file brings its own")
    restyle_cmd.add_argument("--gallery", action="store_true",
                             help="Only write an HTML page sketching your report's layout in every palette")
    restyle_cmd.add_argument("--page", metavar="NAME", default=None,
                             help="Page to sketch with --gallery (default: the one with the most visuals)")
    restyle_cmd.add_argument("--out", type=Path, default=None,
                             help="New folder for the copy, or a new .pbix name (default: a new folder in the user state directory)")
    restyle_cmd.add_argument("--format", choices=("text", "json"), default="text")
    check_cmd = commands.add_parser(
        "check", help="Will readers understand this report? Hidden filters, wrong titles, meaningless sums")
    check_cmd.add_argument("report", type=Path, help=".pbix, .pbit, .pbip, project root or *.Report")
    check_cmd.add_argument("--format", choices=("text", "json"), default="text")
    check_cmd.add_argument("--ask", action="store_true",
                           help="Print a ready question for any AI: what each page shows, how it is made and what it hides")
    check_cmd.add_argument("--about", action="append", metavar="NAME", default=None,
                           help="Where does it come from? A number, a visual's title or a page: filters, slicers, formulas "
                                "step by step, tables and their relationships; repeatable")
    learn_cmd = commands.add_parser(
        "learn", help="Write down a good report's colours and fonts as a house style")
    learn_cmd.add_argument("report", type=Path, help="The report whose look others should follow")
    learn_cmd.add_argument("--out", type=Path, default=Path("house-style.json"), help="Default house-style.json")
    fleet_cmd = commands.add_parser(
        "fleet", help="Restyle every report in a folder (copies); lists only the exceptions")
    fleet_cmd.add_argument("folder", type=Path)
    fleet_palette = fleet_cmd.add_mutually_exclusive_group()
    fleet_palette.add_argument("--palette", choices=palette_presets(), default=None)
    fleet_palette.add_argument("--brand", metavar='"#HEX[,#HEX[,#HEX]]"', default=None)
    fleet_palette.add_argument("--style", type=Path, metavar="FILE", default=None)
    fleet_cmd.add_argument("--mode", choices=("light", "dark"), default=None)
    fleet_cmd.add_argument("--out", type=Path, default=None, help="New folder outside FOLDER for the copies")
    fleet_cmd.add_argument("--format", choices=("text", "json"), default="text")
    theme_cmd = commands.add_parser(
        "theme", help="Adaptive Light/Dark theme engine (candidate-only)")
    theme_actions = theme_cmd.add_subparsers(dest="theme_action", required=True)
    theme_presets = theme_actions.add_parser(
        "presets", help="List packaged Light/Dark palettes")
    theme_presets.add_argument("--out", type=Path, default=None)
    theme_inspect = theme_actions.add_parser("inspect", help="Classify every color occurrence")
    theme_inspect.add_argument("report", type=Path, help="*.Report folder or .pbip")
    theme_inspect.add_argument("--out", type=Path, default=None)
    theme_preview = theme_actions.add_parser("preview", help="Read-only re-theme plan")
    theme_preview.add_argument("report", type=Path, help="*.Report folder or .pbip")
    theme_preview.add_argument("--mode", choices=("light", "dark"), required=True)
    palette_preview = theme_preview.add_mutually_exclusive_group()
    palette_preview.add_argument("--palette", type=Path, default=None)
    palette_preview.add_argument("--palette-preset",
                                 choices=palette_presets(),
                                 default="executive-blue")
    theme_preview.add_argument("--out", type=Path, default=None)
    theme_apply = theme_actions.add_parser("apply", help="Write a themed candidate project")
    theme_apply.add_argument("report", type=Path, help="*.Report folder or .pbip")
    theme_apply.add_argument("--mode", choices=("light", "dark"), required=True)
    palette_apply = theme_apply.add_mutually_exclusive_group()
    palette_apply.add_argument("--palette", type=Path, default=None)
    palette_apply.add_argument("--palette-preset",
                               choices=palette_presets(),
                               default="executive-blue")
    theme_apply.add_argument("--candidate-root", type=Path, required=True)
    theme_audit = theme_actions.add_parser("audit", help="Audit a themed candidate")
    theme_audit.add_argument("candidate", type=Path, help="Candidate project, .pbip, or *.Report")
    theme_audit.add_argument("--out", type=Path, default=None)
    xray_cmd = commands.add_parser(
        "xray",
        help="Fast whole-report PBIR X-ray: layout, cross-page style/color drift, table widths, and changed pages",
    )
    xray_cmd.add_argument("report", type=Path, help="Local .pbip, project root, or enhanced *.Report folder")
    xray_cmd.add_argument("--baseline", type=Path, default=None,
                          help="Optional baseline report for exact changed_pages targeted recapture diff")
    xray_cmd.add_argument("--format", choices=("markdown", "json"), default="markdown",
                          help="Output format (default: markdown)")
    xray_cmd.add_argument("--out", type=Path, default=None,
                          help="Write X-ray output to file instead of stdout")
    xray_cmd.add_argument("--brief", action="store_true",
                          help="Short agent map: every visual (id, type, box, title, fields) + top findings; "
                               "one line per page for large reports")
    xray_cmd.add_argument("--pages", default=None,
                          help="With --brief: comma-separated page-name prefixes to show")
    from vqs.agent_edit import GUIDE

    set_cmd = commands.add_parser(
        "set", help="Formatting edits on your working copy (auto-fixes or VISUAL object.property=value), with proof",
        description=GUIDE, formatter_class=argparse.RawDescriptionHelpFormatter)
    set_cmd.add_argument("report", type=Path, help="Working-copy .pbip, project root or *.Report (edited in place)")
    set_cmd.add_argument("assignments", nargs="*",
                         help='e.g. "p1_kpi1 labels.labelDisplayUnits=1000000" or "PAGE/VISUAL title.fontSize=14"')
    set_cmd.add_argument("--apply", nargs="+", metavar="FINDING",
                         help="all, a rule (drift.kpi_label_weight, table_fit_to_content) or a finding id")
    set_cmd.add_argument("--pages", help="Comma-separated page-name prefixes; edits on other pages are refused, auto-fixes there are skipped")
    set_cmd.add_argument("--dry-run", action="store_true", help="Print the edits; write nothing")
    set_cmd.add_argument("--undo", metavar="DIR", help="Restore the files one earlier vqs set changed")
    set_cmd.add_argument("--no-validate", action="store_true")
    guide_cmd = commands.add_parser("agents-md", help="Teach AI agents VQS: FOLDER/AGENTS.md plus an agent skill",
                                    description="Writes a VQS section into FOLDER/AGENTS.md and the skill into FOLDER/.claude/skills/vqs "
                                                "(Claude Code) and FOLDER/.agents/skills/vqs (Codex and others). Your own notes and "
                                                "skills are kept. Run it again after a VQS update.")
    guide_cmd.add_argument("folder", type=Path, nargs="?", default=Path("."), help="The folder with your reports; default: this one")
    commands.add_parser("doctor", help="Report external tool capabilities; never installs")
    gate_cmd = commands.add_parser(
        "gate", help="PR gate: fail only on findings a change introduces (SARIF/GitHub)")
    gate_cmd.add_argument("report", type=Path, help="Head .pbip, project root or *.Report")
    gate_cmd.add_argument("--baseline", type=Path, default=None,
                          help="Base revision (.pbip/*.Report) or vqs.gate-baseline/3 JSON; "
                               "without it every current finding is new")
    gate_cmd.add_argument("--style", type=Path, default=None,
                          help="House style file or report: also fail on colours outside it")
    gate_cmd.add_argument("--style-only", action="store_true",
                          help="Also fail when fields, filters, sorting, visuals or the model changed "
                               "(for work that should only change styling)")
    gate_cmd.add_argument("--model", type=Path, default=None)
    gate_cmd.add_argument("--config", type=Path, default=None)
    gate_cmd.add_argument("--decisions", type=Path, default=None,
                          help="Owner answers; 'accept' waivers excuse their subjects")
    gate_cmd.add_argument("--sarif", type=Path, default=None,
                          help="Write SARIF 2.1.0 (GitHub code scanning)")
    gate_cmd.add_argument("--sarif-root", type=Path, default=None,
                          help="Repository root for SARIF/annotation paths (default: cwd)")
    gate_cmd.add_argument("--github", action="store_true",
                          help="Print ::error workflow annotations for new findings")
    gate_cmd.add_argument("--emit-baseline", type=Path, default=None,
                          help="Write the head findings as a reusable baseline JSON")
    gate_cmd.add_argument("--format", choices=("json", "text"), default="json", help="text: a few lines")
    gate_cmd.add_argument("--out", type=Path, default=None,
                          help="Write the full gate result JSON")
    look_cmd = commands.add_parser(
        "look", help="Render pages in Power BI Desktop, next to the original (Windows)")
    look_cmd.add_argument("report", type=Path, help=".pbip, project root or *.Report")
    look_cmd.add_argument("--baseline", type=Path, default=None,
                          help="Original to show next to it; only changed pages are rendered")
    look_cmd.add_argument("--page", action="append", default=None, help="Page name or id; repeatable")
    look_cmd.add_argument("--out", type=Path, default=None, help="Empty folder for look.html and the pictures")
    reader_cmd = commands.add_parser(
        "reader", help="Compare what small models read on the pages before and after (folder from `vqs look`)")
    reader_cmd.add_argument("folder", type=Path)
    commands.add_parser("mcp", help="Launch the stdio MCP server (tools vqs_*)")
    args = parser.parse_args(argv)
    if args.command == "restyle":
        from vqs.restyle import cli as restyle_cli

        return restyle_cli(args)
    if args.command == "check":
        from vqs.check import check, question
        from vqs.check import render_text as check_text

        if args.about:
            from vqs.trail import about

            try:
                print(about(args.report, args.about))
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
                print(f"blocked: {exc}")
                return 2
            return 0
        result = check(args.report)
        if args.ask and result["verdict"] != "blocked":
            print(question(args.report, findings=result.get("findings") or []))
            return 0
        print(json.dumps(result, indent=2, ensure_ascii=False) if args.format == "json" else check_text(result))
        return {"pass": 0, "needs_review": 1, "blocked": 2}[result["verdict"]]
    if args.command == "theme":
        return _theme(args)
    if args.command == "set":
        from vqs.agent_edit import set_properties, undo

        if args.undo:
            lines, rc = undo(args.report, args.undo)
        elif not args.assignments and not args.apply:
            lines, rc = ['give assignments ("VISUAL object.property=value") or --apply all; see vqs set --help'], 2
        else:
            lines, rc = set_properties(args.report, args.assignments, validate=not args.no_validate,
                                       apply=args.apply, dry_run=args.dry_run,
                                       pages=_page_list(args.pages))
        print("\n".join(lines))
        return rc
    if args.command == "agents-md":
        from vqs.agent_edit import write_guide, write_skill

        try:
            print("\n".join([f"wrote {write_guide(args.folder)}", *write_skill(args.folder)]))
        except (OSError, ValueError) as exc:
            print(f"blocked: {exc}")
            return 2
        return 0
    if args.command == "xray" and ((args.brief and (args.baseline or args.format != "markdown"))
                                   or (args.pages is not None and not args.brief)):
        print("blocked: --brief does not work with --baseline or --format json" if args.brief
              else "blocked: --pages only works with --brief")
        return 2
    if args.command == "xray" and args.brief:
        from vqs.agent_edit import brief

        try:
            text = brief(args.report, pages=_page_list(args.pages))
        except ValueError as exc:  # malformed visual.json blocks, never crashes
            print(f"blocked: {exc}")
            return 2
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(text, encoding="utf-8")
        else:
            print(text, end="")
        return 0
    if args.command == "xray":
        from vqs.xray import main_xray

        _payload, text, rc = main_xray(args.report, baseline=args.baseline, fmt=args.format)
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(text, encoding="utf-8")
        else:
            print(text, end="" if text.endswith("\n") else "\n")
        return rc
    if args.command == "doctor":
        return _doctor()
    if args.command == "gate":
        return _gate(args)
    if args.command == "learn":
        from vqs.learn import learn
        from vqs.learn import render_text as learn_text

        try:
            if args.out.exists():
                raise ValueError(f"{args.out} exists; choose another --out")
            style = learn(args.report)
            args.out.write_text(json.dumps(style, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            print(f"blocked: {exc}")
            return 2
        print(learn_text(style, args.out))
        return 0
    if args.command == "fleet":
        from vqs import fleet

        try:
            result = fleet.fleet(args.folder, args.out, palette=args.palette, brand=args.brand, mode=args.mode, style=args.style)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"blocked: {exc}")
            return 2
        print(json.dumps(result, indent=2, ensure_ascii=False) if args.format == "json" else fleet.render_text(result))
        return result["exit"]
    if args.command == "reader":
        from vqs import reader

        try:
            result = reader.compare(args.folder)
        except (OSError, ValueError, TypeError) as exc:
            print(f"blocked: {exc}")
            return 2
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return {"pass": 0, "fail": 1, "blocked": 2}[result["verdict"]]
    if args.command == "look":
        from vqs.look import look

        try:
            result = look(args.report, args.baseline, args.out, args.page)
            print(json.dumps(result, indent=2, ensure_ascii=False))
        except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
            print(f"blocked: {exc}")
            return 2
        return int(result["verdict"] != "pass")
    return _mcp()


if __name__ == "__main__":
    raise SystemExit(main())
