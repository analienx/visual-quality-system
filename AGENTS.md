# VQS for agents

VQS gives Power BI reports (`.pbix`, or `.pbip` with PBIR files) a new look, finds what readers may misunderstand and checks whether a change did harm. A `.pbix` in gives a new `.pbix` out; only `set` and `theme` need a `.pbip`.

## Commands

| Task | Command |
|---|---|
| Brand colours, palette or dark mode for a whole report | `vqs restyle REPORT --brand "#0B5FFF,#FF7A00" --mode dark --out COPY` or `--palette NAME` |
| Look like another report | `vqs restyle REPORT --style BEST --out COPY` |
| Compare palettes first | `vqs restyle REPORT --gallery` |
| New company colours for every report in a folder | `vqs fleet FOLDER --brand "#0B5FFF,#FF7A00"` or `--style BEST` |
| Save a report's look for reuse | `vqs learn BEST --out style.json` |
| Palette work step by step | `vqs theme inspect`, `preview`, `apply`, `audit` |
| What may readers misunderstand | `vqs check REPORT --ask`, then answer the question it prints; `vqs check REPORT` gives the certain rule hits only |
| Overview of a report and what is inconsistent | `vqs xray REPORT --brief` |
| Exact formatting edits, with undo | `vqs set COPY --apply all --dry-run`, or `vqs set COPY "VISUAL object.property=value"` |
| Did a change do harm | `vqs gate COPY --baseline REPORT --style-only`, short answer with `--format text` |
| Pictures before and after (Windows, Power BI Desktop) | `vqs look COPY --baseline REPORT` |
| Do readers still read the same | `vqs reader FOLDER`, with the folder from `look` |
| Set up agents, tools check | `vqs agents-md FOLDER`, `vqs mcp`, `vqs doctor` |

## How to use them

1. Work on a copy. `restyle` and `fleet` write one; `set` edits the report you name.
2. `restyle` first, then `set` on the copy.
3. `gate` against the untouched original. Leave out `--style-only` only if data or visuals were meant to change.
4. `look`, and open the picture of every changed page. Files do not show what a reader sees.
5. Report what changed, every `CHECK` line and what nobody has looked at.

Exit codes: `0` fine, `1` needs attention, `2` could not be checked. `2` is never a pass.

Details: [agent skill](vqs/agent_skill/SKILL.md) · [every option](docs/CLI.md) · [setup and prompts](docs/AI_AGENT_QUICKSTART.md)

## Ask the owner first

- Replacing an original report, accepting a `gate` finding, merging and publishing.
- Sending report pictures or data to an outside service.

## Changing VQS itself

- Work on a branch, never on `main`. Test with `python -m pytest` and `python -m ruff check .`; the full suite runs on GitHub. How the code is built: [architecture](docs/ARCHITECTURE.md).
- Never commit customer reports or pictures, credentials, personal paths or `.abf` files. Test with small made-up reports.
- Unreadable, missing or wrongly shaped input must block, never pass and never crash. Add a test that proves it.
- People use the same engine in the browser: `web/` is the page, `vqs/web.py` its Python side, `python scripts/build_web.py SITE` builds it. Nothing may leave that page.
- Text-mode subprocesses set `encoding=`. No runtime dependencies.
- After a change to `restyle` or `gate`, look at real pages with `vqs look`.
- Before editing report content by hand, run `python scripts/report_skill.py --check-cli` and read [Microsoft's report skill](.agents/skills/powerbi-report-cli/SKILL.md). Do not edit that pinned copy.
- An author does not approve their own work: post your review as a comment and say who has reviewed.
