# Visual Quality System `v0.4.0` — Draft Release Notes

> **Status:** Draft prepared on `work/v04-intelligent-visual-qa` (`WP-51`–`WP-55`). Final release tagging and publishing require independent code review approval, live Power BI Desktop verification on at least two unrelated reports (G0–G4 + G6), and explicit owner authorization. Synthetic/offline benchmark results do not replace live Desktop acceptance.

## Highlights: Capture Once, Analyze Intelligently

`v0.4.0` introduces a coordinated three-stage visual-quality funnel accessible from Python (`run_visual_qa`), CLI (`vqs visual-qa`), and MCP (`vqs_visual_qa`):

1. **Coordinated Visual QA orchestrator (`vqs/visual/qa_orchestrator.py`, `vqs/pipeline.py`, `vqs/cli.py`, `vqs/mcp/`):**
   - Single-call execution (`vqs visual-qa` CLI / `vqs_visual_qa` MCP tool) wiring capture planning, G0 spacing/fidelity, verified-crop Pixel QA v2, intersection occlusion, state-diff regression checking, suspect routing, actual-model-keyed review caching, targeted specialists, unified finding deduplication, and objectively verified spacing repair planning.
   - Explicit stage `coverage` reporting (`executed_stages`, `not_run_stages`, `blocked_stages`); missing or uncalibrated evidence is never classified as clean visual acceptance.

2. **Fail-closed change-impact capture planner & actual-model review cache (`vqs/capture_plan.py`, `vqs/capture.py`, `vqs/review/bundle.py`, `vqs/review/cache.py`):**
   - Computes `global_fingerprint` + per-page `page_fingerprint` (`vqs.page-fingerprints/1`) binding PBIR source, themes/`StaticResources`, semantic model, scale, runtime `viewport`, Desktop/Bridge versions, interaction state, readiness, and a required 64-hex `data_snapshot_sha256`.
   - **Strict freshness guarantee:** A `COUNTROWS` readiness probe alone never authorizes screenshot reuse. Missing or changed `data_snapshot_sha256` (even with identical row counts), changed `viewport`, theme/model edits, or tampered baselines fail closed to full capture.
   - `bundle.verify()` validates `page_provenance` against `page_fingerprints`, rejects self-referential bundle lineage, and requires verified `data_snapshot_sha256` on carried pages.
   - `ReviewDeduplicationCache` (`vqs.review-cache/2`) binds exact `(image_sha256, crop_sha256, specialist, prompt_version, prompt_sha256, task context, actual_model, effort)` so fallback models can never pollute a different requested model's cache slot.

3. **Deterministic spacing, grid, design-system & source-fidelity audit (`vqs/visual/spacing_audit.py`, `vqs/visual/composition.py`):**
   - `vqs spacing-audit` checks page margins, `1..8px` edge drift, **horizontal row AND vertical column** gutters, peer sizing, `visualGroup` spacing, declared container padding, modal design-system drift, hardcoded `valueAxis` clipping live bounds, title-vs-format currency/unit contradictions, and positive-inclusion filter-year mismatches (skipping `Not` / excluded filters).
   - Automatically reads sibling TMDL `formatString` declarations and explicitly reports `fidelity_coverage` (`unchecked_fidelity_rules`) when live DAX bounds are not supplied.

4. **Pixel QA v2, z-order occlusion & fail-closed state diffing (`vqs/visual/pixel_quality.py`, `vqs/visual/state_diff.py`):**
   - Single-pass measurements over verified PBIR crops: header-to-body gap & body margins, type-aware padding skew (`0.22` for charts/tables), edge-clipping perimeter scan, composed local WCAG contrast, error-banner/`(Blank)` detection, and table scrollbar / trailing dead-column detection.
   - `audit_intersections()` uses z-order, transparency, containment, visual roles, and overlap pixels so opaque foreground shapes covering a chart (even with zero pixel transitions) are flagged as `rendered_occlusion_suspect`.
   - `diff_visual_states()` fails closed as `blocked` on empty crops or missing expected cross-filter targets (never `clean`).

5. **Targeted specialists, unified findings & objectively verified spacing repairs (`vqs/review/specialists/`, `vqs/visual/risk.py`, `vqs/review/findings.py`, `vqs/repair/spacing_repair.py`):**
   - 9 narrow target-crop specialists (`kpi_clipping`, `table_matrix_overflow`, `chart_plot_occupancy`, `padding_asymmetry`, `text_clipping`, `legibility_contrast`, `occlusion_conflict`, `broken_visual_state`, `interaction_response`), with unexpectedly frozen visuals routed directly to `interaction_response`.
   - `solve_spacing_repairs()` handles both horizontal and vertical gutter equalization, preserves right/bottom anchors, enforces in-canvas & non-increasing-overlap invariants, and re-audits candidate geometry in memory to reject any edit that worsens or fails to strictly reduce layout findings.
   - Synthetic benchmark (`tests/test_visual_qa_benchmark.py`) records actual Bridge CLI screenshot call counts alongside precision/recall controls on the seeded synthetic corpus.
