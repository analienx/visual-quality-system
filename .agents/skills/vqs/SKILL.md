---
name: vqs
description: Computational Power BI PBIR design intelligence (fast whole-report X-ray, cross-page style/color/table observations, targeted recapture planning) and deterministic PR/candidate regression gating.
---

# VQS: Computational Power BI Design Intelligence and Regression Gate

VQS is a computational design intelligence and verification layer, **not** a design authority. Use VQS for fast whole-report precision (`<1 s`, `$0`) while **you** (with rendered Power BI Desktop screenshots) own business storytelling, visual hierarchy, and aesthetic judgment.

## Core 4-step workflow for frontier agents

1. **Inspect rendered Desktop pages first + run `vqs xray` in parallel:**
   - Open a disposable copy in Power BI Desktop (`powerbi-desktop open` / `screenshot-all`) and visually inspect the rendered pages **before** planning edits.
   - Run `vqs xray "<report>"` (or MCP `vqs_xray`) to get a single compact whole-report map: page margins, fractional coordinates, visible overlaps, cross-page style/gridline/KPI differences, semantic color conflicts and multi-color bar observations, `fitToContent` table width observations, and low-noise G0 spacing findings.
2. **Respect VQS's static limitations (never anchor on static counts alone):**
   - `vqs xray` and `vqs spacing-audit` inspect static PBIR/TMDL metadata only. They **cannot** see rendered text clipping, visual storytelling hierarchy, chart-type fitness, aesthetic balance, or live DAX values.
   - `NO STATIC ALERTS` means no detected structural anomalies; it **never** means a report is well-designed. Never skip baseline Desktop screenshots because static checks ran, and never stop improving a mediocre report just because static counts dropped.
   - For creative or cross-page visual design work, author PBIR directly using official `powerbi-report-author` schemas rather than forcing edits through VQS's narrow geometry auto-repair solver (`vqs fix` / `vqs repair`).
3. **Author improvements freely and validate structurally:**
   - Keep a read-only baseline copy before editing so you can diff cleanly afterward.
   - Use the pinned Microsoft `powerbi-report-cli` skill (`../powerbi-report-cli/SKILL.md`, checked with `python scripts/report_skill.py --check-cli` inside this repo) and `powerbi-report-author validate` so edits pass Microsoft PBIR schemas with `0` errors.
4. **Targeted Desktop recapture + deterministic regression gate:**
   - Run `vqs xray "<edited>" --baseline "<baseline>"` to get `recommended_recapture_pages` so on multi-page reports you only re-render and visually inspect pages that actually changed (or all pages if global theme/report metadata changed).
   - Run `vqs gate "<edited>" --baseline "<baseline>"` (must introduce `0` new regressions) and check final `vqs xray` for zero unintended overlaps, fractional drift, or color/margin regressions.

## Division of responsibility

| Layer | Best owner |
| --- | --- |
| Visual hierarchy, storytelling, aesthetics, semantic design judgment | Calling agent + rendered Power BI Desktop screenshots |
| Whole-report structural/color/table/drift map and targeted recapture list | VQS (`vqs xray` / MCP `vqs_xray`) |
| PBIR schema authoring, formatting metadata, structural validation | Microsoft `powerbi-report-cli` skill and `powerbi-report-author` |
| Desktop preview, reload, and page screenshots | Microsoft `powerbi-desktop` (or VQS coordinator during a VQS-owned candidate run; never run two controllers on one Desktop PID) |
| Semantic model inspection and live DAX data parity | Microsoft Modeling MCP (`powerbi-modeling-mcp`) |
| PR/CI regression gate, candidate isolation, and explicit promotion | VQS (`vqs gate`, `vqs run`, `vqs promote`) |

## Safety and acceptance rules

- **Candidate-only and explicit promotion:** Never overwrite an original report or semantic model during report-only edits. Promotion (`vqs promote`), merging, or publishing requires explicit owner authorization.
- **No false acceptance:** Neither a `no_static_alerts` `vqs xray`, a green `vqs gate`, nor `powerbi-report-author validate` certifies rendered appearance, live DAX numbers, or G2/G4/G6 release acceptance. The author cannot self-approve.
- **No private data in public Git:** Keep renders, raw evidence, ABF caches, customer files, tokens, and temporary run folders outside public commits.
- **Advanced coordinator workflows:** For sealed multi-stage audit runs, candidate synthesis, or CI SARIF output, see `docs/CLI.md`, `docs/JOURNEY.md`, and `docs/ACCEPTANCE_MATRIX.md`.
