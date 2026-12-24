# VQS v0.3.0 — actionable triage, sealed receipts, and verified PR gate

**Published 1 December 2026.** [Download the release](https://github.com/analienx/visual-quality-system/releases/tag/v0.3.0)
· [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.3.0/SHA256SUMS)
· [Published release record](https://github.com/analienx/visual-quality-system/releases/tag/v0.3.0#released-source-and-verification).

**Scope: Power BI static source review, actionable triage, safe candidate
repair, sealed complete run receipts, and pull-request regression gating.**
This release adds **no** native Power BI Desktop certification. Shape Map
country clicking, contextual tooltip hover, generalized native repair reload,
live Desktop before/after demonstrations (WP-44 [#173](https://github.com/analienx/visual-quality-system/issues/173),
WP-48 [#179](https://github.com/analienx/visual-quality-system/issues/179)),
human author pilot execution (WP-49 [#178](https://github.com/analienx/visual-quality-system/issues/178)),
and Word/DOCX certification remain outside the claimed scope. **v0.3.0 claims
no G2, G4 or G6 acceptance of any report.** A version release is not report
acceptance.

## What is new

### `vqs triage` — actionable first workflow (WP-43 / [#171](https://github.com/analienx/visual-quality-system/issues/171))

Makes read-only source triage the fastest first step on any PBIP/PBIR report:
prioritized findings, clear page and visual locations, accurate owner-decision
counts, and structured `--format json --out` export, with non-ASCII path and
malformed-input hardening.

```console
vqs triage "path/to/Sales.pbip"
vqs triage "path/to/Sales.pbip" --format json --out quality.json
```

### Fewer duplicate-analysis false positives (WP-40 / [#170](https://github.com/analienx/visual-quality-system/issues/170))

Refines duplicate-visual detection to distinguish visuals that differ by saved
filters or slicers, visual interactions, aggregation, axis scale, or value
display formatting before raising a duplicate finding.

### Independently opt-in style policies (WP-42 / [#172](https://github.com/analienx/visual-quality-system/issues/172))

Peer typography consistency (`peer_typography_consistency`) and the 15% KPI
row-height rule (`kpi_row_height_share`) are now **independently opt-in**
across static review, candidate repair, remeasurement, CLI, and MCP so reports
are not blocked by opinionated style policies unless the author enables them.

### Geometry-aware PR regression gate and baseline v2 (WP-41 / [#176](https://github.com/analienx/visual-quality-system/issues/176))

`vqs gate` now compares per-edge visual overflow and pairwise overlap area in
PBIR canvas units, flagging worsening geometry even when another edge or part
of the layout improves. Stored baselines use schema `vqs.gate-baseline/2`
recording the base source digest, effective style-policy digest, and complete
geometry including zero measurements. Base-bound owner waivers remain valid
only when head geometry does not worsen.

### Grouped typography decisions and explicit deferral (WP-45 / [#175](https://github.com/analienx/visual-quality-system/issues/175))

Owner-answerable typography questions are grouped cleanly, support an explicit
`defer` option (keeping a question open without applying an edit or recording
a waiver), and strictly reject stale answers when the underlying report source
revision changes.

### Sealed complete run results and path-free compact interface (WP-46 / [#177](https://github.com/analienx/visual-quality-system/issues/177), [#149](https://github.com/analienx/visual-quality-system/issues/149))

- **Atomic complete-result sealing:** runs seal `vqs.run-manifest/2` and
  `vqs.run-result/1` with verified change records so `vqs evidence-report`
  lists exact applied edits while keeping historical v1 runs readable.
- **Path-free compact CLI and MCP surface (`vqs.run-summary/2`):** removes
  private absolute host paths from compact printed summaries and redacts
  machine-local details while preserving clear verified changes, owner
  questions, adoption commands, and legacy MCP compatibility.

### Pinned composite GitHub Action for pull-request gating (WP-47 / [#174](https://github.com/analienx/visual-quality-system/issues/174))

Adds a root composite GitHub Action (`action.yml` + `scripts/consumer_gate.py`)
with `permissions: contents: read`, exact PR `head`/`base` SHA checkouts,
physical tree and symlink attestation, and diff-proven file/line GitHub
annotations.

- **Observed on a hosted GitHub pull request** (disposable PR #183 against
  `analienx/visual-quality-system@7993e73b9b33be9034bdf3ca2258e4bf5ac35a6b` on
  `ubuntu-24.04`, matching `examples/ci/powerbi-quality.yml`):
  - Seeded 6-unit card overlap: exit `1`, exact line-248 `layout.no_visual_overlap`
    annotation on `card-b8ef7dc2/visual.json`
    ([Actions run 46660942644](https://github.com/analienx/visual-quality-system/actions/runs/46660942644)).
  - Reverted clean report: exit `0`, zero error annotations, 3 pre-existing
    findings unchanged
    ([Actions run 46661210447](https://github.com/analienx/visual-quality-system/actions/runs/46661210447)).
- **Runner compatibility fix:** an initial probe on `ubuntu-latest` (Ubuntu
  26.04, [run 46660620565](https://github.com/analienx/visual-quality-system/actions/runs/46660620565))
  showed `actions/setup-python` does not publish exact patch `3.12.10` for
  Ubuntu 26.04. `action.yml` now requests `'3.12'` (matching `.github/workflows/ci.yml`)
  so both `ubuntu-24.04` and `ubuntu-latest` work cleanly.

### Frozen author usability pilot protocol (WP-49 / [#178](https://github.com/analienx/visual-quality-system/issues/178))

`docs/USABILITY_PILOT_PROTOCOL.md` freezes the two-report human pilot protocol
for measuring usefulness, false alarms, and seven-day fix retention on the
released `v0.3.0` wheel.

## Limits — read this before relying on the release

- **No report acceptance.** No G2, G4 or G6 signature is claimed, offered or
  implied. A green `vqs gate` or passing `vqs fix` is static source evidence
  only — not Desktop pixel, live DAX, or owner release approval.
- **Native Desktop before/after demonstrations remain blocked.**
  WP-44 ([#173](https://github.com/analienx/visual-quality-system/issues/173),
  Contoso overlap repair demo) and WP-48
  ([#179](https://github.com/analienx/visual-quality-system/issues/179),
  Contoso matrix label comparison) remain blocked because Power BI Desktop
  marks the report dirty on open and witnessed Save rewrites tracked PBIR
  files / strips `$schema`. Neither is claimed in `v0.3.0`.
- **Human author pilot not yet executed.** WP-49
  ([#178](https://github.com/analienx/visual-quality-system/issues/178))
  protocol is frozen and reviewed; the two-author sessions and seven-day
  retention follow-up remain to be run against the released `v0.3.0` wheel.
- **`vqs compare-renders` and `--live-answers` remain blocked.** Both still
  exit `2` (`blocked`) until the data/answer evidence contract
  ([#131](https://github.com/analienx/visual-quality-system/issues/131)) is
  reviewed and implemented.
- **Native two-report acceptance and Word/DOCX certification remain separate.**
  Tracked under [#152](https://github.com/analienx/visual-quality-system/issues/152),
  [#16](https://github.com/analienx/visual-quality-system/issues/16), and
  [#115](https://github.com/analienx/visual-quality-system/issues/115)–[#120](https://github.com/analienx/visual-quality-system/issues/120).

## Install

```console
pip install visual_quality_system-0.3.0-py3-none-any.whl
vqs doctor
```

Zero runtime dependencies, Python ≥ 3.11. Verify the artifacts against the
`SHA256SUMS` published with the GitHub Release, and pin the composite PR gate
action to the reviewed release commit SHA rather than a moving branch or tag.

## Upgrading from v0.2.0

No command was removed. Four user-visible behaviour changes apply:

- **Typography and KPI sizing rules are now opt-in.** If your workflow relied
  on `typography.format_declaration_consistency` or the 15% KPI row-height rule
  by default, enable them explicitly via your design profile configuration.
- **Stored gate baselines moved to `vqs.gate-baseline/2`.** Existing `v1`
  baseline files must be regenerated from the base report revision under the
  head's effective style policy (`vqs gate BASE.pbip --emit-baseline ...`).
- **Compact run summaries are path-free (`vqs.run-summary/2`).** Private host
  file paths are no longer emitted in compact CLI/MCP summaries; full sealed
  receipts (`vqs.run-manifest/2` and `vqs.run-result/1`) stay in your private
  local run directory, and legacy MCP clients remain supported.
- **Composite GitHub Action replaces manual workflow wiring.** Consumer
  repositories can call `uses: analienx/visual-quality-system@<REVIEWED_SHA>`
  with `report-path` instead of maintaining a multi-step checkout/gate script.

## Published source and verification

The merged static usability stack (`WP-40`, `WP-41`, `WP-42`, `WP-43`, `WP-45`,
`WP-46`, `WP-47`, and `WP-49` protocol) landed on `main` in
[PR #182](https://github.com/analienx/visual-quality-system/pull/182) at commit
[`7993e73b9b33be9034bdf3ca2258e4bf5ac35a6b`](https://github.com/analienx/visual-quality-system/commit/7993e73b9b33be9034bdf3ca2258e4bf5ac35a6b)
with independent static reviews recorded on issues
[#149](https://github.com/analienx/visual-quality-system/issues/149),
[#170](https://github.com/analienx/visual-quality-system/issues/170)–[#172](https://github.com/analienx/visual-quality-system/issues/172),
[#174](https://github.com/analienx/visual-quality-system/issues/174)–[#177](https://github.com/analienx/visual-quality-system/issues/177),
14/14 hosted GitHub Actions checks green (Ubuntu 24.04 & Windows 2025,
Python 3.11/3.12/3.13 clean-wheel E2E, CI, oracles, and theme checks), and
hosted WP-47 consumer PR verification
([run 46660942644](https://github.com/analienx/visual-quality-system/actions/runs/46660942644),
[run 46661210447](https://github.com/analienx/visual-quality-system/actions/runs/46661210447)).

Release metadata, documentation alignment, WP-50 ledger reconciliation, and the
one-line `action.yml` `python-version: '3.12'` runner-compatibility fix were
prepared as author-side release prep and verified by full hosted CI and
clean-wheel installation checks before tagging `v0.3.0` (exact tagged commit
and `SHA256SUMS` digests are published on the
[v0.3.0 GitHub Release](https://github.com/analienx/visual-quality-system/releases/tag/v0.3.0)).

The release contains `visual_quality_system-0.3.0-py3-none-any.whl`,
`visual_quality_system-0.3.0.tar.gz`, and the
[`SHA256SUMS` manifest](https://github.com/analienx/visual-quality-system/releases/download/v0.3.0/SHA256SUMS).
Later documentation corrections do not rebuild or replace these artifacts or
move the release tag.

## Further reading

[Quickstart](https://github.com/analienx/visual-quality-system/blob/v0.10.0/docs/QUICKSTART.md) · [CLI reference](CLI.md) ·
[User guide](USER_GUIDE.md) · [Capabilities and limits](CAPABILITIES.md) ·
[Owner decisions and the PR gate](OWNER_DECISIONS_AND_PR_GATE.md) ·
[Author pilot protocol](https://github.com/analienx/visual-quality-system/blob/v0.10.0/docs/USABILITY_PILOT_PROTOCOL.md) ·
[Acceptance matrix](ACCEPTANCE_MATRIX.md) ·
[Native evidence and limits](V012_NATIVE_G_ACCEPTANCE.md) ·
[v0.2.0 release notes](RELEASE_NOTES_v0.2.0.md)
