# Visual Quality System (VQS)

**AI-agent visual QA, layout repair, and regression checks for Power BI (`PBIP`, `PBIR`, `TMDL`).**

**VQS** (Visual Quality System) inspects local **Power BI** reports (`PBIP`, `PBIR`, `TMDL`) for visual storytelling and layout issues, applies supported repairs to a separate candidate copy, and compares source and optional **Power BI Desktop** rendered changes via a local **CLI** or **MCP** (Model Context Protocol) server.

[![CI](https://github.com/analienx/visual-quality-system/actions/workflows/ci.yml/badge.svg)](https://github.com/analienx/visual-quality-system/actions/workflows/ci.yml)
[![Latest Release](https://img.shields.io/github/v/release/analienx/visual-quality-system?label=release)](https://github.com/analienx/visual-quality-system/releases/latest)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB)](pyproject.toml)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-18977A)](LICENSE)

[Quickstart](docs/AI_AGENT_QUICKSTART.md) · [Documentation](docs/README.md) · [Latest Release (v0.5.0)](docs/RELEASE_NOTES_v0.5.0.md) · [CLI](docs/CLI.md) · [Roadmap](roadmap/README.md) · [Issues](https://github.com/analienx/visual-quality-system/issues)

[![Visual Quality System (VQS) Organic Dark Power BI Executive Overview](docs/images/adaptive-showcase/organic-palette-dark/executive-overview.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette)

## What VQS does

- **Visual story and hierarchy:** flag layout hierarchy, page structure, and design-policy issues in Power BI reports.
- **Source and visual QA:** check **PBIR** alignment, spacing, padding, typography, and **TMDL** semantic-model bindings (plus rendered clipping and **DAX** readiness checks when Power BI Desktop is connected).
- **Safe candidate repair:** apply supported edits to a separate **PBIP** copy, validate with the Microsoft authoring CLI, and compare source (and optional rendered) differences.
- **Compact agent and CI output:** return structured findings via **CLI** or **MCP** (`vqs-mcp`), or fail CI on new source regressions with `vqs gate`.

## Why VQS?

An AI agent can inspect screenshots and edit a Power BI report on its own, but doing so from scratch means repeatedly parsing PBIR and TMDL files, measuring layouts, writing repair logic, rendering pages, and checking regressions.

**VQS** provides deterministic source measurements, repeatable candidate repairs, opt-in incremental Desktop rendering, and structured diffs so any AI model can focus on design judgment instead of rebuilding measurement and verification plumbing.

## Quickstart

Python 3.11+. [Download v0.5.0 and verify SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/latest).

```bash
python -m pip install ./visual_quality_system-0.5.0-py3-none-any.whl
vqs design "Sales.pbip" --out design-plan --propose
```

Connect an agent over **MCP** with `vqs-mcp`, or follow the [CLI and MCP quickstart](docs/AI_AGENT_QUICKSTART.md) for candidate repairs, `vqs gate` CI checks, and optional Power BI Desktop rendering.

## How VQS works

`Inspect PBIP/PBIR` -> `Repair a copy` -> `Render affected pages (opt-in)` -> `Compare diffs` -> `Review`

**New in v0.5.0:** unified `vqs design` / `vqs_design` workflow for story and quality checks, coordinated candidate repairs, and opt-in incremental Power BI Desktop rendering. On fictional Contoso (Desktop `2.160.1233.0`), the [engineering benchmark](https://github.com/analienx/visual-quality-system/actions/runs/48262526626) ran in 88.3 s with 1 launch, 2 reloads, and 8 screenshots (engineering measurement only, not report certification).

The original report stays untouched unless the owner explicitly adopts a candidate. Missing evidence is reported, not treated as a pass, and no report-level G2/G4/G6 acceptance is claimed. [Capabilities and limits](docs/CAPABILITIES.md) · [Adoption guide](docs/OWNER_DECISIONS_AND_PR_GATE.md).

## Real Power BI showcase

**Organic Palette:** real Power BI Desktop captures of a separate fictional Contoso theme candidate (historical source digest; see [provenance](docs/images/adaptive-showcase/PROVENANCE.json)).

| Light | Dark |
| :---: | :---: |
| [![VQS Organic Light Power BI Executive Overview](docs/images/adaptive-showcase/organic-palette-light/executive-overview.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) | [![VQS Organic Dark Power BI Executive Overview](docs/images/adaptive-showcase/organic-palette-dark/executive-overview.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) |
| [![VQS Organic Light Power BI Products and Brands](docs/images/adaptive-showcase/organic-palette-light/products-and-brands.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) | [![VQS Organic Dark Power BI Products and Brands](docs/images/adaptive-showcase/organic-palette-dark/products-and-brands.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) |

[Contoso PBIP](examples/contoso-retail-verified/Contoso%20Retail.pbip) · [Five-page Contoso report](docs/VERIFIED_CONTOSO_SHOWCASE.md) · [All 14 Light/Dark themes](docs/REAL_THEME_SHOWCASE.md)

---

**Acronyms:** VQS (Visual Quality System), PBIP (Power BI Project), PBIR (Power BI Enhanced Report), TMDL (Tabular Model Definition Language), DAX (Data Analysis Expressions), MCP (Model Context Protocol), CLI (Command-Line Interface), QA (Quality Assurance), CI (Continuous Integration).

[CLI reference](docs/CLI.md) · [Architecture](docs/AGENT_AUTOFIX_ARCHITECTURE.md) · [Release history](docs/RELEASES.md) · [Contributing](CONTRIBUTING.md) · [Apache 2.0](LICENSE)
