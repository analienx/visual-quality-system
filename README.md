# Visual Quality System (VQS)

**AI-agent visual QA, layout repair, and regression testing for Power BI (`PBIP`, `PBIR`, `TMDL`).**

**VQS** (*Visual Quality System*) audits **Power BI Desktop** and **Microsoft Fabric** reports for visual storytelling and layout quality, repairs supported defects on a separate candidate copy, and verifies source and rendered changes locally through a **CLI** or **MCP** (*Model Context Protocol*) server with any AI agent.

[![CI](https://github.com/analienx/visual-quality-system/actions/workflows/ci.yml/badge.svg)](https://github.com/analienx/visual-quality-system/actions/workflows/ci.yml)
[![Latest Release](https://img.shields.io/github/v/release/analienx/visual-quality-system?label=release)](https://github.com/analienx/visual-quality-system/releases/latest)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB)](pyproject.toml)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-18977A)](LICENSE)

[Quickstart](docs/AI_AGENT_QUICKSTART.md) · [Documentation](docs/README.md) · [Latest Release (v0.5.0)](docs/RELEASE_NOTES_v0.5.0.md) · [CLI](docs/CLI.md) · [Roadmap](roadmap/README.md) · [Issues](https://github.com/analienx/visual-quality-system/issues)

[![Visual Quality System (VQS) — Contoso Retail Power BI Desktop PBIP report overview](docs/media/contoso-verified/executive-overview.webp)](docs/VERIFIED_CONTOSO_SHOWCASE.md)

## What VQS does

- **Visual story & hierarchy:** surface layout hierarchy, report structure, and analytical-intent issues across Power BI pages.
- **Source & visual QA:** inspect **PBIR** alignment, spacing, padding, clipping, typography, and **TMDL** / **DAX** model readiness.
- **Safe candidate repair:** apply supported fixes to an isolated **PBIP** copy and verify source and rendered pixel differences.
- **Compact agent & CI feedback:** return token-efficient findings via **CLI** / **MCP**, or gate pull-request regressions with `vqs gate`.

## Why VQS?

Even a strong AI agent can inspect screenshots and edit a Power BI report, but doing so from scratch means repeatedly parsing PBIR/TMDL files, measuring layouts, writing repair logic, rendering pages, and checking regressions.

**VQS** is the Power BI equivalent of a **linter, layout optimizer, and visual regression engine** — providing exact measurements, reusable repair algorithms, incremental Desktop rendering, and repeatable checks with compact output. **Let AI handle design decisions; let VQS handle measurement, repair, and verification** for fewer redundant screenshots, lower token consumption, and model-agnostic results.

## Quickstart

Python 3.11+. [Download v0.5.0 and verify SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/latest).

```bash
python -m pip install ./visual_quality_system-0.5.0-py3-none-any.whl
vqs design "Sales.pbip" --out design-plan --propose
```

Connect any AI agent over **MCP** via `vqs-mcp`, or follow the [CLI and MCP quickstart](docs/AI_AGENT_QUICKSTART.md) for candidate repairs, `vqs gate` CI checks, and optional Power BI Desktop rendering.

## How VQS works

`Inspect PBIP/PBIR` → `Repair a copy` → `Render affected pages` → `Compare pixels` → `Review`

**New in v0.5.0:** unified `vqs design` / `vqs_design` workflow for visual story and quality QA, coordinated candidate repairs, and incremental Power BI Desktop rendering. The [native Contoso benchmark](https://github.com/analienx/visual-quality-system/actions/runs/48262526626) on Desktop `2.160.1233.0` completed in 88 s with one launch.

The original report stays untouched unless the owner explicitly adopts a candidate. Missing evidence is reported, not treated as a pass. [Capabilities and limits](docs/CAPABILITIES.md) · [Adoption guide](docs/OWNER_DECISIONS_AND_PR_GATE.md).

## Real Power BI showcase

**Organic Palette** — real Power BI Desktop captures of a separate fictional Contoso theme candidate.

| Light | Dark |
| :---: | :---: |
| [![VQS Organic Light — Power BI Executive Overview](docs/images/adaptive-showcase/organic-palette-light/executive-overview.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) | [![VQS Organic Dark — Power BI Executive Overview](docs/images/adaptive-showcase/organic-palette-dark/executive-overview.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) |
| [![VQS Organic Light — Power BI Products and Brands](docs/images/adaptive-showcase/organic-palette-light/products-and-brands.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) | [![VQS Organic Dark — Power BI Products and Brands](docs/images/adaptive-showcase/organic-palette-dark/products-and-brands.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) |

[Contoso PBIP](examples/contoso-retail-verified/Contoso%20Retail.pbip) · [Five-page report](docs/VERIFIED_CONTOSO_SHOWCASE.md) · [Light/dark theme gallery](docs/REAL_THEME_SHOWCASE.md)

---

**Acronyms:** **VQS** (Visual Quality System) · **PBIP** (Power BI Project) · **PBIR** (Power BI Enhanced Report) · **TMDL** (Tabular Model Definition Language) · **DAX** (Data Analysis Expressions) · **MCP** (Model Context Protocol) · **CLI** (Command-Line Interface) · **QA** (Quality Assurance) · **CI** (Continuous Integration)

[CLI reference](docs/CLI.md) · [Architecture](docs/AGENT_AUTOFIX_ARCHITECTURE.md) · [Release history](docs/RELEASES.md) · [Contributing](CONTRIBUTING.md) · [Apache 2.0](LICENSE)
