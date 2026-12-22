# VQS v0.8.0: restyle a report in one command

**Published 22 December 2026.**

```bash
vqs restyle "Sales.pbip" --gallery                          # HTML page: your layout sketched in every palette
vqs restyle "Sales.pbip" --palette petrol-gold --mode dark  # themed copy; the original is never changed
vqs restyle "Sales.pbip" --brand "#0B5FFF,#FF7A00"          # the same, from 1-3 of your brand colours
```

## What is new

- **`vqs restyle`** writes a themed copy, runs Microsoft's validator on the original and the copy, and prints which `.pbip` to open, how many colours changed and which it left alone. Theming used to need four options and an output folder, and its result was not checked against Microsoft's validator.
- **Brand colours:** `--brand` turns 1-3 colours into a full light or dark palette. A brand colour stays exact unless it would be hard to see on the background; every adjustment is printed.
- **Status colours keep their meaning:** a KPI value that stands out in red, amber or green, and text colours in conditional rules, keep their hue in a shade that is readable on the new background. Each change is printed.
- **Gallery:** `--gallery` sketches your own page layout in every palette. It uses placeholder shapes, not your data, and is not a Power BI render.
- **Shorter help:** `vqs --help` starts with the few main commands. Every existing command still works.

## Fixed

- **Theming was refused for no reason.** Adding a first colour to a visual without formatting was mistaken for a selector change.
- **Theming could write an invalid report.** If a report had no custom theme, the copy lacked a field Microsoft requires, while VQS reported a pass. **If you themed such a report with v0.7.1 or earlier, theme it again.** A report that names no theme version is now refused with instructions.

## Results on 14 public PBIR reports

| | v0.7.1 | v0.8.0 |
|---|---|---|
| Themed with no new Microsoft validation errors | 4 | 12 |

The other two are refused with the reason: one uses the old 1.1.0 report schema, one names no theme version. For one of the 12, `vqs restyle` itself says "not validated", because one of Microsoft's messages is longer than VQS accepts; a direct run of Microsoft's validator found no new errors.

## Tried with an AI agent

Two Claude Sonnet agents (medium effort) got the same request on the fictional Contoso report: dark mode, two brand colours, change nothing else. One had VQS, the other only short PBIR editing notes. One run each.

| | Without VQS | With VQS |
|---|---|---|
| Tokens | 65,765 | 60,150 |
| Time | 62 s | 74 s |
| New Microsoft validation errors | 0 | 0 |

**This is a tie: VQS did not make the agent meaningfully cheaper or faster.** Rendered in Power BI Desktop, both results looked good. The agent without VQS kept status colours that VQS lost; that is what led to the status-colour fix above, made after the trial. What VQS adds is the same checked result without an AI agent, in one command.

## Limits

- **Not checked by eye on those reports.** Only the fictional Contoso report was rendered in Power BI Desktop, with one brand palette in dark mode; the [theme gallery](REAL_THEME_SHOWCASE.md) has older captures of the packaged palettes. Open every themed copy in Desktop before using it.
- **Some colours stay as they were:** gradient rules, fixed colours on single data points and settings VQS cannot classify safely. Cell-background rules that clash are listed as `CHECK in Desktop`.
- Graphite Mint, Warm Basalt and Slate Lavender have no light version; VQS says so and uses Executive Blue.
- **Review:** the owner accepted the author's own review (Claude) for this release. **No independent verifier has reviewed it**, and there is no report-level G2/G4/G6 acceptance.
- [#226](https://github.com/analienx/visual-quality-system/issues/226) is still open.

## Install

```bash
python -m pip install ./visual_quality_system-0.8.0-py3-none-any.whl
npm install --global @microsoft/powerbi-report-authoring-cli@0.5.0
vqs --version
```
