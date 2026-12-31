# Visual Quality System (VQS): your company colours in every Power BI report, checked

**New brand, and fifty reports to change? One command makes a checked copy of each one**, light or dark, and names the few you should look at. Texts stay readable, warning colours stay recognisable, and VQS shows that no field, filter or formula changed. It works on ordinary `.pbix` files and Power BI projects (PBIP), for people and for AI agents. It also finds what readers may misunderstand, such as a page that shows only 2014 without saying so.<br>
**[Open VQS in your browser](https://analienx.github.io/visual-quality-system/):** nothing to install, nothing is uploaded.

[![CI](https://github.com/analienx/visual-quality-system/actions/workflows/ci.yml/badge.svg)](https://github.com/analienx/visual-quality-system/actions/workflows/ci.yml) [![PyPI](https://img.shields.io/pypi/v/visual-quality-system)](https://pypi.org/project/visual-quality-system/) [![Latest Release](https://img.shields.io/github/v/release/analienx/visual-quality-system?label=release)](https://github.com/analienx/visual-quality-system/releases/latest) [![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB)](pyproject.toml) [![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-18977A)](LICENSE)

**Start here:** [What do you want to do?](#what-do-you-want-to-do) · [Quickstart](#quickstart) · [Test results](#tested-on-260-public-reports) · [How it works](#how-vqs-works) · [Documentation](#documentation)<br>**Direct links:** [PyPI v0.16.0](https://pypi.org/project/visual-quality-system/) · [Download v0.16.0](https://github.com/analienx/visual-quality-system/releases/latest) · [User guide](docs/USER_GUIDE.md) · [AI agent setup](docs/AI_AGENT_QUICKSTART.md) · [Release notes](docs/RELEASE_NOTES_v0.16.0.md) · [Issues](https://github.com/analienx/visual-quality-system/issues)

[![Visual Quality System (VQS) Power BI Desktop report with Organic Dark theme](docs/images/adaptive-showcase/organic-palette-dark/executive-overview.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette)

## What do you want to do?

| Goal | Command |
| :--- | :--- |
| New company colours for a folder of reports | `vqs fleet REPORTS --brand "#0B5FFF,#FF7A00"` ([step by step](docs/USER_GUIDE.md#5-give-all-your-reports-the-new-company-colours)) |
| Brand colours, a palette or dark mode for one report | `vqs restyle Sales.pbix --brand "#0B5FFF" --mode dark` |
| The look of your best report | `vqs restyle Sales.pbip --style Best.pbip`, or `vqs fleet REPORTS --style Best.pbip` |
| Find what readers may misunderstand | `vqs check Sales.pbix`; with `--ask` it prints a short question for any AI, for cents |
| Find and fix differences between pages | `vqs xray Sales.pbip`, then `vqs set COPY --apply all` |
| See pages before and after (Windows, Power BI Desktop) | `vqs look COPY --baseline Sales.pbip` |
| Check that a change did no harm, also in pull requests | `vqs gate COPY --baseline Sales.pbip` |
| Teach your AI agent all of this | `vqs agents-md FOLDER`, or connect the MCP server `vqs-mcp` |

## Quickstart
In the browser you need nothing. For the command line you need Python 3.11+ and Node.js:

```bash
python -m pip install visual-quality-system   # or visual_quality_system-0.16.0-py3-none-any.whl from the release page
npm install --global @microsoft/powerbi-report-authoring-cli@0.5.0
vqs check "Sales.pbix"                                              # what readers may misunderstand
vqs restyle "Sales.pbix" --palette petrol-gold --out "C:/Work/new"  # a new, validated .pbix with its data
```

**With an AI agent:** run `vqs agents-md` once in the report's folder, then ask in plain words: *"What would people misunderstand in Sales.pbix?"* or *"Put it in dark mode with our brand colours. Only styling may change."* [Setup and more prompts](docs/AI_AGENT_QUICKSTART.md)

## Tested on 260 public reports

| The same 237 reports, 23,333 visuals, without AI | Only the theme switched | With VQS |
| :--- | :--- | :--- |
| New brand colours: reports that became harder to read | 20 | **0** |
| Dark mode: reports that became harder to read | 109 | **0** |
| Dark mode: every page dark, no bright visual, no unreadable text | 99 | **232** |

No crash, no original changed, no new error in Microsoft's validator, and **0 regressions** vs `v0.15.0` across 520 SHA-256 stamped receipts (`232` vs `226` clean, `2` vs `9` light visuals left, `4` vs `7` unreadable dark). On **100 other unseen reports** tested in `v0.15.0` (96 measurable), the first run had **0** harder to read in dark mode (`94` clean) and `2` in light colours (`0` after fixes). Multiple independent reviews caught and verified P1/P2 fixes across `v0.15.0` and `v0.16.0`; in a 3-arm AI review benchmark on `muse-ember-1.1 xhigh` (20 reused reports, blind Gemini judges), **`v0.16.0` beat no-VQS clearly** (`129` vs `106` serious, `5.3%` vs `16.8%` wrong, `−26.2%` calls) and cut calls **`−16.1%`** vs `v0.15.0` with similar quality. [All results, caveats, and review trail](docs/RELEASE_NOTES_v0.16.0.md) · [Full test results](docs/TEST_RESULTS.md).<br>**Large reports:** 150 pages with 1,620 visuals take about 2.5 minutes, and an AI agent reads about 4,300 tokens instead of 2.9 million. [How to work with them](docs/USER_GUIDE.md#large-reports).

## How VQS works
`Copy` -> `Restyle or fix` -> `Check with Microsoft's validator and vqs gate` -> `Look at the pages` -> `You decide`<br>
`vqs restyle` writes a copy, so the original stays as it is until you replace it yourself. Missing evidence is reported, not treated as a pass. VQS does not judge taste, does not move visuals and does not approve reports. [Capabilities and limits](docs/CAPABILITIES.md) · [Guard pull requests](docs/OWNER_DECISIONS_AND_PR_GATE.md).<br>
**New in v0.16.0:** fail-closed Desktop UIA visual error checks, layered-transparency contrast repair (`232/237` dark clean), stricter path redaction, lossless 60k `--ask` truncation, and fewer AI review calls (`−16.1%` vs `v0.15.0`). [Detailed release notes](docs/RELEASE_NOTES_v0.16.0.md).

## Real Power BI showcase
**Organic Palette:** real Power BI Desktop captures of a separate fictional Contoso theme candidate (historical source digest; see [provenance](docs/images/adaptive-showcase/PROVENANCE.json)). [Contoso PBIP](examples/contoso-retail-verified/Contoso%20Retail.pbip) · [Five-page Contoso report](docs/VERIFIED_CONTOSO_SHOWCASE.md) · [All 14 Light/Dark themes](docs/REAL_THEME_SHOWCASE.md)

| Light | Dark |
| :---: | :---: |
| [![VQS Organic Light Power BI Executive Overview](docs/images/adaptive-showcase/organic-palette-light/executive-overview.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) | [![VQS Organic Dark Power BI Executive Overview](docs/images/adaptive-showcase/organic-palette-dark/executive-overview.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) |
| [![VQS Organic Light Power BI Products and Brands](docs/images/adaptive-showcase/organic-palette-light/products-and-brands.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) | [![VQS Organic Dark Power BI Products and Brands](docs/images/adaptive-showcase/organic-palette-dark/products-and-brands.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) |

## Documentation
| Goal | Guides |
| :--- | :--- |
| **Do it yourself** | [User guide](docs/USER_GUIDE.md) · [Every command](docs/CLI.md) · [Guard pull requests](docs/OWNER_DECISIONS_AND_PR_GATE.md) · [Example CI workflow](examples/ci/powerbi-quality.yml) · [Theme gallery](docs/REAL_THEME_SHOWCASE.md) |
| **Use an AI agent** | [Agent setup and prompts](docs/AI_AGENT_QUICKSTART.md) · [Agent skill](vqs/agent_skill/SKILL.md) · [Architecture](docs/ARCHITECTURE.md) |
| **Releases and roadmap** | [All releases](docs/RELEASES.md) · [Roadmap](roadmap/README.md) · [All docs](docs/README.md) |
