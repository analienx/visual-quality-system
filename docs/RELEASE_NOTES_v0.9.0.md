# VQS v0.9.0: see it, copy it, scale it, prove it

**Published 22 December 2026.** New commands for people and AI agents that change how Power BI reports look, and a correction to `vqs restyle` from [v0.8.0](RELEASE_NOTES_v0.8.0.md).

## New

| Command | What it does |
|---|---|
| `vqs restyle R --style BEST` | Makes R look like the report BEST. `vqs learn BEST` saves that look as a reusable house-style file |
| `vqs fleet FOLDER` | Restyles every report in a folder into checked copies and lists only the exceptions |
| `vqs look COPY --baseline ORIGINAL` | Pictures of the changed pages from Power BI Desktop, before and after (Windows) |
| `vqs reader FOLDER` | Fresh small models answer the same questions on both versions; VQS reports changed answers |
| `vqs gate` | Now also fails when a change loses a warning colour, makes it unreadable or contradicts the page's text. `--style-only` and `--style` are new |

**A skill for AI agents.** `vqs agents-md FOLDER` writes the short guide to `AGENTS.md` and installs a skill for Claude Code (`.claude/skills/vqs`) and Codex (`.agents/skills/vqs`). It maps requests such as "dark mode" or "polish this" to the shortest route and says how to check the result. To have it in every project, copy that folder to your user skills folder.

**Fewer MCP tools.** The server now lists six tools instead of thirteen: `vqs_xray`, `vqs_set`, `vqs_restyle`, `vqs_fleet`, `vqs_gate` and `vqs_look`, plus a short guide when an agent connects. The repair and evidence tools still work by name. If your client needs them in the list, set `VQS_MCP_TOOLS=all` in the server configuration.

**`vqs gate` can fail pull requests that passed before.** Accept a deliberate change with the `decision_id` shown on the finding.

## Fixed

- **A map could say the opposite of its colours.** Dark mode reversed the colour scale, so a map titled "darker = higher" showed the best country lightest. If a page says darker or lighter, the scale now keeps its direction. Any other reversed scale is reported as `CHECK in Desktop`.
- **The automatic gridline fix of `vqs set` could make lines harsher.** It copied "solid" without the usual transparency; it now copies the whole gridline look.
- **Subtitles lost their hierarchy** and **coloured target lines turned grey.** Both now keep their role.

**If you made a dark copy with v0.8.0 or earlier and it has a map or a chart coloured by value, check it or restyle the original again.**

## What was tested

- **House style:** 7 of 14 public reports have a style of their own to learn; the other 7 are refused with a reason. Those 7 and the Contoso example each pass the style check against their own style and are flagged against every other one. The style of a public HR report was applied to the fictional Contoso report (311 colours, none left), and two pages were inspected in Power BI Desktop.
- **Fleet:** 14 public reports in 47 seconds: 7 done, 5 worth a look, 2 refused with a reason. These copies were not opened in Desktop.
- **Look:** five Contoso pages before and after in about 2 minutes, on Power BI Desktop 2.159.
- **Meaning check:** finds all 5 known faults in a faulty Contoso copy; no false alarm on 36 restyled copies of the public reports, which VQS made itself.
- **Reader test:** 9 blind Claude Haiku readers, 3 per version of Contoso, 19 questions written by VQS. Original and fixed copy: identical answers. Faulty copy: exactly the 3 faulty answers changed, for all 3 readers. This is one report, and its faults were known when the question types were chosen.
- **An agent using it cold:** one Claude Sonnet run (medium effort) was asked to make Contoso look like the HR report. With only the `vqs agents-md` guide it needed three VQS commands (restyle, gate, look), 60,363 tokens and 3.5 minutes. The original stayed byte-identical. There was no comparison run without VQS.
- **An agent with only the new skill:** a second Sonnet run got a loose request ("dark mode, our brand colours, make the pages consistent"). It chose the right route (restyle, xray, set, gate, look) and kept the original untouched. By looking at the pictures it found the gridline fault above, which no test had caught, so it was fixed before this release.
- **Do agents choose it themselves?** Two fresh Claude Code sessions (Sonnet, medium effort) got a normal request that did not mention VQS. One had the skill installed, one only the MCP server. Both picked VQS as their first step and used the same five tools (xray, restyle, set, gate, look), in under 3 minutes and for $0.21 and $0.14 at API prices. Both kept the original untouched and passed the gate. Each opened only 2 or 3 of the 5 pictures, so the skill now asks for every page. One run each; not tested with other models, and no comparison run without VQS.

## Limits

- Only Contoso was rendered. Rendering needs Windows, Power BI Desktop and loaded data.
- A house style covers colours and theme fonts, not sizes, borders, corners or layout.
- "Darker" and "lighter" are recognised in English only. Colours that come from a theme or a measure are not checked for meaning.
- The reader test asks about cards, bars, slices, maps and red table figures, not about every visual. VQS never calls a model itself.
- **Review:** the owner accepted the author's own review (Claude) for this release. **No independent verifier has reviewed it**, and there is no report-level G2/G4/G6 acceptance.
- [#226](https://github.com/analienx/visual-quality-system/issues/226) is still open.

## Install

```bash
python -m pip install ./visual_quality_system-0.9.0-py3-none-any.whl
npm install --global @microsoft/powerbi-report-authoring-cli@0.5.0
vqs --version
```
