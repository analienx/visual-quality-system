# VQS v0.4.1 — Native Desktop Readiness, Canvas Calibration & Repair Stabilization

**Published 4 December 2026.**

**Scope:** Patch release on the `v0.4.x` line addressing the six native Desktop acceptance and pipeline findings surfaced during live two-report validation of `v0.4.0`: complete multi-table data-readiness verification and cache provenance sealing, colored/dark/tall canvas calibration across regions and render comparison, Microsoft `'bool'` property encoding, per-operation repair isolation, nested Power Query M `let ... in ...` analysis, and schema-valid PBIR `visualGroup` coordinate resolution.

**Honest boundary:** **v0.4.1 claims no G2, G4, or G6 report-level acceptance of any Power BI report**, and does not replace independent human/live Desktop signoff on production reports. Live two-report native Desktop certification and Word/DOCX certification remain separate explicit gates.

<a id="what-is-new"></a>

## What is new

### 1. Complete Multi-Table Data Readiness & Cache Provenance (`vqs/powerbi/modeling.py`, `vqs/capture.py`, `vqs/repair/execute.py`)
- **Full analytical table verification:** Probes every required report-bound table (extracted recursively across nested PBIR `Column`, `Measure`, `Aggregation`, `HierarchyLevel`, and `sort_definition` expressions plus transitive local TMDL DAX dependencies) or the full live model twice via `COUNTROWS`. A populated dimension or helper table can never conceal an empty fact/analytical table.
- **Inventory cardinality reconciliation:** Whenever full-model or unscoped readiness is required, reconciles declared table count (`TableCount`/`tableCount`) against distinct valid table names, invokes read-only `table_operations List` when incomplete, and fails closed on unresolved, duplicate, malformed, or contradictory inventory. Refuses silent downgrade when a scoped port lacks `require_full_model` capability.
- **Evidence-based auxiliary classification:** Requires zero columns (`columnCount == 0`) when live metadata provides column structure; never excuses underscore-prefixed data tables (e.g. `_StagingFact`) as auxiliary.
- **Sealed `.pbi/cache.abf` carry-over:** Carries physical non-empty `.pbi/cache.abf` byte-identically into isolated candidate workspaces (refusing symlinks and keeping ephemeral `.pbi/cache/` excluded), recording SHA-256 provenance and explicit untrusted-cache labels in `repairs.json` and adopted workspaces.

### 2. Colored, Dark-Theme & Tall Canvas Calibration (`vqs/visual/canvas.py`, `vqs/visual/regions.py`, `vqs/visual/compare.py`, `vqs/review/bundle.py`)
- **Expanded measured canvas extractors:** Supports framed colored/tinted and dark-theme Desktop canvases (`desktop-framed-canvas-boundary-v1`) and tall/pillarboxed dotted boundaries (`desktop-pillarboxed-dotted-boundary-v1`) alongside light-mode horizontal dotted boundaries, while explicitly failing closed on top notification banners or missing Filters-pane dividers.
- **Bounded 1px-rounded uniform scaling end to end:** Shared `verify_canvas_scale()` and `format_effective_scale()` enforce exact or <=1px integer-rounded uniform scaling (e.g. `960x667` for `1440x1000` -> `2/3x667/1000`) consistently across canvas extraction, verified review bundles, PBIR-bound visual region crops, and before/after pixel diffing (`compare_renders()`), using independent per-axis outward rasterization (`_floor`/`_ceil`).

### 3. PBIR `visualGroup` & `parentGroupName` Coordinate Authority (`vqs/pbir.py`, `vqs/visual/composition.py`, `vqs/visual/regions.py`)
- Recognizes schema-valid PBIR `visualGroup` containers, resolves recursive `parentGroupName` canvas-space offsets for nested groups, propagates hidden-group ancestry (`effective_hidden`), excludes non-rendered group containers from visual crops, and fails closed on rotated, cyclic, or dangling groups.

### 4. Microsoft `'bool'` Property Encoding & Per-Operation Repair Isolation (`vqs/powerbi/author/compile.py`, `vqs/coordinator.py`)
- Accepts Microsoft PBIR `'bool'` property schema encoding in the metadata compiler gate so valid boolean repairs (such as slicer title toggles) compile without false `unsupported_property_schema` blocks.
- Partitions repair plans via `compile.partition_plan()` so one uncompilable or blocked operation is isolated into `held_operations` instead of blocking unrelated valid repairs in the same run.

### 5. Recursive Nested Power Query M `let ... in ...` Analysis (`vqs/powerbi/cycles.py`)
- Recursively analyzes nested `let ... in ...` scopes in TMDL M queries so inner step bindings do not produce false outer dependency cycles or miss real inner cycles.

<a id="published-source-and-verification"></a>

## Published source and verification

- **Stabilization PR merged:** [PR #190](https://github.com/analienx/visual-quality-system/pull/190) (merged into `main` at [`b5c0040`](https://github.com/analienx/visual-quality-system/commit/b5c0040), HEAD [`5fdb999`](https://github.com/analienx/visual-quality-system/commit/5fdb999)).
- **Independent review & CI verification:**
  - Three independent GPT-6.2 stabilization review passes verified `S41-02`, `S41-03`, cache provenance, boolean encoding, repair isolation, nested `let`, and narrowed the final `S41-01` inventory reconciliation correction in `5fdb999`.
  - Hosted GitHub Actions CI on `5fdb999`: **14/14 jobs passed** across Ubuntu & Windows Python 3.11–3.13 (`test` matrix, 6/6 cross-platform `Installed wheel` clean-venv E2E, `oracles`, real Microsoft CLI `probe` on Ubuntu & Windows, and `approved-theme-library`), **0 Ruff errors**.

<a id="limits--read-this-before-relying-on-the-release"></a>

## Limits — read this before relying on the release

- **No G2, G4, or G6 report acceptance is claimed.** Green CI and synthetic/unit tests do not self-certify live Power BI Desktop rendering, data parity, or interactive behavior on arbitrary customer reports.
- **Live two-report native Desktop acceptance remains a separate explicit gate** to be run against the released `v0.4.1` wheel.
- **Cross-revision screenshot reuse stays conservative by default:** Without a live modeling port emitting an allowlisted `vqs.data-snapshot-attestation/1` and a Bridge-measured runtime viewport, `plan_capture` falls back to `full_capture`.
- **Standalone `vqs visual-qa` / `vqs_visual_qa` are diagnostic:** Current-runtime visual acceptance requires trusted coordinator capture proof via `vqs run` / `vqs fix`.
- **Word/DOCX** remains an independently gated optional component, outside the Power BI-first release scope.
- Prior release tags (`v0.4.0`, `v0.3.0`, `v0.2.0`, `v0.1.2`, `v0.1.1`, `v0.1.0`) and their published assets remain untouched.
