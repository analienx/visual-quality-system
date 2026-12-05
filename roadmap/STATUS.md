# Delivery status ledger — review-candidate snapshot

**Archived 2026-10-03 ledger snapshot, not current October PR status.** For the current product direction and release plan, see [the product roadmap](README.md).
**Program:** [#4](https://github.com/analienx/visual-quality-system/issues/4).
**Machine source:** [work_packages.json](work_packages.json).
**Baseline:** [BASELINE.md](../docs/BASELINE.md) at `5fda4e5`.
**State meaning:** [protocol](../docs/LEDGER_AND_AGENT_PROTOCOL.md).

## Agent-agnostic feature work — 4 December 2026

[Initiative #192](https://github.com/analienx/visual-quality-system/issues/192) starts at released v0.4.1 (`a5eb19065b16ec6cdbdcb2eb7c892eb3826a9176`).

| Package | Issue | Dependencies | State |
| --- | --- | --- | --- |
| WP-56 | [#193](https://github.com/analienx/visual-quality-system/issues/193) | WP-46 | Candidate implementation, independent review pending |
| WP-57 | [#194](https://github.com/analienx/visual-quality-system/issues/194) | — | Documentation candidate, independent review pending |
| WP-58 | [#197](https://github.com/analienx/visual-quality-system/issues/197) | — | [Draft PR #199](https://github.com/analienx/visual-quality-system/pull/199), synthetic measurement controls passed |
| WP-59 | [#198](https://github.com/analienx/visual-quality-system/issues/198) | — | [Draft PR #200](https://github.com/analienx/visual-quality-system/pull/200), synthetic candidate repair controls passed |
| WP-60 | [#201](https://github.com/analienx/visual-quality-system/issues/201) | WP-56, WP-58, WP-59 | [Draft PR #202](https://github.com/analienx/visual-quality-system/pull/202), coordinated repair and capture controls passed; formal progression blocked by prerequisite verification |
| WP-61 | [#203](https://github.com/analienx/visual-quality-system/issues/203) | WP-60 | [Draft PR #204](https://github.com/analienx/visual-quality-system/pull/204), pre-render regression and evidence controls passed; prerequisite verification pending |
| WP-62 | [#205](https://github.com/analienx/visual-quality-system/issues/205) | WP-61 | [Draft PR #207](https://github.com/analienx/visual-quality-system/pull/207), bounded page optimizer and synthetic comparisons passed; prerequisite verification pending |
| WP-64 | [#208](https://github.com/analienx/visual-quality-system/issues/208) | WP-62 | [Draft PR #209](https://github.com/analienx/visual-quality-system/pull/209), exact-task review scheduling and paired call counts; prerequisite verification pending |
| WP-65 | [#210](https://github.com/analienx/visual-quality-system/issues/210) | WP-64 | [Draft PR #211](https://github.com/analienx/visual-quality-system/pull/211), exact measurement reuse and no-visible-effect guard tested; prerequisite verification pending |
| WP-66 | [#212](https://github.com/analienx/visual-quality-system/issues/212) | WP-65 | [Draft PR #213](https://github.com/analienx/visual-quality-system/pull/213), padding-aware source proof, content-preserving peer sizing, private export hardening; ca3d9dd default static integration failed hosted compatibility and is reverted on WP-67 |

| WP-67 | [#214](https://github.com/analienx/visual-quality-system/issues/214) | WP-66 | Consolidated lean candidate: legacy compatibility green at 00bfebd; measured batched execution, single-read metadata and shared source analysis with exact output equality, four-fixture gutter/anchor corrections and installed compact design CLI/MCP draft, typed native padding, existing-bundle reuse; native/interface review pending |

All require independent review. No new release, native acceptance, or measured token/capture savings are claimed.

## Usability work packages — 1 December 2026

| Package | Issue | Dependencies | Snapshot |
| --- | --- | --- | --- |
| WP-40 | [#170](https://github.com/analienx/visual-quality-system/issues/170) | — | Static verified in [PR #182](https://github.com/analienx/visual-quality-system/pull/182) (`7993e73`), 14/14 checks green |
| WP-41 | [#176](https://github.com/analienx/visual-quality-system/issues/176) | WP-42 | Static verified in [PR #182](https://github.com/analienx/visual-quality-system/pull/182) (`7993e73`), 14/14 checks green |
| WP-42 | [#172](https://github.com/analienx/visual-quality-system/issues/172) | — | Static verified in [PR #182](https://github.com/analienx/visual-quality-system/pull/182) (`7993e73`), 14/14 checks green |
| WP-43 | [#171](https://github.com/analienx/visual-quality-system/issues/171) | WP-40, WP-42 | Static verified in [PR #182](https://github.com/analienx/visual-quality-system/pull/182) (`7993e73`), 14/14 checks green |
| WP-44 | [#173](https://github.com/analienx/visual-quality-system/issues/173) | WP-43 | Blocked by Power BI Desktop dirty-on-open / witnessed-Save rewriting tracked files; outside v0.3.0 claim |
| WP-45 | [#175](https://github.com/analienx/visual-quality-system/issues/175) | WP-42 | Static verified in [PR #182](https://github.com/analienx/visual-quality-system/pull/182) (`7993e73`), 14/14 checks green |
| WP-46 | [#177](https://github.com/analienx/visual-quality-system/issues/177) | — | Private receipts and compact CLI/MCP interface ([#149](https://github.com/analienx/visual-quality-system/issues/149)) independently verified and merged in [PR #182](https://github.com/analienx/visual-quality-system/pull/182) (`7993e73`) |
| WP-47 | [#174](https://github.com/analienx/visual-quality-system/issues/174) | WP-41, WP-42 | Static verified in [PR #182](https://github.com/analienx/visual-quality-system/pull/182) (`7993e73`) and exercised live on hosted disposable PR #183 (`runs/46660942644` exit 1 + line 248 annotation, `runs/46661210447` exit 0) |
| WP-48 | [#179](https://github.com/analienx/visual-quality-system/issues/179) | — | Blocked by Power BI Desktop dirty-on-open / witnessed-Save blocker and Desktop authorization; outside v0.3.0 claim |
| WP-49 | [#178](https://github.com/analienx/visual-quality-system/issues/178) | WP-40, WP-42, WP-43, WP-45, WP-46 | Protocol frozen and merged in [PR #182](https://github.com/analienx/visual-quality-system/pull/182); runnable on v0.3.0 for two-author sessions and seven-day retention |
| WP-50 | [#180](https://github.com/analienx/visual-quality-system/issues/180) | — | Reconciled in `release/v0.3.0` prep against merged revisions and reviewed evidence; remains in review pending separate signoff |

The committed Contoso example is fictional. The unrelated banking source is pinned and attributed in [#152](https://github.com/analienx/visual-quality-system/issues/152), and its source and data remain outside public VQS commits. Native evidence and author follow-up remain separate milestones.

## Archived initial program

**2026-10-20 architecture correction:** Power BI is now the primary
independently gated component; Word/DOCX is optional. The historical
WP-08/Word dependency on the combined-release graph **does not block
`powerbi-core` G0–G4 + independently signed G6**. The machine ledger's
archived counts are intentionally not falsified or auto-promoted;
see [current architecture](../docs/ARCHITECTURE.md) and
[scope matrix](../docs/ACCEPTANCE_MATRIX.md). Later P13–P22 stacked draft
PRs exist; check live GitHub before interpreting this old table.

| Work package | Phase | Component / acceptance focus | Depends on | GitHub | State / proof |
| --- | --- | --- | --- | --- | --- |
| WP-00 | S0 | Independent baseline, tools, fixture/provenance inventory | — | [#5](https://github.com/analienx/visual-quality-system/issues/5) | planned + candidate [PR #24](https://github.com/analienx/visual-quality-system/pull/24) @ `e684078`, [CI 37139943352](https://github.com/analienx/visual-quality-system/actions/runs/37139943352) green (212 passed + ruff x3) |
| WP-01 | S1 | Stable typed source/data/design/Word contracts | WP-00 | [#6](https://github.com/analienx/visual-quality-system/issues/6) | planned + candidate [PR #25](https://github.com/analienx/visual-quality-system/pull/25) @ `34a768f` (trust #22 slice), [CI 37141649636](https://github.com/analienx/visual-quality-system/actions/runs/37141649636) green (253 passed + ruff x3); companion facts slice in PR #26 |
| WP-02 | S1 | Local coordinator, immutable run evidence and locks | WP-01 | [#7](https://github.com/analienx/visual-quality-system/issues/7) | planned + candidate [PR #27](https://github.com/analienx/visual-quality-system/pull/27) @ `a8fe7c9`, [CI 37145524373](https://github.com/analienx/visual-quality-system/actions/runs/37145524373) green (245 passed + ruff x3) |
| WP-03 | S2A | Real Desktop Bridge, populated data, correct full canvas | WP-00, WP-01 | [#8](https://github.com/analienx/visual-quality-system/issues/8) | planned + candidate [PR #28](https://github.com/analienx/visual-quality-system/pull/28) @ `f2dc7af` (interfaces + synthetic tests), [CI 37148505431](https://github.com/analienx/visual-quality-system/actions/runs/37148505431) green (259 passed + ruff x3); live-host checks not_run |
| WP-04 | S2B | Real Word pagination backend + cross-renderer fidelity | WP-00, WP-01 | [#9](https://github.com/analienx/visual-quality-system/issues/9) | planned / not run — Word pagination spike; separate release from Power BI |
| WP-05 | S3 | PBIR, effective theme and authorized model data facts | WP-01, WP-03 | [#10](https://github.com/analienx/visual-quality-system/issues/10) | planned + candidate [PR #26](https://github.com/analienx/visual-quality-system/pull/26) @ `2e26fa1`, [CI 37143950471](https://github.com/analienx/visual-quality-system/actions/runs/37143950471) green (225 passed + ruff x3); companion runtime slice in PR #28 |
| WP-06 | S3 | Measurable chart/color/palette/design rules | WP-01, WP-05 | [#11](https://github.com/analienx/visual-quality-system/issues/11) | planned + candidate [PR #29](https://github.com/analienx/visual-quality-system/pull/29) @ `d1f1c4d`, [CI 37152442131](https://github.com/analienx/visual-quality-system/actions/runs/37152442131) green (291 passed + 3 skipped + ruff x3) |
| WP-07 | S4 | Correctly calibrated, independent image evidence/review | WP-02, WP-03, WP-05 | [#12](https://github.com/analienx/visual-quality-system/issues/12) | planned + candidate interfaces in [PR #28](https://github.com/analienx/visual-quality-system/pull/28) @ `f2dc7af`; live calibration + perceptual review not_run |
| WP-08 | S3–S5 | Word OOXML, every rendered page, report figure consistency and safe repair | WP-01, WP-02, WP-04 | [#13](https://github.com/analienx/visual-quality-system/issues/13) | planned / not run — Word analysis/repair; separate release from Power BI |
| WP-09 | S5 | Typed PBIR/theme safe repairs + candidate verification | WP-02, WP-03, WP-05, WP-06, WP-07 | [#14](https://github.com/analienx/visual-quality-system/issues/14) | planned + candidate [PR #29](https://github.com/analienx/visual-quality-system/pull/29) @ `d1f1c4d`, [CI 37152442131](https://github.com/analienx/visual-quality-system/actions/runs/37152442131) green (291 passed + 3 skipped + ruff x3) |
| WP-10 | S6 | Minimal default story, questions and scoped answer preservation | WP-01, WP-05, WP-06 | [#15](https://github.com/analienx/visual-quality-system/issues/15) | planned + candidate oracles + answer comparator (`answers_preserved`, GOAL 14) in [PR #29](https://github.com/analienx/visual-quality-system/pull/29) @ `d1f1c4d` |
| WP-11 | S7 | Independent two-PBIP + one-generated-DOCX end-to-end matrix | WP-02..WP-10 | [#16](https://github.com/analienx/visual-quality-system/issues/16) | planned / not run — needs verified WPs, two unrelated real projects, generated DOCX, independent verifier |
| WP-12 | S8 | PBIPDocumenter consumer integration and owner-reviewed release | WP-11 | [#17](https://github.com/analienx/visual-quality-system/issues/17) | planned / not run — blocked by #16; shared CLI/MCP engine precursor in PR #27; origin [draft PR #12](https://github.com/analienx/pbidocumenter/pull/12) untouched |
| WP-13 | S9 future | Rayfin/Fabric Apps/Playwright adapter | WP-12 + separate approval | [#18](https://github.com/analienx/visual-quality-system/issues/18) | **deferred / not run**; excluded from first release |
| WP-19 | S5 | PBIR/TMDL measurement adapter plus source auto-checks | — | [#19](https://github.com/analienx/visual-quality-system/issues/19) | **active / merged to main** — emitter, `measure`, `cycles`, `doctor`, `capture`, `bundle`, skill done; unified-facts candidate slice in [PR #26](https://github.com/analienx/visual-quality-system/pull/26); independent verification pending |

**Phase verification:** none of S0–S8 has been newly verified under this program. **Work-package evidence:** 0 independently verified / 14 first-release packages; 10 carry draft-PR candidates with green hosted CI (unmerged); 1 deferred. **Next real task:** Codex independent review of [PRs #24–#29](https://github.com/analienx/visual-quality-system/pulls) in DAG order, then integrator merge; only then can states advance. Do not assume the prototype's earlier tests are part of these counts.

**Legacy prototype, not new completion:** PBIPDocumenter [draft PR #12](https://github.com/analienx/pbidocumenter/pull/12) contains an existing Desktop/image/repair experiment and Word policy/renderer scaffolding. Historic issues [#1](https://github.com/analienx/visual-quality-system/issues/1), [#2](https://github.com/analienx/visual-quality-system/issues/2), and [#3](https://github.com/analienx/visual-quality-system/issues/3) are program-level references, not three additional completed packages.

**Agent lanes (2026-10-03):** isolated `work/wpNN-*` branches + worktrees per lane, one writer each, schema freeze with interface proposals, independent read-only review + re-review before handoff; lane TaskEnvelopes and raw evidence live in the private handoff (READINESS_FOR_CODEX_REVIEW.md), not in this repo. Native GitHub parent/dependency relationships, GitHub Project custom fields, CI enforcement and automated status generation have **not** been configured by this publication.
