# VQS v0.6.0: Whole-report PBIR X-Ray and lower-noise spacing diagnostics

**Release candidate prepared 10 December 2026.**

VQS v0.6.0 adds a fast, read-only whole-report PBIR diagnostic map (`vqs xray` and `vqs_xray`), narrows high-noise `spacing-audit` false positives on real Power BI layouts, and updates the bundled agent skill guidance so AI agents pair deterministic metadata mapping with independent visual design judgment. Existing CLI and MCP entry points remain available.

<a id="what-is-new"></a>

## What is new

- **Whole-report PBIR X-Ray (`vqs xray` / `vqs_xray`, 13th MCP tool):** returns a single read-only Markdown or JSON map across all pages covering page margins, fractional positions, overlaps, cross-page style/gridline drift, semantic color conflicts and multi-color bar observations, `fitToContent` table width observations, and spacing findings.
- **Model-aware baseline diffing (`vqs xray --baseline`):** compares both PBIR report files and linked local TMDL semantic model files, recommends exact pages to recapture (including full recapture on TMDL-only changes such as measure format edits), and fails closed (`blocked`, exit `2`) on missing baselines, malformed positions, or broken model links.
- **Lower-noise spacing diagnostics (`vqs spacing-audit`):** isolates `multiRowCard` from single-value KPI `card` peers, exempts dropdown slicers (`mode == Dropdown`) from default un-policied zero-padding alerts, and exempts tightly abutting (`0..4 px`) stacked header textboxes from vertical gutter alerts.
- **Clear static boundaries (`SKILL.md`):** documents that `vqs xray` inspects PBIR/TMDL metadata only and cannot see rendered text truncation, axis scale distortion, redundant callout labels, or live DAX values; `NO STATIC ALERTS` never implies a report is well-designed or accepted.

## Install

Download the wheel and verify the attached `SHA256SUMS`:

```bash
python -m pip install ./visual_quality_system-0.6.0-py3-none-any.whl
vqs --version
vqs xray "path/to/Sales.pbip"
```

For candidate authoring, install the pinned Microsoft authoring CLI (`@microsoft/powerbi-report-authoring-cli@0.5.0`) as described in the [agent quickstart](AI_AGENT_QUICKSTART.md). Never modify or adopt the original report without explicit owner authorization.

## Verification

- Integrated [PR #222](https://github.com/analienx/visual-quality-system/pull/222), merge commit [`f296363`](https://github.com/analienx/visual-quality-system/commit/f296363).
- Hosted CI: 14/14 jobs passed across cross-platform CI, clean installed-wheel E2E (13 MCP tools), Microsoft authoring CLI probe, and R6 oracle evidence.
- Cross-family independent review ([Claude review #6283009601](https://github.com/analienx/visual-quality-system/pull/222#pullrequestreview-6283009601)): verified all four must-fix findings, follow-up hardening, and preserved safety rules; review posted as `COMMENT` (same repository owner account).

<a id="limits--read-this-before-relying-on-the-release"></a>

## Limits: read this before relying on the release

No G2, G4, or G6 report-level acceptance, full-report equivalence, rendered pixel certification, or production report promotion is claimed. `vqs xray` is a static PBIR/TMDL diagnostic tool: it cannot observe rendered text clipping, chart axis readability, visual hierarchy, or live DAX query values. Drillthrough and hidden pages remain included in cross-page comparisons, and theme color-slot mapping is static metadata rather than rendered Desktop verification. Word/DOCX certification remains separate.
