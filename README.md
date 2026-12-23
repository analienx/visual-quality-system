# Visual Quality System (VQS): restyle, check and guard Power BI reports

**One command gives a whole Power BI report a consistent look, and checks that nothing was harmed.** VQS works on Power BI projects (PBIP, with PBIR report files and TMDL models) on your own machine, without AI and with the same result every time. Use it by hand, in CI, or let your AI agent use it. The larger the report, the more it saves.

[![CI](https://github.com/analienx/visual-quality-system/actions/workflows/ci.yml/badge.svg)](https://github.com/analienx/visual-quality-system/actions/workflows/ci.yml) [![Latest Release](https://img.shields.io/github/v/release/analienx/visual-quality-system?label=release)](https://github.com/analienx/visual-quality-system/releases/latest) [![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB)](pyproject.toml) [![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-18977A)](LICENSE)

**Start here:** [What do you want to do?](#what-do-you-want-to-do) · [Quickstart](#quickstart) · [Large reports](#built-for-large-reports) · [How it works](#how-vqs-works) · [Documentation](#documentation)<br>
**Direct links:** [Download v0.9.2](https://github.com/analienx/visual-quality-system/releases/latest) · [User guide](docs/USER_GUIDE.md) · [AI agent setup](docs/AI_AGENT_QUICKSTART.md) · [Release notes](docs/RELEASE_NOTES_v0.9.2.md) · [Issues](https://github.com/analienx/visual-quality-system/issues)

[![Visual Quality System (VQS) Power BI Desktop report with Organic Dark theme](docs/images/adaptive-showcase/organic-palette-dark/executive-overview.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette)

## What do you want to do?

| Goal | Command |
| :--- | :--- |
| Brand colours, a palette or dark mode for the whole report | `vqs restyle Sales.pbip --brand "#0B5FFF" --mode dark` |
| Make it look like your best report | `vqs restyle Sales.pbip --style Best.pbip` |
| The same look for a folder of reports | `vqs fleet REPORTS --style Best.pbip` |
| Find and fix differences between pages | `vqs xray Sales.pbip`, then `vqs set COPY --apply all` |
| See pages before and after (Windows, Power BI Desktop) | `vqs look COPY --baseline Sales.pbip` |
| Check that a change did no harm, also in pull requests | `vqs gate COPY --baseline Sales.pbip` |
| Teach your AI agent all of this | `vqs agents-md FOLDER`, or connect the MCP server `vqs-mcp` |

## Quickstart

You need Python 3.11+, Node.js and a report saved as a Power BI project. [Download v0.9.2 and verify its SHA-256 checksum](https://github.com/analienx/visual-quality-system/releases/latest), then:

```bash
python -m pip install ./visual_quality_system-0.9.2-py3-none-any.whl
npm install --global @microsoft/powerbi-report-authoring-cli@0.5.0
vqs restyle "Sales.pbip" --gallery                               # your own layout in every palette, to choose from
vqs restyle "Sales.pbip" --palette petrol-gold --out "C:/Work/new"  # a themed, validated copy
```

**With an AI agent:** run `vqs agents-md` once in the report's folder, then ask in plain words: *"Put Sales.pbip in dark mode with our brand colours and make the pages consistent. Only styling may change."* [Setup and more prompts](docs/AI_AGENT_QUICKSTART.md)

## Built for large reports

Restyling, fixing and checking a **150-page report with 1,620 visuals** takes about 2.5 minutes, and an AI agent reads about 4,300 tokens instead of 2.9 million tokens of page files. The same input always gives the same report. Measured on copies of our example's pages, without rendering: [numbers and how to work with large reports](docs/USER_GUIDE.md#large-reports).

## How VQS works

`Copy` -> `Restyle or fix` -> `Check with Microsoft's validator and vqs gate` -> `Look at the pages` -> `You decide`

VQS edits a separate candidate copy, and the original stays untouched unless the owner explicitly adopts a candidate. Missing evidence is reported, not treated as a pass. VQS does not judge taste, does not move visuals and does not approve reports. [Capabilities and limits](docs/CAPABILITIES.md) · [Adoption guide](docs/OWNER_DECISIONS_AND_PR_GATE.md) · Advanced: [`vqs design`, sealed repair and evidence](docs/ADVANCED_WORKFLOWS.md).<br>
**New in v0.9.2:** validation problems beyond Microsoft's first 50 are found too, and `vqs set` writes nothing when the validator is offline.

## Real Power BI showcase

**Organic Palette:** real Power BI Desktop captures of a separate fictional Contoso theme candidate (historical source digest; see [provenance](docs/images/adaptive-showcase/PROVENANCE.json)).

| Light | Dark |
| :---: | :---: |
| [![VQS Organic Light Power BI Executive Overview](docs/images/adaptive-showcase/organic-palette-light/executive-overview.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) | [![VQS Organic Dark Power BI Executive Overview](docs/images/adaptive-showcase/organic-palette-dark/executive-overview.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) |
| [![VQS Organic Light Power BI Products and Brands](docs/images/adaptive-showcase/organic-palette-light/products-and-brands.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) | [![VQS Organic Dark Power BI Products and Brands](docs/images/adaptive-showcase/organic-palette-dark/products-and-brands.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) |

[Contoso PBIP](examples/contoso-retail-verified/Contoso%20Retail.pbip) · [Five-page Contoso report](docs/VERIFIED_CONTOSO_SHOWCASE.md) · [All 14 Light/Dark themes](docs/REAL_THEME_SHOWCASE.md)

## Documentation

| Goal | Guides |
| :--- | :--- |
| **Do it yourself** | [User guide](docs/USER_GUIDE.md) · [Every command](docs/CLI.md) · [Guard pull requests](docs/OWNER_DECISIONS_AND_PR_GATE.md) · [Example CI workflow](examples/ci/powerbi-quality.yml) · [Theme gallery](docs/REAL_THEME_SHOWCASE.md) |
| **Use an AI agent** | [Agent setup and prompts](docs/AI_AGENT_QUICKSTART.md) · [Agent skill](vqs/agent_skill/SKILL.md) · [Auto-fix architecture](docs/AGENT_AUTOFIX_ARCHITECTURE.md) |
| **Releases and roadmap** | [All releases](docs/RELEASES.md) · [Roadmap](roadmap/README.md) · [All docs](docs/README.md) |
