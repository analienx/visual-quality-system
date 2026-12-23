# VQS v0.10.0: restyle that works on real reports

**Update if you use `vqs restyle`, above all with `--mode dark`.** Up to v0.9.2 it could damage real reports: unreadable text, recoloured backgrounds and colour scales that lost their meaning, while the checks passed. We found this by rendering Microsoft's eight public 2026 sample reports in Power BI Desktop.

## What is fixed in `vqs restyle`

- **The report's own theme is kept.** Only colours change. Text sizes and fonts stay, so numbers no longer get cut off in their cards.
- **Text is readable** on what is really behind it: a banner, a panel, a button or a painted cell.
- **White and grey areas stay white and grey areas.** They no longer turn into chart colours.
- **Colours with a meaning stay:** a scale from red to blue, and a red, amber or green set for a named measure.
- **Colour scales keep their shades.** In dark mode both ends of a scale could become the same colour.

## What is new in `vqs gate`

- It fails when text fades below 3:1, when a colour scale loses its colours or its shades, and when a white or grey area turns into a strong colour.
- Two reports that use the same online model can be compared. The result says that the model was not checked.

A pull request that passed before can fail now. `accept` still excuses a deliberate change.

## How it was checked

- **In Power BI Desktop:** the visible report pages of the eight samples, in light and dark, with one pair of brand colours, next to the originals.
- **In the files only:** 13 more Microsoft reports and 11 public ones. None gained an error in Microsoft's validator. It gave no answer for 5 of the 32 reports, and VQS says "not validated" for those.

## Limits

- Colours that a measure returns cannot be adapted. When light becomes dark or the reverse, those visuals are listed as `CHECK in Desktop`.
- Labels inside bars, columns and treemaps are not judged. Some are dim in dark mode.
- Azure Maps visuals, drillthrough pages and tooltip pages were not rendered.
- Restyling a copy a second time turns muted KPI text into full-strength text.
- The author, a Claude model, is the only reviewer. No independent verifier reviewed this release; the owner accepted the author's review alone. Look at the copy in Power BI Desktop before you use it.

## Install

```console
python -m pip install ./visual_quality_system-0.10.0-py3-none-any.whl
npm install --global @microsoft/powerbi-report-authoring-cli@0.5.0
```
