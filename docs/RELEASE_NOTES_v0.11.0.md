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

Found by running VQS on new public reports:

- **More reports work:** older and newer PBIR format versions are read. Before, only a fixed list was accepted, so a Power BI update could lock you out. An unknown major version still blocks.
- **Reports made by other tools:** a theme version that is missing or written as text no longer stops `restyle`.
- **New Power BI versions:** when Microsoft has not published the file schemas yet, `restyle` and `set` run all other checks and say which one was skipped. Without a connection the answer is still "not validated".
- **No blame for old theme mistakes:** problems that were already in the report's own theme are listed as a note, not as new errors. Microsoft's validator skips such a theme in the original, so it can show more errors for the copy than for the original.
- **`vqs gate` with older models:** a `model.bim` is compared as a whole file, and other models in the same folder no longer block a report that names its own.
- **Colours:** red target lines on the second axis stay red, a barely tinted page background stays neutral, a "darker = higher" scale keeps its direction when a dark page turns light, and funnel charts no longer get a setting they do not have.
- A path that is too long for Windows is explained in plain words.

Found by looking at public reports in Power BI Desktop, where every file check had passed:

- **Grey instead of dark:** a half see-through page background mixed with Power BI's white margin, so a dark page came out grey with weak text. The margin is now dark too, and `vqs gate` judges text on the page colour a reader really sees.
- **Strips on slicers:** titles and items had their own tint. They now have the colour of the visual.
- **Ragged panels:** on a page where visuals touch each other or the edge and had the same colour as the page, they stay one area.
- **Funnel numbers** are light on dark bars.

## How it was checked

- **220 public reports from 167 GitHub projects**, 16,749 visuals, none used before: restyled in light and dark, checked with Microsoft's validator and `vqs gate --style-only`. 196 pass every step (88 before the fixes above). No crash, no original changed, no validator error added by VQS (10 copies show old mistakes of their own theme), and all 11 edits by `vqs set --apply all` were undone exactly.
- The other 24: 19 are incomplete projects (a missing report, version or model file), 2 keep their model outside the project folder, 2 had paths too long for the test folder, and in 1 `restyle` made text unreadable in light mode; it printed a warning and the gate caught it.
- These were file checks with a local copy of Microsoft's public schemas. For 24 of the reports Microsoft has not published every schema, so that one check was skipped.
- 21 public Microsoft reports went through v0.10.0 and this version. Every light and dark copy passes `vqs gate --style-only`. The results of `xray`, `set`, `learn` and `gate` on the originals are identical; the copies differ by the fixes above.
- Both example reports in all 18 palettes, light and dark: every copy passes `vqs gate --style-only`. In v0.10.0, 27 of 72 did not.
- **Looked at in Power BI Desktop**, original next to light and dark: 6 of the public reports (19 pages), the visible pages of Microsoft's eight sample reports, and two pages of our example. After the fixes no page lost a chart, and titles, values and tables stayed readable. A seventh public report was tried; its original does not open either.

## Limits

- Only 6 of the 220 public reports were looked at in Power BI Desktop: most of them carry no data. A page can pass every file check and still look wrong, so look at your copy.
- The search box of an image or list slicer stays white in dark mode; Power BI has no setting for its colour.
- A report whose model lies outside its project folder is refused.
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
