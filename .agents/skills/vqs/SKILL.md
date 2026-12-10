---
name: vqs
description: Deterministic Power BI quality review, source/model/render evidence, safe repair proposals, candidate-only mutation, independent adjudication and explicit promotion.
---

# VQS: orchestrated quality gate (not a competing report-authoring skill)

**Public workflows:**
- `vqs xray "<report>" [--baseline "<baseline>"]` (or MCP `vqs_xray`): fast read-only whole-report static map (margins, fractional coords, overlaps, cross-page style/gridline differences, semantic color conflicts and multi-color bar observations, `fitToContent` table observations, spacing audit, and baseline `recommended_recapture_pages` including referenced model changes).
- `vqs run --mode review|propose|repair --scope static|desktop|release`: orchestrated end-to-end VQS coordinator workflow.
- `vqs gate "<edited>" --baseline "<baseline>"`: static PR/candidate regression gate.
- `vqs doctor`: checks external tool capabilities without installing anything.

Details: `docs/CLI.md`, `docs/JOURNEY.md`, `docs/ACCEPTANCE_MATRIX.md`.

## Using `vqs xray` alongside visual review

- Inspect rendered Power BI Desktop pages first so visual hierarchy, storytelling, palette meaning, and readability drive your edits. Pair that visual review with `vqs xray` to catch cross-page PBIR inconsistencies across large reports.
- `vqs xray` and `vqs spacing-audit` inspect static PBIR/TMDL metadata only. They cannot see rendered text clipping, aesthetic hierarchy, chart-type fitness, or live DAX values.
- `NO STATIC ALERTS` means no detected static anomalies; it never means a report is well-designed or accepted. Never skip baseline Desktop screenshots or stop improving a report solely because static counts dropped.
- For creative or cross-page visual authoring, edit PBIR using official `powerbi-report-author` schemas rather than forcing broad design changes through VQS's narrow geometry repair solver, then use `vqs xray --baseline` and `vqs gate --baseline` to verify changed pages and regressions.

## Mandatory Microsoft report skill before editing report content

The official `powerbi-report-cli` skill is vendored at `../powerbi-report-cli/SKILL.md`, pinned by `../powerbi-report-cli-upstream.json`. First run `python scripts/report_skill.py --check-cli` in this repo. Any blocked version, missing skill, tampered snapshot or missing CLI **blocks Microsoft-dependent authoring**; reading/measurement can still proceed. Never silently execute new upstream code or install `@latest` during an active repair.

Read the official skill root *and relevant mode references*:
- `planning` for new report requirements (approval barrier before implementation);
- `design` for design contracts and recommendations;
- `authoring` for existing PBIR/PBIP edits, validated visual schemas, formatting, themes, filters and preview;
- `management` only for separately approved Fabric report lifecycle changes.

Use `powerbi-report-author catalog`, `formatting`, `expr`, `theme` and `validate` rather than guessing report JSON property names. For authored content, validation must lead to loaded-current-source preview, affected-page screenshots, and review, not just a green schema exit.

## Division of responsibility

| Layer | Authoritative owner |
| --- | --- |
| Design advice and PBIR metadata | Official Microsoft `powerbi-report-cli` skill / authoring CLI |
| Semantic model inspection, live DAX, same-question regression | Microsoft Modeling MCP |
| Facts, deterministic quality rules, static X-ray, independent review, acceptance | VQS |
| Safe candidate planning and bounded repair | VQS typed preconditioned candidate-only engine |
| Candidate Desktop identity, data/render binding, sealing | VQS coordinator; ONE Desktop lifecycle |
| Promotion and rollback | VQS owner-controlled promotion, never implicit |

Microsoft skill guidance is an authoring reference, not proof of VQS acceptance. Structural validation does not certify data answers, rendered appearance, reviewer independence, or an approvable release.

For **standalone** report authoring outside an active VQS run, follow the official authoring reference and its `powerbi-report-author` preview path. For **VQS-owned** disposable candidate runs, do NOT independently open/reload/capture through a second preview controller: VQS currently owns the isolated Bridge open -> PID/path/source lease -> reload -> screenshot lifecycle. The unified preview-port replacement is tracked in issue #32; until independently verified, preserve the safe single-host route rather than claiming the two tools are interchangeable.

## Safety and acceptance

- Source facts before pixel loops: `vqs xray` / `vqs measure` / `vqs cycles` / `vqs check` as appropriate. One-command `vqs run` is preferred for sealed coordinator runs.
- Default to review/read-only, proposal/no source write, or isolated candidate repair. Never write the original or a model in a report-only repair; never use `pbir.tools` or arbitrary TMDL fallback.
- Preserve page filters, interactions, units, roles, categories and meaningful design unless an authorized plan explicitly changes them. Exact source preconditions, typed operations, sealed diffs and model SHA must hold.
- Model facts/answers use Modeling MCP. Unsupported non-empty filter/period/RLS scopes stay **BLOCKED** until implemented.
- Before/after screenshots must belong to the exact candidate report, Desktop PID, source digest, page and data context. Render identity does not establish pixel-to-PBIR coordinate calibration.
- User-owned Desktop instances with unsaved work are never driven. A VQS-owned disposable instance has a separately evidenced ownership/save-state policy.
- After structural validation, independently review each affected page and neighboring visuals, answer regression if configured, and record fixed/remaining/new findings. The fixer cannot self-approve.
- No silent publish, release, merged PR or owner promotion; no report acceptance from a successful repair stage or a `no_static_alerts` X-ray. Missing trusted reviewer authority keeps release **BLOCKED**.
- Keep renders, raw evidence, model caches, customer files, tokens and temporary run data out of public Git commits.

Compatibility/skill freshness issue: https://github.com/analienx/visual-quality-system/issues/32
Core live usability acceptance: https://github.com/analienx/visual-quality-system/issues/22
