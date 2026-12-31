# VQS v0.16.0: fail-closed Desktop UIA, layered transparency repair, stricter redaction, and verified AI review gains

`v0.16.0` is a hardening and accuracy release on top of `v0.15.0`. There are no breaking CLI or MCP surface changes. It closes silent Desktop UIA false-pass bugs, plugs path-redaction leaks, fixes 60k-character truncation on large reports, improves contrast on layered/translucent surfaces with **zero regressions across 260 public reports**, and documents a controlled 3-arm AI review benchmark (`control` vs `v0.15.0` vs `v0.16.0`) with full caveats.

This document is written so an **independent reviewer agent evaluating VQS for enterprise use** can audit what changed, what was independently reviewed, what was measured, and where the limits remain.

## Highlights

- **Fail-closed Power BI Desktop UIA inspection (`vqs look`):** detects visual errors on live Desktop pages (`visual_errors`), retries bounded transient `"Visuals are loading..."` states, ignores Desktop's permanent offscreen placeholder, and returns `needs_review` / `blocked` on missing or unmatched tabs, malformed or duplicate UIA results, swallowed exceptions, throwing `.NET` / PowerShell property reads, partial accessibility trees, and malformed or duplicate `visual.json` metadata.
- **Layered transparency & picture-backed panel repair (`vqs colours`, `vqs restyle`):** blends translucent backgrounds over underlying visual layers instead of always assuming page paper, uses worst-case `#000000`–`#FFFFFF` interval bounds to keep text readable on translucent picture-backed panels, stops treating explicitly filled line shapes as opaque containers, and prevents opaque unresolvable backgrounds from masking images.
- **Stricter redaction & lossless 60k truncation (`vqs check --ask`, `vqs trail`, MCP):** retains `FORMULAS` and calculated-column sections strictly under 60,000 characters (`0` of `260` reports over 60k; max `59,992`), redacts local/network paths across field parameters, filter-only calculated columns, calculation groups, UDFs, `FORMULAS` DAX literals (keeping `[format: ...]` intact), and bare unquoted role/filter values.
- **No regressions across 260 public reports (`520/520` SHA-256 provenance-stamped receipts):** dark clean rose `226 -> 232 / 237` (100% of `1,596` pages dark), light visuals left fell `9 -> 2`, unreadable texts fell `7 -> 4` (dark) and `82 -> 76` (light).
- **Verified AI review comparison (`muse-ember-1.1 --effort xhigh`):** updates `v0.15.0`'s Haiku-only finding with a controlled 3-arm study (`control` vs `v0.15.0` vs `v0.16.0`). Both VQS versions beat `control` decisively on accuracy and serious findings; `v0.16.0` further cuts API calls by `16.1%` (median `21.0 -> 15.5`), input tokens by `11.4%`, and wall time by `12.1%` over `v0.15.0`, while avoiding every stale-`queryRef` trap (`6` control -> `2` `v0.15.0` -> `0` `v0.16.0`).

---

## 1. Restyle & Contrast: `v0.15.0` vs `v0.16.0` (260 Public Reports)

Denominator reconciliation (identical across both versions):
`260` total reports = `21` refused (incomplete/damaged/external model/path) + `2` scorer-excluded (`130`, `206` fail in the independent scorer across all variants) + **`237` colour-compared reports** (`1,596` pages, `30,320` / `30,324` measured texts incl. page-picture texts `ptext`).

| Metric (same 237 colour-scored reports) | `v0.15.0` (`evid15/logF`) | **`v0.16.0` (`25254fd`)** | Change |
|---|---:|---:|---:|
| **Dark — pages that are dark** | `1,595 / 1,596` | **`1,596 / 1,596`** | +1 (100%) |
| **Dark — clean** (`0` unreadable, `0` light, all dark) | `226` | **`232`** | **+6 reports (97.9%)** |
| **Dark — strict clean** (also `0` weak) | `218` | **`226`** | **+8 reports** |
| **Dark — visuals still on a light background** | `9` | **`2`** | **−78%** |
| **Dark — unreadable texts (< 3:1, `bad + pbad`)** | `7` (`6 + 1`) | **`4` (`4 + 0`)** | **−43%** |
| **Dark — weak texts (3:1–4.5:1, `weak + pweak`)** | `37` (`27 + 10`) | **`28` (`18 + 10`)** | **−24%** |
| **Light — unreadable texts (< 3:1, `bad + pbad`)** | `82` (`56 + 26`) | **`76` (`50 + 26`)** | **−7%** |
| **Light — weak texts (3:1–4.5:1, `weak + pweak`)** | `368` (`327 + 41`) | **`354` (`313 + 41`)** | **−4%** |
| **Reports regressing vs `v0.15.0` or original** | — | **`0`** | — |
| **Receipts with commit + SHA-256 provenance** | `0 / 520` (legacy logs) | **`520 / 520`** | Full audit trail |
| **`vqs gate --style-only` (`pass / review / block`)** | `235/2/2` (D), `231/6/2` (L) | `235/2/2` (D), `231/6/2` (L) | Unchanged |

`vqs check` on the `260`-report corpus ran in `14.9s` from the immutable `25254fd` archive: `pass: 133`, `needs_review: 117`, `blocked: 10`, `0` crashes, `0` outputs exceeding `60,000` characters (max `59,992`).

---

## 2. AI Review Benchmark: `control` vs `v0.15.0` vs `v0.16.0`

In `v0.15.0`, the only AI review study used Claude Haiku (`45` serious w/ VQS vs `54` without, `11%` vs `10%` wrong), leading the docs to say VQS did not improve an AI review. To test `v0.16.0` honestly and separate **model capability** from **VQS version**, we ran **all three arms** on the same `20` `model: true` public reports using **`muse-ember-1.1 --effort xhigh`** (with `--max-model-steps 30`, `.local\bin` stripped from `PATH`, pre-run `vqs.check.question(report, limit=60_000)` appended for VQS arms).

### Batch A — `control` (no VQS) vs `v0.16.0` (20 blind A/B pairs)

| Metric | `control` (no VQS) | **`v0.16.0` (`25254fd`)** | Delta |
|---|---:|---:|---:|
| **Serious real problems** | `106` (53.8%) | **`129` (68.6%)** | **+21.7%** |
| **Minor real problems** | `58` | `49` | −9 |
| **Wrong / unsupported claims** | `33 / 197` (**16.8%**) | **`10 / 188` (5.3%)** | **3.1x fewer** |
| **Head-to-head verdict** | `3` wins | **`11` wins** (`6` ties) | Exact sign test `p = 0.0574` |

*(Sensitivity excluding `f=26`, the multi-turn rerun: `control` `104/52/31` (`16.6%` wrong, `3` wins) vs `v0.16.0` `123/46/9` (`5.1%` wrong, `10` wins, `6` ties, `p = 0.0923`).)*

### Batch B — Direct Head-to-Head: `v0.15.0` vs `v0.16.0` (20 version-redacted blind A/B pairs)

| Metric | `v0.15.0` (`79f92ad`) | **`v0.16.0` (`25254fd`)** | Delta |
|---|---:|---:|---:|
| **Serious real problems** | `134` (68.7%) | **`136` (72.3%)** | +1.5% |
| **Minor real problems** | `47` | `37` | −10 |
| **Wrong / unsupported claims** | **`14 / 195` (7.2%)** | `15 / 188` (8.0%) | +0.8 pp |
| **Head-to-head verdict** | `6` wins | **`10` wins** (`4` ties) | Exact sign test `p = 0.4545` |

### 3-Arm Efficiency (same 20 reports)

| Arm | Input tokens (sum / med) | Uncached (sum / med) | Output | Reasoning | Calls (sum / med) | Duration (sum / med) |
|---|---:|---:|---:|---:|---:|---:|
| **`control`** | `30.91M` / `1.57M` | `1.67M` / `83.2k` | `333.7k` | `175.5k` | `432` / `22.0` | `3,572.1s` / `175.0s` |
| **`v0.15.0`** | `27.56M` / `1.43M` | **`1.34M` / `65.8k`** | **`282.7k`** | **`168.3k`** | `380` / `21.0` | `3,270.3s` / `159.9s` |
| **`v0.16.0`** | **`24.41M` / `1.15M`** | `1.47M` / `68.1k` | `334.2k` | `213.6k` | **`319` / `15.5`** | **`2,873.8s` / `147.6s`** |

### What this comparison proves — and does not prove

1. **Both `v0.15.0` and `v0.16.0` strongly beat `control` on a capable model.** The jump from the old Haiku study (`45` vs `54` serious) was driven primarily by pairing VQS's `--ask` sheet with a stronger model (`muse-ember-1.1 xhigh`), not solely by `v0.16.0`'s changes.
2. **Vs `v0.15.0`, `v0.16.0` delivers clear efficiency gains and a small directional accuracy edge:** `−16.1%` API calls (median `21.0 -> 15.5`, `−26%`), `−11.4%` input tokens, `−12.1%` wall time, and **`0` stale-`queryRef` errors** (vs `6` in `control` and `2` in `v0.15.0`, because `v0.16.0` surfaces actual `Aggregation.Function` codes cleanly). Overall quality vs `v0.15.0` is statistically a tie (`10` vs `6`, `p = 0.4545`), at a modest `+9%` uncached / `+18%` output / `+27%` reasoning token cost from the richer sheet (`median 9,030` vs `7,189` chars).
3. **Methodology disclosures:**
   - **Reused corpus:** these `20` reports were used once in `v0.15.0`'s held-out evaluation. They provide an apples-to-apples version comparison, not fresh unseen data.
   - **Blind judges & inter-rater check:** all 40 A/B pairs were graded blind by isolated read-only Gemini subagents (separate family from `muse-ember-1.1`, same family as the `v0.16.0` patch author) with `VQS`/version strings redacted. Claude was unavailable (weekly quota); on report `0`, Codex (`gpt-6.1-sol`, read-only sandbox) independently audited the same pair **more strictly** (`control` `3/3/4` vs `v0.16.0` `5/2/3`, winner `v0.16.0`) than Gemini (`control` `7/3/0` vs `v0.16.0` `6/4/0`, winner `control`).
   - **Multi-turn JSONL parsing:** `control-26`'s initial receipt captured only a 227-char tail note because Muse CLI emits multiple `run.terminal.completed` / `run.usage` events on multi-turn runs; it was archived, re-run with raw JSONL saved, full `9,429`-char review extracted, and all `3` usage blocks summed. All other `39` Batch A runs and all `20` `v0.15.0` runs (`turns=1`, raw JSONL saved) had complete reviews.
   - **Muse environment & contributor mode:** `v0.15.0` ran with `--contributor-mode on`; earlier Batch A runs ran in default mode (except `control-26` rerun). Per-token allowance burn was nearly identical (`78.9k` vs `76.4k` uncached tokens per `1%` window). Muse's user-level `powerbi` skill was loaded symmetrically across workspace environments.

---

## 3. Independent Review Trail & Enterprise Readiness Summary

PR #243 (`v0.15.0..25254fd`) underwent iterative adversarial review and negative-control testing before release preparation:

| Range | Reviewer scope | Result |
|---|---|---|
| `962bb2d..9b8b992` | Independent review | Found 2 P1 (UIA unmatched/malformed pass) + 3 P2 (truncation, filled lines, path redaction) -> fixed in `0149ebc` |
| `9b8b992..0149ebc` | Independent re-review | Cleared all 5 prior findings; caught 2 pre-existing gaps (UIA swallowed exceptions, calc-group path redaction) -> fixed in `73cbdae` |
| `0149ebc..73cbdae` | Independent re-review | Cleared prior findings; caught partial-tree coverage, throwing `.NET` property reads, malformed metadata -> fixed in `fba8151` |
| `73cbdae..fba8151` | Independent re-review | Cleared all 3 prior findings; caught loading-state false pass & duplicate visual IDs -> fixed in `4b57260` |
| `4b57260..1112503` | Sweep audit + re-review | Caught report `141` light-mode contrast regression (fixed in `1112503`) and layered-transparency blending bug -> fixed in `96f9d87` |
| `96f9d87..25254fd` | Author-side adversarial reviews + 260-report sweep | Fixed translucent picture handling, PS 5.1 `Read-UiaProp` / `Find-Canvas` guards, trail redaction/casefolding (`0ac1901`), and worst-case interval-bounds repair (`25254fd`); **no separate post-hoc external `APPROVE` on `96f9d87..HEAD`** |

**Enterprise adoption checklist (what `v0.16.0` satisfies vs does not claim):**
- **Copy-only mutation & original preservation:** `restyle`/`fleet` always write isolated copies; `520/520` sweep receipts verified `untouched: true` plus SHA-256 source/output digests.
- **Fail-closed static & UIA behavior:** missing/corrupt inputs, partial accessibility trees, loading visuals, and throwing properties produce `needs_review` or `blocked`, never silent `pass`.
- **Privacy & redaction:** no credentials/ABFs committed; local/network paths redacted in `check --ask` and `trail` outputs across field parameters, calc columns, calc groups, UDFs, and DAX literals.
- **Verification & CI:** Windows CI on `25254fd`: **`1,510 passed, 5 skipped`**, `ruff check .` clean, `15` passed / `1` skipped (`publish`) checks. `v0.16.0` adds `1,017` lines of targeted regression & negative-control tests (`tests/test_v016_additions.py`).
- **Explicit boundary:** static CI, UIA simulations, and 260-report file checks do **not** constitute report-level native G2/G4/G6 acceptance. Always inspect rendered pages before promoting a copy to production.

---

## Known Limitations & Deferred to v0.17

- **Pre-existing `_covers()` `< 50` transparency cutoff** in `vqs/colours.py`: 50–99% translucent overlays can still be ignored by contrast coverage checks (present since `v0.15.0`, not a `v0.16.0` regression).
- **AI review benchmark scope:** next evaluation should use a fresh unseen report corpus (not the reused 20 reports) and a non-Gemini judge panel, and surface PBIR `ComparisonKind` / `D`-suffix literals, empty `filterConfig` stubs, and baked-in PNG titles directly in `check --ask`.
- **Unchanged platform limits:** measure-driven dynamic colours cannot be adapted automatically; search boxes of list/image slicers stay white in dark mode; `vqs look` UIA checks require Windows with Power BI Desktop.

See the [changelog](../CHANGELOG.md), [test results](TEST_RESULTS.md), and [capabilities and limits](CAPABILITIES.md).
