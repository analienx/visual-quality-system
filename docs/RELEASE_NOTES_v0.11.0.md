# VQS v0.11.0: only what proved useful

VQS now does two things: it gives Power BI reports a new look, and it checks whether a change did harm. About two thirds of the code is gone.

## What stays

| For | Commands |
|---|---|
| A new look | `restyle`, `fleet`, `learn`, `theme` |
| Checking a change | `gate`, `look`, `reader` |
| Overview and exact edits | `xray`, `set` |
| Setup | `agents-md`, `mcp`, `doctor` |

## What is removed

`fix`, `run`, `design`, `triage`, `premium`, `review`, `inspect`, `check`, `measure`, `cycles`, `propose`, `repair`, `verify`, `verify-runtime`, `promote`, `run-status`, `decisions`, `visual-qa`, `spacing-audit`, `compare-renders`, `compare-authoring`, `evidence-report`, `capture`, `plan-capture`, `prepare-preview`, `bundle`, `review-images`, `request-review`, `adjudicate-bundle`, `regions`, `assurance`, `validate-plan`, `inventory` and `status`, their MCP tools, the setting `VQS_MCP_TOOLS`, the Python modules behind them and the Word checks.

We have no evidence that they made reports better, and they made VQS hard to use. If you need one of them, stay on [v0.10.0](https://github.com/analienx/visual-quality-system/releases/tag/v0.10.0). **If a script or a pipeline calls one of these commands, it stops working with this version.** `vqs gate` and the GitHub Action work as before.

## What is fixed

- **Map scales in dark mode:** on a page that says "darker = higher", eight of the built-in dark palettes made both ends of the scale nearly equal.
- **False alarms in `vqs gate`:** `--style-only` failed on 11 of 21 Microsoft reports after a normal switch between light and dark. It also took a gold ramp for two colours, and a dark navy card for a strong colour.

## How it was checked

- 21 public Microsoft reports went through v0.10.0 and this version: 315 outputs, 293 identical, including every restyled report. The other 22 are the corrected `--style-only` answers and their notes.
- Both example reports in all 18 palettes, light and dark: every copy passes `vqs gate --style-only`. In v0.10.0, 27 of 72 did not.
- In Power BI Desktop: one page only, the example's map page in the dark `petrol-gold` palette. The highest country is the darkest again. The other checks read files.

## Limits

- On a dark page the pale, low countries of a "darker = higher" map catch the eye first. That is true but easy to misread; consider rewording the title.
- `vqs gate` decides by the theme's background whether a page went dark. A page with its own dark background on a light theme can hide a reversed scale from `--style-only`; it is still listed as a note.
- Colours that a measure returns cannot be adapted; those visuals are listed as `CHECK in Desktop`.
- Labels inside bars, columns and treemaps are not judged. Some are dim in dark mode.
- Azure Maps visuals, drillthrough pages and tooltip pages were never rendered.
- The author, a Claude model, is the only reviewer. No independent verifier reviewed this release; the owner accepted the author's review alone. Look at the copy in Power BI Desktop before you use it.

## Install

```console
python -m pip install ./visual_quality_system-0.11.0-py3-none-any.whl
npm install --global @microsoft/powerbi-report-authoring-cli@0.5.0
```
