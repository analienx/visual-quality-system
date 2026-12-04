# VQS v0.4.0 — Intelligent Visual QA, Spacing & Padding Audit, and Trusted Runtime Gating

**Published 4 December 2026.**

**Scope:** Power BI static source triage, deterministic spacing/padding/margin/design-system auditing and constrained candidate repair, change-impact capture planning with verified fingerprint lineage, rendered Pixel QA v2, z-order occlusion detection, fail-closed state diffing, targeted visual specialist routing with review deduplication caching, and an authoritative coordinator visual QA gate with process-bound capture proofs across CLI (`vqs`) and MCP (`vqs-mcp`, 11 tools).

**Honest boundary:** **v0.4.0 claims no G2, G4, or G6 report-level acceptance of any Power BI report**, and does not replace independent human/live Desktop signoff on production reports. Live two-report native Desktop certification and Word/DOCX certification remain separate explicit gates.

<a id="what-is-new"></a>

## What is new

### 1. Authoritative Coordinator Visual QA Gate & Trusted Capture Proof (`vqs/coordinator.py`, `vqs/capture_plan.py`, `vqs/visual/qa_orchestrator.py`, `vqs/pipeline.py`, `vqs/cli.py`, `vqs/mcp/`)
- **Single authoritative runtime verdict:** `vqs run` and `vqs fix` execute the full intelligent visual QA funnel (`run_visual_qa`) inside `_handoff_stage` and seal `visual-qa.json` and `capture-receipt.json` into the run directory. Visual QA exceptions, blocked findings, specialist provider/budget blocks, missing mandatory evidence, or failed unified visual findings always block or fail `handoff` and the final coordinator verdict — never silently falling back to `pass`.
- **In-process trusted capture proof (`CoordinatorCaptureProof`):** Eliminates boolean freshness flags (`bundle_freshly_captured`) and refuses plain dicts or self-minted receipts (`capture_receipt_untrusted_issuer`). Runtime freshness (`current_runtime_fresh`) is established solely by an in-process HMAC-bound proof issued by `coordinator._handoff_stage` after verifying the passed capture stage's exact `capture-manifest.json` bytes, source digest, positive Desktop PID, run/stage identity, and original capture timestamp (adopted evidence preserves its original timestamp).
- **Mandatory full-page & required check coverage:** Reuses typed observation validation (`validate_observations`) across every entry path (both standard coordinator and standalone `run_visual_qa`), enforcing `PAGE_COMPOSITION_CHECKS` (`page_hierarchy`, `cross_visual_balance`, `global_glitches`) or the equivalent 7-check legacy sweep (`CHECKS`). Empty, partial-page, malformed, duplicate, or arbitrary-check observations always block acceptance and never set `page_sweep_covered=True`. Source-bound PBIR inventory verification (`verify_neutral_observations`) preserves valid `table_matrix_overflow=not_applicable` on matrix-free pages (counted as verified N/A coverage, neither inflated into `pass` nor emitted as a defect) while blocking invalid `not_applicable` claims.
- **Runtime spacing repair loop & public CLI/MCP surfaces:**
  - New `vqs spacing-audit` command for deterministic PBIR spacing, alignment, gutter, design-system, and source-fidelity auditing.
  - New `vqs visual-qa` CLI command and `vqs_visual_qa` MCP tool (bringing `vqs-mcp` to **11 tools**) for diagnostic/offline execution of the full intelligent QA funnel.
  - Public `--specialist-provider` (`specialist_provider` in MCP) across `vqs run`, `vqs fix`, and `vqs visual-qa`, plus `--reviewer` on `vqs fix` (including built-in `--reviewer muse:page_composition` and `--specialist-provider muse:high:<model>` shorthands, opt-in via `VQS_ALLOW_VISION_UPLOAD=1`).
  - In runtime `repair` scopes (`desktop` / `release`), `propose` automatically synthesizes verified spacing repairs (`build_spacing_plan`), `baseline_capture` seals `baseline-bundle`, and `recapture` forwards `baseline_bundle`, `affected_pages`, and `modeling`. Static `scope="static"` preserves static-only and owner-decision gating untouched.

### 2. Change-Impact Capture Planning, Live Viewport Measurement & Verified Lineage (`vqs/capture_plan.py`, `vqs/capture.py`, `vqs/review/bundle.py`, `vqs/review/cache.py`)
- Computes deterministic global and per-page fingerprints from PBIR source, static resources/themes, referenced semantic model, and runtime capture state.
- **Conservative fail-closed cross-revision reuse:** Cross-revision screenshot reuse requires an independently attested `data_snapshot_attestation` (`vqs.data-snapshot-attestation/1`) from a live modeling port using an allowlisted method (`dax-model-table-checksums-v1` or `tabular-metadata-and-table-checksums-v1`) with fresh UTC timestamps, verified pre- and post-capture against PID, model, and source digest. Unallowlisted methods, stale/future-skewed timestamps, standalone caller dicts, bare 64-hex tokens, and `COUNTROWS`-only probes fail closed to `full_capture`.
- **Live runtime viewport measurement:** Only a live runtime viewport reported by Desktop Bridge `status` qualifies for incremental reuse planning (never caller hints or copied baseline viewports); missing live viewports force `full_capture`, and post-capture viewport drift blocks before writing `capture-manifest.json`.
- **Multi-hop parent lineage authority:** `validate_page_provenance()`, `bundle.verify()`, and baseline loading refuse unverified multi-hop parent chains (`lineage_status == "parent_bundle_unverified"` -> forced `full_capture` with 0 reused pages) unless parent bundles are explicitly supplied and verified.
- **Model-bound review cache (`vqs.review-cache/2`):** Binds exact `(image_sha256, crop_sha256, specialist, prompt_version, prompt_sha256, task context, actual_model, effort)` so fallback models never pollute a different requested model's cache slot.

### 3. Deterministic Spacing, Design-System & Source-Bound Fidelity Audit (`vqs/visual/spacing_audit.py`, `vqs/visual/composition.py`, `vqs/repair/spacing_repair.py`)
- Audits page margins, `1–8px` edge alignment drift, **horizontal row AND vertical column** gutters, peer visual sizing, `visualGroup` spacing, declared container padding, modal design-system drift, hardcoded `valueAxis` clipping live bounds, title-vs-format currency/unit contradictions, and positive-inclusion filter-year mismatches (skipping `Not`/excluded filters).
- Reports per-visual `fidelity_coverage` distinguishing source-bound checks (`tmdl_local_source_bound` / `source_bound_modeling_port`) from caller-supplied unbound overrides (`unattested_applicable_count`), blocking mandatory `source_fidelity_provenance` whenever applicable checks lack source-bound provenance, and preserving `static_status="unknown"` when layout geometry is unknown.
- **Constrained spacing repair solver (`solve_spacing_repairs`):** Compares per-finding identity, severity rank, and discrepancy magnitude (vetoing same-count regressions or newly introduced findings), enforces minimum safe dimensions (`width >= 40`, `height >= 24`), classifies `policy_mandated` vs `advisory` edits, sets `net_improvement_verified = False` when no edits are applied, and records `rendered_verification_status = "pending_affected_page_recapture"` until affected pages are recaptured and verified.

### 4. Pixel QA v2, Z-Order Occlusion & Fail-Closed State Diffing (`vqs/visual/pixel_quality.py`, `vqs/visual/state_diff.py`)
- Single-pass pixel measurements over PBIR-calibrated crops: header-to-body gap and body margins, type-aware padding skew (`0.22` for charts/tables), edge-clipping perimeter scan, composed local WCAG contrast, error-banner/`(Blank)` detection, and table scrollbar / trailing dead-column detection.
- `audit_intersections()` evaluates z-order, transparency, containment, visual roles, and overlap pixels so opaque foreground shapes covering a chart (even with zero pixel transitions) are flagged as `rendered_occlusion_suspect`.
- `diff_visual_states()` fails closed as `blocked` on empty crops or missing expected cross-filter targets (never `clean`).

### 5. Targeted Visual Specialists & Complete Verdict Propagation (`vqs/review/specialists/`, `vqs/visual/risk.py`, `vqs/review/findings.py`, `vqs/review/adaptive_port.py`)
- 9 narrow target-crop specialists (`kpi_clipping`, `table_matrix_overflow`, `chart_plot_occupancy`, `padding_asymmetry`, `text_clipping`, `legibility_contrast`, `occlusion_conflict`, `broken_visual_state`, `interaction_response`), routing unexpectedly frozen visuals to `interaction_response`.
- Task-specific `specialist_task_coverage` when paired with a verified whole-page sweep (`page_sweep_covered=True`), while standalone specialist runs continue emitting `specialist_review_coverage: blocked`.
- `unify_findings()` propagates specialist provider failures, budget skips, empty/malformed page-composition observations, and downgraded specialist checks (`scroll_access`, `row_total_visibility`), ensuring incomplete or blocked coverage always results in `status="blocked"`.

<a id="published-source-and-verification"></a>

## Published source and verification

- **Feature stack merged:** [PR #186](https://github.com/analienx/visual-quality-system/pull/186) (`WP-51`–`WP-55`, authored by Gemini 4 Neon, merged into `main` at [`099a270`](https://github.com/analienx/visual-quality-system/commit/099a270)).
- **Independent code review campaign (GPT-6.2):** Six consecutive independent adversarial reviews on PR #186 reduced open P1 findings from 4 -> 4 -> 3 -> 2 -> 1 -> **0**, culminating in **Independent code acceptance: PASS** at `b36c3a3` ([Review #6185811658](https://github.com/analienx/visual-quality-system/pull/186#pullrequestreview-6185811658)).
- **Automated test & CI verification:**
  - Focused v0.4.0 + reviewer + matrix-applicability + Muse suite: **97/97 passed**, **0 Ruff errors**.
  - Hosted GitHub Actions CI: **14/14 jobs passed** across Ubuntu & Windows Python 3.11–3.13 (`test` matrix, cross-platform `Installed wheel` clean-venv E2E, `oracles`, real Microsoft CLI `probe` on Ubuntu & Windows, and `approved-theme-library`).

<a id="limits--read-this-before-relying-on-the-release"></a>

## Limits — read this before relying on the release

- **No G2, G4, or G6 report acceptance is claimed.** CI green and static/synthetic test passes do not certify live Power BI Desktop rendering, data parity, or interactive behavior on arbitrary customer reports.
- **Live two-report native Desktop acceptance remains a separate explicit gate:** Production screenshot-count reductions and live Desktop before/after validation on two unrelated reports remain to be completed separately from the automated CI release build.
- **Cross-revision screenshot reuse stays conservative by default:** Without a live modeling port emitting an allowlisted `vqs.data-snapshot-attestation/1` and a Bridge-measured runtime viewport, `plan_capture` intentionally falls back to `full_capture`.
- **Standalone `vqs visual-qa` / `vqs_visual_qa` are diagnostic:** Current-runtime visual acceptance requires trusted coordinator capture proof via `vqs run` / `vqs fix`.
- **Dark-theme canvas extraction:** `desktop-dotted-page-boundary-v1` targets Power BI Desktop's light-mode outer canvas boundaries; dark-theme outspace/pane captures fail closed (`canvas_review: blocked`) rather than accepting uncalibrated raw Desktop windows.
- **PBIR visual groups:** Schema-valid PBIR `visualGroup` containers remain tracked for full VQS inventory support in a follow-up update.
- **Word/DOCX** remains an independently gated optional component, outside the Power BI-first release scope.
- Prior release tags (`v0.3.0`, `v0.2.0`, `v0.1.2`, `v0.1.1`, `v0.1.0`) and their published assets remain untouched.
