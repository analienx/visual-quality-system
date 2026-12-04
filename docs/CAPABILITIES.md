# VQS capabilities and limits

This page describes the published [v0.4.1 release](https://github.com/analienx/visual-quality-system/releases/tag/v0.4.1) (4 December 2026). Start with the [agent quickstart](AI_AGENT_QUICKSTART.md) or [user guide](USER_GUIDE.md).

VQS supports visual story, visual quality and bounded repair with your existing agent or CLI. Source-level review and supported static repair need no extra AI provider. Do not confuse diagnostic evidence with formal native acceptance.

| Capability | What you can use today | Boundary |
| :--- | :--- | :--- |
| Visual story | `vqs premium` advisory source-bound audience, question, focal visual, hierarchy and density preflight. | Owner intent is not inferred as fact; story findings are advisory, not automatic repair authority. |
| Source review and visual quality | PBIR/TMDL inspection, `vqs triage`, `vqs spacing-audit`: margins, gutters, alignment, declared padding and design-system checks. | Source checks cannot establish actual rendered appearance or live data equality. |
| Rendered QA | `vqs visual-qa` / `vqs_visual_qa`: pixel measurements, calibrated crop checks, intersection/occlusion and targeted routing where evidence permits. | Standalone runs are diagnostic. Released coordinator native acceptance requires trusted capture proof and configured reviewer. |
| Candidate repair | `vqs fix` and `vqs_run` with repair mode apply supported typed changes to a separate candidate, validate and remeasure. | Successful repair can coexist with unresolved findings and an overall blocked result. No silent semantic edits. |
| Capture reuse | Change-impact planner uses source, data snapshot, live viewport and verified lineage. | No eligible proof means full capture; screenshot savings are not guaranteed. |
| Owner decisions and adoption | Return questions/options and, where supported, verified adoption instructions. | Owner chooses; waiver does not establish missing evidence. Adoption rechecks bindings and keeps a backup. |
| PR gate | `vqs gate` flags new source findings and supports SARIF. | Static regression evidence, not native report acceptance. |
| Render comparison | `vqs compare-renders` measures changed-pixel containment from existing captures. | Does not prove causation or equal data and answers; missing parity evidence blocks overall acceptance. |
| Sealed results | Complete sealed run receipts, compact path-free result projection, optional full JSON export via `--report-out`. | Read full evidence when compact optional details are omitted; stage-ledger report alone is not the complete result. |
| Desktop and live data | Authorized Desktop Bridge, scoped modeling and supported UI automation. | No arbitrary Desktop, interaction, DAX parity or report-level acceptance claim. |
| Word/DOCX | Optional, independently scoped component. | Not part of Power BI release acceptance. |

**Pass** means the specific evidence-backed check passed; **fail** means a demonstrated violation; **blocked** means required evidence/capability is missing. A source-verified candidate is not G2/G4/G6 approval and does not authorize replacing the original.

Read [release notes](RELEASE_NOTES_v0.4.1.md), [design intent](PREMIUM_POWERBI.md), [owner decisions and adoption](OWNER_DECISIONS_AND_PR_GATE.md), [CLI reference](CLI.md), and the [acceptance matrix](ACCEPTANCE_MATRIX.md). The [roadmap](../roadmap/README.md) distinguishes released capability from planned agent-agnostic improvements.
