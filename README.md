# Visual Quality System (VQS)

**Better Power BI reports, with your AI agent.**

VQS reviews visual storytelling and report quality, repairs supported defects on a separate candidate, and checks what changed. Runs locally through CLI or MCP with your existing agent.

[![CI](https://github.com/analienx/visual-quality-system/actions/workflows/ci.yml/badge.svg)](https://github.com/analienx/visual-quality-system/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/analienx/visual-quality-system)](https://github.com/analienx/visual-quality-system/releases/latest)

[Quickstart](docs/AI_AGENT_QUICKSTART.md) · [Documentation](docs/README.md) · [Release notes](docs/RELEASE_NOTES_v0.5.0.md) · [Issues](https://github.com/analienx/visual-quality-system/issues)

[![Contoso Retail: actual Power BI Desktop report](docs/media/contoso-verified/executive-overview.webp)](docs/VERIFIED_CONTOSO_SHOWCASE.md)

## What it does

- **Story:** surface issues with visual hierarchy, report structure and analytical intent.
- **Quality:** check alignment, spacing, padding, clipping and design consistency.
- **Repair:** apply supported changes to a copy and verify the source and rendered differences.
- **Review:** return compact, actionable findings for the agent, with detailed evidence kept locally.

## Why VQS?

Even a strong AI agent can inspect screenshots and repair a Power BI report. But doing so from scratch means repeatedly reading report files, measuring layouts, developing repair logic, rendering pages and checking regressions.

VQS is the Power BI equivalent of a **linter, layout optimizer and visual regression engine**. It provides exact measurements, reusable repair algorithms, incremental rendering and repeatable checks, with compact feedback for your agent.

**Let AI handle design decisions. Let VQS handle measurement, repair and verification.** The goal is fewer redundant screenshots, lower token consumption and more consistent results — without restricting your choice of model.

## Quickstart

Python 3.11+. [Download the wheel and verify its checksum](https://github.com/analienx/visual-quality-system/releases/latest).

```bash
python -m pip install ./visual_quality_system-0.5.0-py3-none-any.whl
vqs design "Sales.pbip" --out design-plan --propose
```

Connect your agent via `vqs-mcp`, or follow the [CLI and MCP setup](docs/AI_AGENT_QUICKSTART.md) for candidate repairs and optional Desktop rendering.

## How VQS works

Review → Repair a copy → Render affected pages → Compare → Review again

**New in v0.5.0:** one design workflow for story and quality, coordinated repairs and incremental Desktop rendering. The [native Contoso benchmark](https://github.com/analienx/visual-quality-system/actions/runs/48262526626) completed in 88 seconds with one Desktop launch.

The original report stays untouched unless the owner explicitly adopts a candidate. Missing evidence is reported, not treated as a pass. [Capabilities and limits](docs/CAPABILITIES.md) · [Adoption guide](docs/OWNER_DECISIONS_AND_PR_GATE.md).

## Real Power BI showcase

**Organic Palette** — real Desktop captures of a separate fictional Contoso theme candidate.

| Light | Dark |
| :---: | :---: |
| [![Organic light — Executive overview](docs/images/adaptive-showcase/organic-palette-light/executive-overview.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) | [![Organic dark — Executive overview](docs/images/adaptive-showcase/organic-palette-dark/executive-overview.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) |
| [![Organic light — Products and brands](docs/images/adaptive-showcase/organic-palette-light/products-and-brands.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) | [![Organic dark — Products and brands](docs/images/adaptive-showcase/organic-palette-dark/products-and-brands.webp)](docs/REAL_THEME_SHOWCASE.md#organic-palette) |

[Contoso PBIP](examples/contoso-retail-verified/Contoso%20Retail.pbip) · [Five-page report](docs/VERIFIED_CONTOSO_SHOWCASE.md) · [Light/dark theme gallery](docs/REAL_THEME_SHOWCASE.md)

---

[CLI reference](docs/CLI.md) · [Architecture](docs/AGENT_AUTOFIX_ARCHITECTURE.md) · [Release history](docs/RELEASES.md) · [Contributing](CONTRIBUTING.md) · [Apache 2.0](LICENSE)
