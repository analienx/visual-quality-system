---
name: vqs
description: Work in the VQS repository, or use VQS on Power BI reports (restyle, brand colours, dark mode, polish, look like another report, compare before and after, gate a pull request). Points to the user skill and adds the rules for changing VQS.
---

# VQS in this repository

**To use VQS on a report, read [`vqs/agent_skill/SKILL.md`](../../../vqs/agent_skill/SKILL.md) first.** It is the skill that ships with the package and that `vqs agents-md FOLDER` installs for Claude Code and Codex: which command for which request, the order of steps, how to read results, what to look for in the pictures. Do not run `vqs agents-md` on this repository itself.

The rest of this file adds the rules for changing VQS. Commands: `docs/CLI.md`. Gates: `docs/ACCEPTANCE_MATRIX.md`.

## Using `vqs xray` alongside visual review

- Inspect rendered Power BI Desktop pages first so visual hierarchy, storytelling, palette meaning, and readability drive your edits. Pair that visual review with `vqs xray` to catch cross-page PBIR inconsistencies across large reports.
- `vqs xray` inspects static PBIR/TMDL metadata only. It cannot see rendered text clipping, aesthetic hierarchy, chart-type fitness, or live DAX values.
- `NO STATIC ALERTS` means no detected static anomalies; it never means a report is well-designed or accepted. Never skip baseline Desktop screenshots or stop improving a report solely because static counts dropped.
- For creative or cross-page visual authoring, edit PBIR using official `powerbi-report-author` schemas then use `vqs xray --baseline` and `vqs gate --baseline` to verify changed pages and regressions.

## Mandatory Microsoft report skill before editing report content

The official `powerbi-report-cli` skill is vendored at `../powerbi-report-cli/SKILL.md`, pinned by `../powerbi-report-cli-upstream.json`. First run `python scripts/report_skill.py --check-cli` in this repo. Any blocked version, missing skill, tampered snapshot or missing CLI **blocks Microsoft-dependent authoring**; reading/measurement can still proceed. Never silently execute new upstream code or install `@latest` during an active repair.

Read the official skill root *and relevant mode references*:
- `planning` for new report requirements (approval barrier before implementation);
- `design` for design contracts and recommendations;
- `authoring` for existing PBIR/PBIP edits, validated visual schemas, formatting, themes, filters and preview;
- `management` only for separately approved Fabric report lifecycle changes.

Use `powerbi-report-author catalog`, `formatting`, `expr`, `theme` and `validate` rather than guessing report JSON property names. For authored content, validation must lead to loaded-current-source preview, affected-page screenshots, and review, not just a green schema exit.

## Division of responsibility

| Layer | Owner |
| --- | --- |
| Design advice and PBIR metadata | Microsoft's `powerbi-report-cli` skill and authoring CLI |
| New look, consistency, checking a change | VQS |
| How a page looks | a person or an agent that opens the pictures |
| Replacing an original report, publishing, merging | the owner |

Structural validation does not certify data answers or appearance.

## Safety

- Never write the original report or a model. Work on a copy.
- Keep filters, interactions, units, roles, categories and meaningful design unless the task changes them.
- Never drive a Power BI Desktop window you did not open.
- Look at each affected page and its neighbours after an edit. The author never approves its own work.
- No publishing, merging or replacing without the owner's request. `no_static_alerts` is not an acceptance.
- Keep pictures, evidence, model caches, customer files, tokens and temporary data out of public Git commits.
