# Visual Quality System `v0.4.0` — Draft Release Notes

> **Status:** Draft prepared alongside `work/v04-intelligent-visual-qa` (`WP-51`–`WP-55`). Final release tagging and publishing require independent verification and owner approval; static/synthetic benchmark proof does not substitute for live Desktop G2/G4/G6 acceptance.

## Highlights: Capture Once, Analyze Intelligently

`v0.4.0` redesigns VQS's visual-quality pipeline around a three-stage funnel over a single verified capture:

1. **Change-impact capture planning & review deduplication (`vqs/capture_plan.py`, `vqs/review/cache.py`):**
   - Computes deterministic `global_fingerprint` (report config, theme/`StaticResources`, semantic model, scale, viewport, Desktop/Bridge version, interaction state, and data readiness) plus per-page `page_fingerprint` (`vqs.page-fingerprints/1`).
   - New `vqs plan-capture <report> [--baseline-bundle <dir>]` CLI command and `--baseline-bundle` flag on `vqs capture`:
     - Single-page PBIR edits re-capture **only** affected pages via `powerbi-desktop screenshot <page_id>` and carry forward cryptographically verified unchanged pages with explicit `page_provenance` (`carried_from_bundle_sha256`, `page_fingerprint`, `sha256`).
     - Any global change (theme, semantic model, data readiness, scale, Desktop/Bridge version, or interaction state) or tampered/unverified baseline fails closed and forces a full capture—stale captures are never silently reused.
   - `ReviewDeduplicationCache` (`vqs.review-cache/1`) deduplicates specialist vision calls by exact `(image_sha256, crop_sha256, specialist, prompt_version, model_id, effort)` with tamper-checked persistence.

2. **First-class deterministic spacing, grid, design-system & source-fidelity audit (`vqs/visual/spacing_audit.py`, `vqs/visual/composition.py`):**
   - New `vqs spacing-audit <report> [--policy <json>]` CLI command (`vqs.spacing-audit/1`):
     - **Outer layout (exact rational geometry):** page outer margins & symmetry, near-miss edge alignment drift (`1..8px`), horizontal row gutter consistency & tight gaps (`< 6px`), peer card/panel sizing consistency, and `visualGroup` sibling spacing.
     - **Internal declared padding:** peer container padding consistency and zero-padding warnings on bordered/filled frames.
     - **Design-system drift:** modal style profiler per visual role (title font family/size, border/radius/drop-shadow, label display units & precision).
     - **Source-to-data fidelity:** hardcoded `valueAxis.start`/`end` clipping live DAX bounds (`fail`), title-vs-measure currency/unit contradictions (`fail`), and title-vs-filter stale hardcoded years.
   - **Policy vs. review discipline:** Explicit source-bound `vqs.spacing-policy/1` rules emit `severity: "fail"` (`source_policy_violation`); without a policy, layout/style signals emit `severity: "review"` (`measured_source_signal`) so centered KPIs and intentional asymmetric layouts produce **0% false auto-fails**.

3. **Pixel QA v2, intersection occlusion & slicer/bookmark state diffing (`vqs/visual/pixel_quality.py`, `vqs/visual/state_diff.py`):**
   - Single-pass measurements over already-decoded PBIR target crops (zero third-party runtime dependencies):
     - Header/title-to-body gap & body-only margin profiles (`title_to_body_gap_fraction`, `body_*_margin_fraction`, `declared_vs_rendered_padding_px`).
     - Visual-type-aware default padding skew thresholds (`0.22` for cartesian charts/tables vs. forgiving centered card/KPI handling).
     - **Edge clipping perimeter scan** (`edge_clipping_review`) detecting foreground strokes touching visual boundaries while ignoring full 4-sided container borders.
     - **Composed local rendered contrast** (`low_rendered_contrast_review`) measuring WCAG luminance directly against each stroke's local pixel halo (covers transparent cards, gradients, inside-bar labels, and conditional formatting).
     - **Broken-visual / error-banner / `(Blank)` detector** (`broken_or_placeholder_visual_review`) catching non-blank error boxes that escape all-white checks.
     - **Table/matrix scrollbar & trailing dead-column detection** (`table_scrollbar_detected_review`, `table_trailing_dead_space_review`).
   - `audit_intersections()` (`vqs.intersection-occlusion-audit/1`) inspects only `layout_graph` overlap boxes to separate benign decorative background cards from genuine colliding content.
   - `diff_visual_states()` (`vqs.visual-state-diff/1`) compares per-visual crops across slicer/bookmark states to flag unexpectedly frozen visuals and newly introduced blank/clipped regressions.

4. **Targeted multi-pass specialists & unified finding deduplication (`vqs/review/specialists/`, `vqs/visual/risk.py`, `vqs/review/adaptive_port.py`, `vqs/review/muse.py`, `vqs/review/findings.py`):**
   - Added 6 narrow target-crop specialists (`chart_plot_occupancy`, `padding_asymmetry`, `text_clipping`, `legibility_contrast`, `occlusion_conflict`, `broken_visual_state`) alongside `kpi_clipping` and `table_matrix_overflow`, all wired through `MuseHighSpecialist`.
   - `route_suspects()` routes **only** deterministically flagged visuals to specialists; `MuseVisionReviewer(mode="page_composition")` offers a slim 3-check whole-page sweep (`page_hierarchy`, `cross_visual_balance`, `global_glitches`).
   - `unify_findings()` (`vqs.unified-findings/1`) merges overlapping detections per `(page_id, visual_id, category, subtype)` with explicit `evidence_basis` (`source_policy_violation`, `corroborated_source_and_pixel`, `measured_source_signal`, `measured_pixel_signal`, `vision_specialist_observation`).

5. **Constrained spacing repair & accuracy benchmark (`vqs/repair/spacing_repair.py`, `tests/test_visual_qa_benchmark.py`):**
   - `build_spacing_plan()` emits preconditioned, allowlisted `vqs.repair-plan/1` scalar edits (`spacing.adjust`, `chart.resize`) for disposable candidates only, enforcing strict in-canvas and non-increasing-overlap invariants (holding unsafe adjustments instead of damaging neighbors).
   - Seeded corpus benchmark verifies **0% auto-fail false positives** across clean executive, centered KPI, asymmetric hero, and dark-theme layouts, **100% recall** across 10 seeded defect categories, **>= 66.7% screenshot reduction** on single-page edits, and **0% stale-capture reuse**.
