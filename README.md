# Visual Quality System (VQS): Power BI Linter, Visual QA, and Layout Repair

**VQS** (Visual Quality System) is a local **CLI** and **MCP** (Model Context Protocol) server for **Power BI** projects (`PBIP`, `PBIR`, `TMDL`). It audits visual storytelling and layout quality, applies supported fixes to a separate candidate copy, and checks source and optional **Power BI Desktop** rendered diffs with any AI agent.

[![CI](https://github.com/analienx/visual-quality-system/actions/workflows/ci.yml/badge.svg)](https://github.com/analienx/visual-quality-system/actions/workflows/ci.yml) [![Latest Release](https://img.shields.io/github/v/release/analienx/visual-quality-system?label=release)](https://github.com/analienx/visual-quality-system/releases/latest) [![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB)](pyproject.toml) [![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-18977A)](LICENSE)

**On this page:** [Capabilities](#power-bi-visual-qa-and-repair-capabilities) · [Quickstart](#quickstart) · [How it works](#how-vqs-works) · [Showcase](#real-power-bi-showcase) · [Documentation](#documentation)<br>
**Direct links:** [Download v0.9.0](https://github.com/analienx/visual-quality-system/releases/latest) · [AI agent setup](docs/AI_AGENT_QUICKSTART.md) · [Release notes](docs/RELEASE_NOTES_v0.9.0.md) · [CLI](docs/CLI.md) · [Issues](https://github.com/analienx/visual-quality-system/issues)

[![Visual Quality System (VQS) Power BI Desktop report with Organic Dark theme](docs/images/adaptive-showcase/organic-palette-dark/executive-overview.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette)

## Power BI visual QA and repair capabilities

- **Restyle in one command:** a light or dark copy from a palette, your brand colours or the look of another report, checked with Microsoft's validator ([`vqs restyle`](docs/CLI.md#restyle-a-report)); `vqs fleet` does a whole folder and lists only the exceptions.
- **See and check the result:** [`vqs look`](docs/CLI.md#see-the-pages) renders pages before and after, and `vqs gate` fails when a change loses a warning colour or contradicts the page's text.
- **Source and visual QA:** flag hierarchy and page-structure issues; check **PBIR** alignment, spacing, padding, typography, and **TMDL** semantic-model bindings (plus rendered clipping and **DAX** readiness checks when Power BI Desktop is connected).
- **Safe candidate repair:** apply supported edits to a separate **PBIP** copy, validate with the Microsoft authoring CLI, and compare source (and optional rendered) differences.
- **Compact agent and CI output:** return structured findings via **CLI** or **MCP** (`vqs-mcp`), or fail CI on new source regressions with `vqs gate`.

## Why use VQS with AI agents?

A strong AI agent can edit a Power BI report on its own. **VQS** gives it, and people without an agent, the same measurements, edits and checks on every run: deterministic source findings, all-or-nothing edits with undo, a CI gate, and opt-in Desktop rendering.

## Quickstart

Python 3.11+. [Download v0.9.0 and verify SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/latest).

```bash
python -m pip install ./visual_quality_system-0.9.0-py3-none-any.whl
vqs restyle "Sales.pbip" --gallery          # your own layout sketched in every palette
vqs restyle "Sales.pbip" --brand "#0B5FFF"  # themed, validated copy (or --style "Best.pbip" to copy its look)
vqs xray "Sales.pbip"                       # what is inconsistent
```

Connect an agent over **MCP** with `vqs-mcp`, or follow the [CLI and MCP quickstart](docs/AI_AGENT_QUICKSTART.md) for candidate repairs, `vqs gate` CI checks, and optional Power BI Desktop rendering.

## How VQS works

`Inspect PBIP/PBIR` -> `Repair a copy` -> `Render affected pages (opt-in)` -> `Compare diffs` -> `Review`

**New in v0.9.0:** copy the look of a good report, restyle a whole folder, see pages before and after, and check that a change did not alter what the report says. **Since v0.8.0:** `vqs restyle` puts the light and dark palettes behind one command, builds a palette from your brand colours, and sketches your own layout in every palette. Theming now works on 12 of 14 public test reports instead of 4. **Since v0.7.0:** a cheaper agent path for formatting work: `vqs xray --brief` shows every visual and its problems, `vqs set` makes exact all-or-nothing edits on a working copy with proof and undo, and `vqs agents-md` writes that path into a project's `AGENTS.md`. `vqs gate` now fails on new whole-report consistency findings. In one-run Codex benchmarks this cost 32% less than no VQS on a named formatting task, and more on an open polish task while fixing more. Static checks do not certify Desktop renders; `vqs design` candidate repair remains available.

The original report stays untouched unless the owner explicitly adopts a candidate. Missing evidence is reported, not treated as a pass, and no report-level G2/G4/G6 acceptance is claimed. [Capabilities and limits](docs/CAPABILITIES.md) · [Adoption guide](docs/OWNER_DECISIONS_AND_PR_GATE.md).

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
| **Connect an AI agent (MCP)** | [AI agent quickstart](docs/AI_AGENT_QUICKSTART.md) · [Auto-fix architecture](docs/AGENT_AUTOFIX_ARCHITECTURE.md) |
| **Run local CLI and themes** | [User guide](docs/USER_GUIDE.md) · [CLI reference](docs/CLI.md) · [Theme gallery](docs/REAL_THEME_SHOWCASE.md) |
| **Gate PRs and review limits** | [Owner decisions and PR gate](docs/OWNER_DECISIONS_AND_PR_GATE.md) · [Capabilities and limits](docs/CAPABILITIES.md) |
| **Track releases and roadmap** | [v0.9.0 release notes](docs/RELEASE_NOTES_v0.9.0.md) · [All releases](docs/RELEASES.md) · [Roadmap](roadmap/README.md) · [All docs](docs/README.md) |

**Acronyms:** VQS (Visual Quality System), PBIP (Power BI Project), PBIR (Power BI Enhanced Report), TMDL (Tabular Model Definition Language), DAX (Data Analysis Expressions), MCP (Model Context Protocol), CLI (Command-Line Interface), QA (Quality Assurance), CI (Continuous Integration). [Contributing](CONTRIBUTING.md) · [Apache 2.0](LICENSE)
