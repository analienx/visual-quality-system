# AGENTS.md — required execution contract for VQS agents and subagents

This repository's execution contracts are [Power BI-first architecture](docs/ARCHITECTURE.md), [acceptance matrix](docs/ACCEPTANCE_MATRIX.md), historical [implementation program](docs/IMPLEMENTATION_PROGRAM.md), machine ledger [roadmap/work_packages.json](roadmap/work_packages.json), [status](roadmap/STATUS.md), and [agent protocol](docs/LEDGER_AND_AGENT_PROTOCOL.md). Follow the bounded GitHub WP issue, not a previous assistant's summary or a model's confidence in its own output. **Power BI is the primary VQS product and release scope; Word/DOCX is an independently gated optional component.** The old combined release remains a compatibility profile. [Fabric Apps #18](https://github.com/analienx/visual-quality-system/issues/18) is deferred.

## Required Microsoft report skill and toolchain

Before any Power BI report content change, run `python scripts/report_skill.py --check-cli`. Read `.agents/skills/powerbi-report-cli/SKILL.md` and the selected mode's complete reference (especially authoring, or design for a design brief). The pinned, reviewed Microsoft skill supplies PBIR design/metadata/validation expertise; VQS remains the single coordinated candidate-only repair, evidence, quality and approval system. Do not silently install upstream latest during an in-flight run or use an unchecked skill revision. Missing/mismatched versions block Microsoft-dependent editing, but never block read-only static analysis. A standalone authoring session follows Microsoft's preview route; a VQS-owned candidate uses exactly one VQS-controlled Bridge lifecycle until an independently verified unified preview port exists (issue #32). Every meaningful edit requires Microsoft's structural validation and source-bound affected-page render review. Neither schema success nor screenshots alone imply report acceptance.

## Before editing

1. Read the targeted WP issue and required upstream contracts/evidence; verify base SHA, branch, CLI versions, source/data privacy and hard dependencies. Check `git status` for user changes and untracked evidence; never discard or overwrite them. Do not infer a local path or run proof from a prior conversation.
2. Receive integrator-issued `TaskEnvelope` listing editable/read-only paths, fixture IDs, max retries, accepted tool/model and cloud-data permissions, acceptance and independent verifier. Claim one issue with a dedicated `work/wpNN-...` branch and Git worktree. Different agents do **not** edit the same checkout, schema or Desktop PID at the same time. If a shared schema must change, raise an interface-change request and wait for contract review.
3. Run the baseline relevant tests **before** modifications; report any existing failures instead of claiming they were introduced or secretly fixing unrelated files. Validate tests in a clean local environment; avoid burning hosted Actions minutes unnecessarily.

## Execute within boundaries

- Default command modes are `review` read-only, `propose` diff-only, `repair` isolated candidate only; `promote`, publishing or merging requires explicit owner authorization. Do not patch the canonical PBIPDocumenter or original report; keep its [draft PR #12](https://github.com/analienx/pbidocumenter/pull/12) intact until standalone parity and user approval.
- Never commit ABF caches, personal paths, credentials, user/customer report data or screenshots, bearer tokens, provider auth JSON or third-party executable blobs to the public repo. Real run evidence stays under ignored private `runs/` or an approved secure artifact store. Cloud data/images require per-run explicit permission. The only documentation-image exception is a **repo-owner-approved, privacy-reviewed, resized preview of a fictional/synthetic demo report** with recorded public asset digests and accurate captions; such previews are marketing illustrations, **not** runtime evidence, and must never include real customer data or original private captures.
- For Power BI: verify exact report path/PID/saved state, actual source digest and loaded DAX data; native render must include the *entire* canvas at that scale. Structural PBIR validity or a screenshot hash is not design/data approval. Repair preserves fields, units, filters and categories unless a source-grounded task change is approved. Re-render entire affected page and compare neighbors and answers.
- Power BI Desktop interaction surfaces are **not interchangeable**: Report Author CLI validates report metadata; Modeling MCP handles semantic models; Desktop Bridge handles local PID/state/reload/page capture; native Windows UI Automation handles supported accessibility controls and selected input patterns. Remote Desktop Commander only orchestrates the authorized Windows host and is not itself a VQS quality API. Do not claim Shape Map country clicks from broad Plot-area UIA or lock-screen pixel injection. Microsoft WinApp CLI is optional research, not an installed dependency.
- For Word: validate OOXML **and** every actually paginated page with backend/fonts/locale recorded. Do not use unsupported non-interactive Word COM for server-style automation or call LibreOffice pagination identical to Word without evidence. Each embedded chart/figure must trace to the current report source.
- Treat release profiles as independent: `powerbi-core` needs two unrelated PBIPs and G0–G4 plus suite G6, **not Word G5**; `word-docx` needs G0/G1/G5 plus suite G6; historical omitted profile is `combined`. Invalid profile or mixed subjects fail closed. No profile permits a self-authored G6 or fabricated owner promotion.
- Never have the same model/agent author and independently approve its own patch. A review produced by the author's own model family is an author-side review: post it as a `COMMENT` review, never `APPROVE`, and never count it as the independent verifier. Fix verified findings in a follow-up PR; an unavailable bot reviewer (for example Copilot not enabled) is reported, never assumed to have passed. A text-only model cannot certify pixels. Missing data, timeout, unsupported driver, stale captures and model disagreement are blocked/unknown, **never pass**. Tests must include deliberate failures/negative controls.

## Owner decisions, adoption and the PR gate

Guide: [owner decisions and PR gate](docs/OWNER_DECISIONS_AND_PR_GATE.md).

- A new `vqs gate` finding carries a `decision_id`. **Show the finding to the owner and wait; never write an `accept` waiver yourself**, even when it looks obvious. Answers (`vqs.decision-answers/1`) are scoped waivers only. They are never G2/G4 review or G6 promotion, and missing evidence (`blocked`/`unknown`/`unsupported`) is never waivable.
- Report what was edited. Replace an original report with a copy only on the owner's explicit request in the current context, and keep a backup.
- Use `vqs gate HEAD --baseline BASE` for pull-request regressions (exit 0 nothing new / 1 new / 2 blocked). A green gate is static evidence, not acceptance.

## Native behaviour questions and engineering rules

- Answer "what does real Desktop do?" by rendering a **copy of fictional or public demo data** (never customer reports) with `vqs look` on Windows. Keep the pictures private. Earlier findings are in [V012_NATIVE_G_ACCEPTANCE.md](docs/V012_NATIVE_G_ACCEPTANCE.md). Such output is engineering evidence, not G2/G4/G6.
- Every text-mode subprocess pins `encoding=` (Node CLIs emit UTF-8, and PowerShell scripts set `[Console]::OutputEncoding` to UTF-8). Non-ASCII PBIP paths must work. A source-scan test enforces this.
- Attestation paths use built-in OS facilities, never optional third-party modules (for example `psutil`), and compare paths as physical files, never as case-sensitive strings.
- Wrong-shaped but valid JSON must block, never crash. New readers of PBIR/TMDL/receipts need a malformed-input negative test.

## Handoff and status reporting

Each PR references the WP issue, exact base/head source revisions, owned paths, schema input/output, change/rollback summary, test counts including failures and skips, raw evidence IDs (not private file payloads), current component state, detected regressions and next action. An independent verifier reproduces relevant tests and inspects actual rendered evidence; only the integrator updates a work package from review to verified with linked merged commit, environment and proof. An issue closed or a model's 'done' message alone does not advance the ledger.

If blocked, stop only the affected task, keep unsuccessful attempt evidence and post a concise issue update: `blocking condition | exact reproduction | affected gate | safe options | permission or dependency needed | what can run in parallel`. No endless polling, repeated blind GUI clicks or unauthorized preview-feature activation. Do not promise background work without a scheduled execution facility.

Read [acceptance matrix](docs/ACCEPTANCE_MATRIX.md) before claiming successful Power BI or Word implementation. New packages must update the ledger DAG, issue template and applicable fixture expectations; no roadmap percentage from unverified checkboxes.
