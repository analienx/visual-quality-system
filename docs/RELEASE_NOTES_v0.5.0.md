# VQS v0.5.0 — Agent-first design and repair

**Published 9 December 2026.**

VQS now provides a compact, provider-independent design workflow that helps AI agents assess visual story, diagnose visual quality, and repair a disposable Power BI candidate. Existing CLI/MCP entry points remain available.

<a id="what-is-new"></a>

## What is new

- **One design entry point:** `vqs design REPORT --out NEW_PRIVATE_DIR` and `vqs_design` combine source-grounded story/quality feedback, coordinated geometry, padding and title repairs, compact findings, and detailed local evidence. Use `--propose` for planning only.
- **Opt-in native feedback:** `--desktop` uses a disposable, reusable Desktop workspace, captures affected pages, verifies revision-load evidence per page, compares rendered differences and can continue a bounded repair loop. Missing or ambiguous evidence is held rather than accepted.
- **Improved pixel and layout checks:** more reliable canvas calibration, rendered insets, textbox measurement, bounded preservation of unchanged visuals, and conservative targeted edge-contact trials. Table capacity remains advisory, not automatic resizing.
- **Efficiency:** reusable decoded frames, bounded run-scoped memory, stage metrics and reduced capture/authoring overhead; no required external vision provider.

## Install

Download the wheel and verify the attached SHA256SUMS:

```bash
python -m pip install ./visual_quality_system-0.5.0-py3-none-any.whl
vqs --version
vqs design "path/to/Sales.pbip" --out "private/new-design-run" --propose
```

For candidate authoring, install the pinned Microsoft authoring tools as described in the [agent quickstart](AI_AGENT_QUICKSTART.md). For optional Desktop rendering, use `--desktop` with the supported local Bridge and modeling tools. Never modify or adopt the original without owner authorization.

## Verification

- Integrated [PR #215](https://github.com/analienx/visual-quality-system/pull/215), reviewed code `147c342e267bf884825907e70e6b7daf86dce190`, merge `4a9833ef48ae7d9b26ff7bffdb3fcfc3f33e2fab`.
- Hosted CI: 14/14 jobs passed across [CI](https://github.com/analienx/visual-quality-system/actions/runs/48256276714), [installed-wheel E2E](https://github.com/analienx/visual-quality-system/actions/runs/48256276747), [authoring](https://github.com/analienx/visual-quality-system/actions/runs/48256276701), [R6 oracle](https://github.com/analienx/visual-quality-system/actions/runs/48256276666).
- Cross-family review [Gemini comment](https://github.com/analienx/visual-quality-system/pull/215#pullrequestreview-6256721277): F1–F4 independently verified in static/synthetic scope; F5 retained limitation. Review is COMMENT, not a GitHub APPROVE. Owner authorized finalization.
- [Native benchmark 48262526626](https://github.com/analienx/visual-quality-system/actions/runs/48262526626) on verified Power BI Desktop 2.160.1233.0: fictional Contoso, 88.265 s wall time, one launch, two reloads, eight screenshots, all four affected pages independently witnessed, zero unexplained pixels, candidate preferred for review, stopped with no supported residual repair. JSON-only artifact 16263773478. These are engineering measurements, not certification or a controlled speed comparison.

<a id="limits--read-this-before-relying-on-the-release"></a>

## Limits — read this before relying on the release

No G2/G4/G6 report-level acceptance, full-report equivalence, actual visual-query/interaction parity or production report promotion is claimed. Native testing of the reviewed revision used a fictional report; unobserved pages remain unverified. A preferred candidate requires host/owner review, not automatic adoption. Bordered inner-edge contact can be missed; table scrollbar inference is advisory and full-bundle runs may not surface those advisories. A second successful native repair round was not demonstrated. Word/DOCX certification is separate. Earlier releases and the v0.5.0rc1 tag remain unchanged.
