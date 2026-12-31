# VQS release history

**The [README](../README.md) describes only the current published release.** This page is the version index; full features, corrections, verified scope and known limitations belong in each version's own release notes. Development work that has not been published is tracked in the [changelog](../CHANGELOG.md) and [roadmap](../roadmap/README.md), not listed as a released version.

[**Get the latest published version**](https://github.com/analienx/visual-quality-system/releases/latest) · [All GitHub Releases and assets](https://github.com/analienx/visual-quality-system/releases) · [Changelog](../CHANGELOG.md) · [Acceptance matrix](ACCEPTANCE_MATRIX.md)

## Published versions

### v0.16.0 — latest

**31 December 2026.** Fail-closed Desktop UIA visual error detection, layered-transparency compositing and interval-bounds contrast repair (`232/237` dark clean, `0` regressions across `520` SHA-256 stamped receipts), stricter path redaction, lossless 60k `--ask` truncation, and 3-arm AI review benchmark (`control` vs `v0.15.0` vs `v0.16.0`). Multiple independent review rounds cleared `962bb2d..96f9d87`; `96f9d87..25254fd` has author-side adversarial review, Windows CI (`1,510 passed, 5 skipped`), and full sweep provenance.

[Download v0.16.0](https://github.com/analienx/visual-quality-system/releases/tag/v0.16.0) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.16.0/SHA256SUMS) · [Detailed release notes, review trail and benchmark](RELEASE_NOTES_v0.16.0.md)

### v0.15.0

**Published 29 December 2026.** Company colours and dark mode for many reports stay readable on panels, cards, buttons and page pictures. `vqs gate` fails when a change adds something readers would misunderstand, and agents know when to use VQS. Tested on 260 public reports and 100 unseen ones.

[Download v0.15.0](https://github.com/analienx/visual-quality-system/releases/tag/v0.15.0) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.15.0/SHA256SUMS) · [Release notes and limits](RELEASE_NOTES_v0.15.0.md)

### v0.14.0

**Published 26 December 2026.** `vqs check --about` shows where a number comes from, `vqs gate` names changed formulas and `vqs look` pictures only the pages a change can reach. Reviewed independently; the version and notes change after that review was not.

[Download v0.14.0](https://github.com/analienx/visual-quality-system/releases/tag/v0.14.0) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.14.0/SHA256SUMS) · [Release notes and limits](RELEASE_NOTES_v0.14.0.md)

### v0.13.0

**Published 25 December 2026.** Templates (`.pbit`) work, `vqs check --ask` names the formulas behind titles, texts and colours, and restyles stay true to the page. Found by running every command on 22 large public reports. The owner accepted author-side review alone.

[Download v0.13.0](https://github.com/analienx/visual-quality-system/releases/tag/v0.13.0) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.13.0/SHA256SUMS) · [Release notes and limits](RELEASE_NOTES_v0.13.0.md)

### v0.12.1

**Published 24 December 2026.** The agent skill now says who checks what in a report: VQS rules, a small model, a strong model or the person. Text only, no code changes. The owner accepted author-side review alone.

[Download v0.12.1](https://github.com/analienx/visual-quality-system/releases/tag/v0.12.1) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.12.1/SHA256SUMS) · [Release notes and limits](RELEASE_NOTES_v0.12.1.md)

### v0.12.0

**Published 24 December 2026.** `vqs check` and `vqs check --ask` find what readers of a report may misunderstand, alone or with any AI. Ordinary `.pbix` files work, on the command line and in the browser. The owner accepted author-side review alone.

[Download v0.12.0](https://github.com/analienx/visual-quality-system/releases/tag/v0.12.0) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.12.0/SHA256SUMS) · [Release notes and limits](RELEASE_NOTES_v0.12.0.md)

### v0.11.0

**Published 24 December 2026.** VQS is reduced to what proved useful: restyling reports and checking changes. The repair, evidence and review commands are gone; v0.10.0 is the last version that has them. Built-in palettes keep "darker = higher" visible, and `vqs gate --style-only` accepts a normal switch to dark mode. The owner accepted author-side review alone; no report-level G2/G4/G6 acceptance.

[Download v0.11.0](https://github.com/analienx/visual-quality-system/releases/tag/v0.11.0) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.11.0/SHA256SUMS) · [Release notes and limits](RELEASE_NOTES_v0.11.0.md)

### v0.10.0

**Published 23 December 2026.** `vqs restyle` keeps text, backgrounds and colour scales readable and meaningful on real reports, in light and dark mode, and `vqs gate` fails when they are not. Rendered on Microsoft's eight public sample reports. The owner accepted author-side review alone; no report-level G2/G4/G6 acceptance.

[Download v0.10.0](https://github.com/analienx/visual-quality-system/releases/tag/v0.10.0) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.10.0/SHA256SUMS) · [Release notes and limits](RELEASE_NOTES_v0.10.0.md)

### v0.9.2

**Published 23 December 2026.** Correction release: Microsoft validator problems beyond the first 50 now count, `vqs set` writes nothing when the validator gives no answer, `vqs restyle` exit codes 1 and 2 match the other commands, and MCP agents get the real `vqs_xray` result. Found by an independent review of v0.9.1; the fixes have author-side review only. Static CI only; no report-level G2/G4/G6 acceptance.

[Download v0.9.2](https://github.com/analienx/visual-quality-system/releases/tag/v0.9.2) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.9.2/SHA256SUMS) · [Release notes and limits](RELEASE_NOTES_v0.9.2.md)

### v0.9.1

**Published 22 December 2026.** Short answers for large reports, a fix for reports that already had validator warnings, and documentation rewritten around what you want to do. Static CI only; the owner accepted author-side review alone; no report-level G2/G4/G6 acceptance.

[Download v0.9.1](https://github.com/analienx/visual-quality-system/releases/tag/v0.9.1) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.9.1/SHA256SUMS) · [Release notes and limits](RELEASE_NOTES_v0.9.1.md)

### v0.9.0

**Published 22 December 2026.** Copy the look of a good report (`restyle --style`, `learn`), restyle a whole folder (`fleet`), see pages before and after (`look`), compare what small models read on them (`reader`), and a gate that checks meaning. Fixes dark copies whose map colours contradicted their title. Static CI only; the owner accepted author-side review alone; no report-level G2/G4/G6 acceptance.

[Download v0.9.0](https://github.com/analienx/visual-quality-system/releases/tag/v0.9.0) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.9.0/SHA256SUMS) · [Release notes and limits](RELEASE_NOTES_v0.9.0.md)

### v0.8.0

**Published 22 December 2026.** `vqs restyle`: a themed, validated copy in one command, from a packaged palette or 1-3 brand colours, plus a gallery sketching the report's own layout in every palette. Fixes two theme bugs that blocked or invalidated 9 of 14 public test reports. Static CI only; the owner accepted author-side review alone for this release; no report-level G2/G4/G6 acceptance.

[Download v0.8.0](https://github.com/analienx/visual-quality-system/releases/tag/v0.8.0) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.8.0/SHA256SUMS) · [Release notes and limits](RELEASE_NOTES_v0.8.0.md)

### v0.7.1

**Published 20 December 2026.** Robustness release from running VQS on 14 public PBIR reports: Microsoft's `bookmarks.json` `items` format, multi-model project folders resolved through `definition.pbir`, blocked reasons that name the rule, `xray --brief` and `vqs set` never hiding a blocked report, fewer false overlap and gutter findings. Static/synthetic CI only; author-side review only; no report-level G2/G4/G6 acceptance.

[Download v0.7.1](https://github.com/analienx/visual-quality-system/releases/tag/v0.7.1) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.7.1/SHA256SUMS) · [Release notes and limits](RELEASE_NOTES_v0.7.1.md)

### v0.7.0

**Published 20 December 2026.** Agent quick path for formatting work (`vqs xray --brief`, all-or-nothing `vqs set` with proof and undo, `vqs agents-md`), a `vqs gate` that fails on new whole-report consistency findings (baseline v3), new KPI/axis/colour xray checks and fewer KPI format false alarms (PRs #225 and #227). Static/synthetic CI only; author-side review only; no report-level G2/G4/G6 acceptance.

[Download v0.7.0](https://github.com/analienx/visual-quality-system/releases/tag/v0.7.0) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.7.0/SHA256SUMS) · [Release notes and limits](RELEASE_NOTES_v0.7.0.md)

### v0.6.0

**Published 11 December 2026.** Fast read-only `vqs xray` / `vqs_xray` whole-report PBIR map with model-aware `--baseline` recapture planning, lower-noise `spacing-audit` exemptions, and updated `SKILL.md` static-boundary guidance (PR #222). Static/synthetic CI verified (14/14); no report-level G2/G4/G6 acceptance.

[Download v0.6.0](https://github.com/analienx/visual-quality-system/releases/tag/v0.6.0) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.6.0/SHA256SUMS) · [Release notes and limits](RELEASE_NOTES_v0.6.0.md)

### v0.5.0

**Published 9 December 2026.** Agent-first story/quality design workflow, coordinated candidate repairs, opt-in affected-page Desktop rendering and bounded convergence. Native engineering benchmark verified on Desktop 2.160.1233.0; no report-level G2/G4/G6 acceptance.

[Download v0.5.0](https://github.com/analienx/visual-quality-system/releases/tag/v0.5.0) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.5.0/SHA256SUMS) · [Release notes and limits](RELEASE_NOTES_v0.5.0.md)

### v0.4.1

**Published 4 December 2026.** Native Desktop stabilization on the `v0.4.x` line: complete multi-table data-readiness verification with full-model inventory cardinality reconciliation and sealed `.pbi/cache.abf` provenance, colored/dark/tall canvas calibration with rounded uniform scaling across regions and `compare_renders`, schema-valid PBIR `visualGroup` coordinate resolution, Microsoft `'bool'` property encoding, per-operation repair isolation (`held_operations`), and recursive nested Power Query M `let` analysis. **No G2, G4 or G6 report-level acceptance is claimed**; live two-report native Desktop certification remains a separate explicit gate.

[Download v0.4.1](https://github.com/analienx/visual-quality-system/releases/tag/v0.4.1) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.4.1/SHA256SUMS) · [Detailed release notes and limits](RELEASE_NOTES_v0.4.1.md#published-source-and-verification)

### v0.4.0 · 4 December 2026

**Published 4 December 2026.** Intelligent three-stage Visual QA funnel (`Capture Once, Analyze Intelligently`) wired directly into `vqs run` / `vqs fix`: deterministic spacing, padding, margin & design-system auditing (`vqs spacing-audit`) with a constrained per-finding-verified repair solver, change-impact capture planning with allowlisted live snapshot attestation, live viewport checks, and multi-hop lineage enforcement, Pixel QA v2 + z-order occlusion + fail-closed state diffing, 9 targeted crop specialists with model-bound review cache (`vqs.review-cache/2`), `vqs visual-qa` / `vqs_visual_qa` (11 MCP tools), and an authoritative coordinator visual QA gate backed by in-process `CoordinatorCaptureProof` and full-page required-check validation. **No G2, G4 or G6 report-level acceptance is claimed**; live two-report native Desktop certification remains a separate explicit gate.

[Download v0.4.0](https://github.com/analienx/visual-quality-system/releases/tag/v0.4.0) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.4.0/SHA256SUMS) · [Detailed release notes and limits](RELEASE_NOTES_v0.4.0.md#published-source-and-verification)

### v0.3.0 · 1 December 2026

**Published 1 December 2026.** Actionable `vqs triage` onboarding, duplicate-analysis false-positive reduction, independently opt-in typography/KPI policies, geometry-aware `vqs gate` with baseline v2 and a pinned composite GitHub Action verified on a hosted PR, grouped/deferrable owner decisions, and atomically sealed complete run receipts with a path-free compact CLI/MCP interface. **Power BI static source scope**; native Desktop demos (WP-44, WP-48), human author pilot execution (WP-49), and G2/G4/G6 report acceptance remain separate.

[Download v0.3.0](https://github.com/analienx/visual-quality-system/releases/tag/v0.3.0) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.3.0/SHA256SUMS) · [Detailed release notes and limits](RELEASE_NOTES_v0.3.0.md#published-source-and-verification)

### v0.2.0 · 18 November 2026

Experimental rendered pixel observations (overall result always blocked), a readable stage-ledger evidence report, a copyable agent/CI quality gate, and capture-readiness and guided-adoption hardening. **Power BI static source scope**; no G2, G4 or G6 report acceptance is claimed.

Tag `v0.2.0` pins source [`af146efce3a9d9fd6c9894f7f3e6f2c1cbe53d37`](https://github.com/analienx/visual-quality-system/commit/af146efce3a9d9fd6c9894f7f3e6f2c1cbe53d37). The published assets are the wheel, source archive and `SHA256SUMS`; later documentation updates do not change those release files.

[Download v0.2.0](https://github.com/analienx/visual-quality-system/releases/tag/v0.2.0) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.2.0/SHA256SUMS) · [Detailed release notes and limits](RELEASE_NOTES_v0.2.0.md#published-source-and-verification)

### v0.1.2 · 7 November 2026

Owner-answerable design decisions, readable candidate changes, explicit adoption and pull-request regression gates. **Power BI static source scope**; not native Desktop acceptance.

[Download v0.1.2, wheel and checksums](https://github.com/analienx/visual-quality-system/releases/tag/v0.1.2) · [Detailed release notes](RELEASE_NOTES_v0.1.2.md)

### v0.1.1 · 30 October 2026

Agent-first PBIP repair, local CLI/MCP usability and installed-wheel validation.

[Download v0.1.1 and assets](https://github.com/analienx/visual-quality-system/releases/tag/v0.1.1) · [Detailed release notes](RELEASE_NOTES_v0.1.1.md)

### v0.1.0 · 28 October 2026

Initial supported source-only CLI/MCP distribution.

[Download v0.1.0 and assets](https://github.com/analienx/visual-quality-system/releases/tag/v0.1.0) · [Distribution scope and limitations](PRODUCTION_DISTRIBUTION_v0.1.0.md)

**Version integrity:** download a wheel or source archive from the release matching the version you intend to run, and verify it against the checksums attached to that release. From v0.15.0, PyPI has the same files, uploaded unchanged from the release.

## Engineering history versus published releases

The repository contains dated engineering notes, native Desktop probes, candidate reports and draft pull requests. They are valuable evidence but **are not additional published releases**.

- [Changelog](../CHANGELOG.md) — detailed engineering chronology, including unreleased and historical work.
- [26 October 2026 engineering record](RELEASE_NOTES_2026-10-26.md) — historical theme integration evidence, **not** a versioned GitHub Release.
- [Roadmap](../roadmap/README.md) — product direction, proposed milestones and explicit acceptance limits.
- [Documentation directory](README.md) — guides, test evidence and current workflows.
- [Open issues and acceptance gates](https://github.com/analienx/visual-quality-system/issues) — remaining work; CI success alone does not grant native G2/G4/G6 certification.

This index is a curated summary, not an alternative source for release binaries. The authoritative published versions and dates are the [GitHub Releases](https://github.com/analienx/visual-quality-system/releases).
