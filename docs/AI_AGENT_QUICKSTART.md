# Fix a Power BI report with an AI agent — 5-minute setup

**Give the agent the report and a goal. It should fix supported defects, not bury you in analysis.** VQS performs source-bound diagnostics, synthesizes safe typed repairs, writes an isolated candidate, verifies what actually changed and records what still needs native Desktop evidence. The agent runs that workflow and reports results. **Show the owner any offered design choices; promotion and changes to business meaning also require their authorization.**

**[How the complete auto-fix architecture works — components, why each exists, and the end-to-end sequence](AGENT_AUTOFIX_ARCHITECTURE.md)**

VQS **v0.9.0** distributes the supported source-bound CLI/MCP, whole-report PBIR X-Ray (`vqs xray`, `vqs_xray`), all-or-nothing formatting edits (`vqs set`), the regression gate (`vqs gate`), intelligent visual QA (`vqs spacing-audit`, `vqs visual-qa`, `vqs_visual_qa`) and the allowlisted candidate-repair core. **Native Desktop visual acceptance and independent report-level release remain evidence-gated.**

## v0.9.0 - pick the route for the job

Download the [v0.9.0 wheel and SHA256SUMS](https://github.com/analienx/visual-quality-system/releases/tag/v0.9.0) and verify the wheel against the checksums. In the download directory:

```bash
python -m pip install ./visual_quality_system-0.9.0-py3-none-any.whl
npm install --global @microsoft/powerbi-report-authoring-cli@0.5.0
vqs doctor
```

- **Formatting and consistency work** (KPI formats, cross-page style drift, gridlines, borders, padding): use the fastest path below. It is static, needs no Desktop and was the cheapest route measured.
- **A sealed candidate with owner decisions, rollback receipts or Desktop evidence:** use `vqs fix "C:/Reports/Sales.pbip" --run-id sales-1` or `mode=repair` (sections 3–4). That route never overwrites the source and returns a compact fixed/needs-review/blocked summary. A source-level result is not independent native acceptance.

`vqs xray` maps the whole report statically in one read-only call. Its alerts never substitute for rendered Desktop review. An ambiguous inherited font size or an intentional overview/detail duplicate is **not** a source-proven automatic edit: ask for the design decision rather than inventing one. The MCP server has the same main path as the CLI (`vqs_xray` with `brief`, `vqs_set`, `vqs_restyle`, `vqs_fleet`, `vqs_look`, `vqs_gate`) and sends agents a short guide when they connect. Promotion requires separate authorization.

## Recolour a whole report

For "use our brand colours", "make it dark", "make it look like our best report" or "give it a better theme", one command does the whole job. Do not edit colours visual by visual:

```bash
vqs restyle "C:/Reports/Sales/Sales.pbip" --brand "#0B5FFF"                  # or --palette petrol-gold, --style "Best.pbip"; add --mode dark
vqs fleet "C:/Reports" --style "C:/Reports/Best/Best.pbip"                   # every report in a folder
vqs look "COPY.pbip" --baseline "C:/Reports/Sales/Sales.pbip"                # pictures before and after (Windows)
```

It writes a separate copy and prints its path, the colours it left alone and the Microsoft validation result. It does not check how pages render; `vqs look` shows that ([details](CLI.md#see-the-pages)).

## Fastest path for formatting and consistency work

For "make these pages consistent", "fix the KPI formats" and similar formatting work, the cheapest route is static and needs no Desktop:

```bash
vqs agents-md "C:/Reports/Sales"                      # once: quick path in AGENTS.md plus a skill for Claude Code and Codex
vqs xray "C:/Reports/Sales/Sales.pbip" --brief        # every visual, current formatting, AUTO fixes
vqs set "C:/Copies/Sales/Sales.pbip" --apply all --dry-run
vqs set "C:/Copies/Sales/Sales.pbip" --apply all      # proof: changed files, others byte-identical, validation, undo
vqs gate "C:/Copies/Sales/Sales.pbip" --baseline "C:/Reports/Sales/Sales.pbip"
```

`vqs set` edits the report you name in place, so point it at a working copy. In a Codex `gpt-6.2-sol` benchmark on a synthetic 8-page report (one run per arm), an agent with this path cost 32% less than one without VQS on a task that named the formatting to fix (effort high). Plain editing notes alone saved 17%, which is why `vqs agents-md` writes both. On an open "polish it for leadership" task the VQS agent cost 36% more than plain notes but fixed more problems that VQS's own checks find. Nothing was rendered or judged by a person. Use `vqs fix` or `mode=repair` below when you need a sealed candidate with owner decisions or Desktop evidence.

<a id="1-install-the-local-vqs-engine-once"></a>

## 1. Check prerequisites and results

Requirements: Python 3.11+ and authorized local access to your PBIP/PBIR project.
`vqs doctor` reports missing tools. Source review can work without Power BI Desktop;
production authoring requires the pinned Microsoft CLI. A blocked result means
VQS lacks evidence or a capability; a repair stage passing does not mean the whole
report is accepted. [Capabilities and limits](CAPABILITIES.md) explains the boundary.

The wheel above is the supported user installation. Contributors who need to
change VQS itself can install a checkout as described in [Contributing](../CONTRIBUTING.md);
a checkout can contain unreleased behavior.

### Agent-first design workflow

The release provides one installed entry point for source
design work, with compact feedback, story triage, premium preflight and
supported geometry, padding and native title-size repairs. Add `--desktop` for opt-in native review of a disposable candidate; use `--propose` to plan without materializing one.

```bash
vqs design "C:/fixtures/Sales.Report" --out "C:/private/new-design-run"
vqs design "C:/fixtures/Sales.Report" --out "C:/private/new-proposal" --propose
```

MCP: call `vqs_design` with `report_dir`, `out` and optionally
`propose: true`. The output directory must be new, private and outside
source/model/evidence roots. Repair is the default and writes only a
disposable candidate using the pinned Microsoft authoring path. The
proposal mode does not materialize one.

The brief reports remaining source findings, story/owner decisions,
proposed or applied operations, affected pages, and the relative plan
and detailed evidence files with digests. A clean layout returns
`no_spacing_edit_needed`. This is not a report acceptance verdict.
The full owner options remain in local details; never choose them on
the owner's behalf. A source-bound `--intent` JSON contract is optional;
its story evaluation is not silently rebound to a modified report.

Supply `--bundle <existing-bundle>` and optionally
`--regions <existing-regions>` to analyze verified original-render
evidence without launching Desktop, capturing again, or re-cropping
verified regions. A stale bundle is blocked. Baseline pixels are not
candidate pixels: affected pages still need current rendering and
review. No extra vision provider is required.

When supplied historical pixels show a single supported edge-contact
signal, the design route can also propose a bounded 4–8 PBIR-pixel
enlargement trial on an otherwise untouched page. It preserves the
opposite edge, refuses overlaps, source-layout regressions, unknown
geometry and ambiguous sparse/error/occlusion signals, and retains the
exact crop/bundle digests in local details. At most one trial per page
and eight per invocation. This is a source-safe experiment, not evidence
that the apparent clipping is fixed. The compact response explicitly
requests candidate rendering; capture is opt-in with `--desktop`.


Native padding repair uses exact declared default literals and a strict
majority among comparable native peer containers. A complete local cohort
takes precedence over template copies on other pages; matching template
slots may supply reference evidence when the local cohort is too small.
Unsupported or ambiguous styles remain advisory. Native title-size
normalization uses the existing typed typography recipe and Microsoft
container-title metadata. It requires a strong local majority of
same-type, similarly sized peers with matching explicit visible title
styles, bounds the size change, and protects declared focal visuals
and typography exceptions. Increases require known padding and a
conservative text-capacity check; actual rendered fit is not inferred.
The candidate title findings are remeasured separately from geometry.
If Microsoft refuses a formatting operation before materializing a
candidate, the workflow may retry once with that page's entire padding
and title batch omitted, retaining other independently proven page
batches and geometry. No partial page-formatting batch is applied. Coupled peer edges are aligned together
where a non-shrinking band envelope passes the whole-page guard.
The brief prioritizes stronger measured defects, includes numeric
discrepancies where available, and identifies safe story comparison
locations. Proposal, verified candidate and missing evidence lead to
different next actions.
All source candidates remain subject to rendered and analytical acceptance.

Legacy `vqs fix`, `vqs run` and `vqs visual-qa` are unchanged.

## 2. Connect your agent (MCP is best; terminal also works)

### Agent supports local MCP tools

VQS has its own local stdio MCP server: `python -m vqs.mcp` (also installed as `vqs-mcp`). For clients using a `mcpServers` config (for example, Claude Desktop):

```json
{
  "mcpServers": {
    "vqs": {
      "command": "python",
      "args": ["-m", "vqs.mcp"]
    }
  }
}
```

For VS Code configurations that use `servers` entries:

```json
{
  "servers": {
    "vqs": {
      "type": "stdio",
      "command": "python",
      "args": ["-m", "vqs.mcp"]
    }
  }
}
```

Enter the JSON in your **client's MCP settings** (location varies); replace `python` with the **absolute interpreter path** if the agent uses another environment. Restart or reconnect. The agent should discover `vqs_xray`, `vqs_set`, `vqs_restyle`, `vqs_gate`, `vqs_run`, `vqs_inspect`, `vqs_review`, `vqs_propose`, `vqs_repair` and `vqs_verify`. MCP is a local tool protocol, not a web service; merely opening this GitHub repo in a cloud chat doesn't grant the chat access to your computer or confidential reports.

### Agent supports a terminal but not MCP

Codex, Muse and other terminal-enabled agents can use the **same engine** directly:

```bash
vqs run "C:/Reports/Sales.Report" --mode repair --scope static --run-root "C:/private/vqs-runs" --run-id "sales-autofix-001"
```

Use your actual `*.Report` folder inside the PBIP project. This command asks VQS to **find and apply supported fixes to a disposable candidate**—not to edit the original. Use a **fresh run ID and private run root** every attempt. An agent should inspect the structured output, including `summary.candidate_status`, `summary.repair_triage.decisions`, `summary.resolved_findings`, `summary.new_regressions` and blocked stages, rather than equating a completed process with a successful report.

`--scope static` verifies source/candidate checks only. For native proof the agent must set up the supported Windows Desktop/Bridge/model/reviewer path separately and run the `desktop` scope with explicit permissions. It cannot silently treat a static result as native acceptance.

## 3. One prompt: let the agent handle the work

> **Fix my Power BI report** at `C:/Reports/Sales.pbip` using VQS. You can autonomously inspect it, prioritize the most impactful *supported* UX and correctness defects, synthesize an allowlisted repair plan, apply changes in **new disposable candidates**, verify exact source/model diffs and rerun quality checks. Use `vqs_run` with **`mode=repair`** and `scope=static` (or `vqs run --mode repair --scope static`) and keep evidence private. If a safe source-grounded theme would improve the report, preview/apply/audit it through the VQS CLI as an isolated candidate. When authorized Windows Power BI Desktop is available, inspect native renderings, supported interactions and live DAX. Iterate on evidence up to two times, never alter the original, never invent a repair, and never override an authoring validator failure. Return **Fixed / Verified / Still blocked** and the candidate path, not a long diagnostic report. Show me owner-dependent options and ask before selecting one, changing business meaning, sharing private data, or promoting the original.

This is the default for **sealed candidate repair** (formatting-only work is cheaper through the fastest path above). Approval for autonomous *candidate* edits need not be repeated at each safe step. Approval for production, DAX/RLS changes, customer-data disclosure or overwriting the original is **not included**.

## 4. What will actually happen?

**Owner decisions:** when the result is blocked on a design choice, each `needs_review` entry has a `decision_id`, a `question` and `options`. Show those options to the owner (never pick for them), then call `vqs_run` again with `decisions={"schema": "vqs.decision-answers/1", "owner": ..., "source_sha256": <decision_source_sha256>, "answers": [{"decision_id": ..., "option": ...}]}` or use `vqs decisions template` + `vqs fix --decisions answers.json`. Stale or unknown answers block; `accept` records a waiver, not a pass.

1. **Understand the real report:** the agent calls `vqs_run(mode=repair)`, which invokes PBIR/TMDL inspection, source-based quality checks, and typed proposal synthesis. Missing or ambiguous measurements are **blocked** rather than invented.
2. **Fix what is safe:** the VQS repair engine only executes supported allowlisted operations (e.g. geometry/spacing, formatting and other typed visual changes), writes a separate candidate, records a rollback recipe and checks exact write boundaries. If no safe proposal exists, the agent **must not fabricate a candidate**. Read summary.repair_triage.decisions for the exact unresolved cohort or visual pair; collect fresh source-bound design/render evidence or use an owner-authorized plan. Do not repeatedly run propose with unchanged facts. [See the real Contoso hidden-visual false-positive correction and the repair handoff contract](AUTO_REPAIR_TRIAGE_2026-10-28.md).
3. **Prove the result:** verify original integrity and declared diffs, run the Microsoft Report Author structural checks where required, rerun VQS quality inspection, and optionally perform native Desktop page captures and live DAX/accessible filter comparisons. The built-in coordinator never promotes.
4. **Return a decision-ready result:** identify completed repairs, remaining blockers and evidence gaps, not just severity labels. A candidate can be source-verified while the report remains **not accepted** because native evidence or an inherited property is unresolved.

The exact module and tool responsibilities—and **why** multiple components are needed—are in the [auto-fix architecture and workflow](AGENT_AUTOFIX_ARCHITECTURE.md). In particular, **agent reasoning** and **deterministic validation** are different jobs: the agent decides what to improve, VQS verifies only what the evidence supports.

## 5. If you want a specific improvement

**Premium redesign / theme:** tell the agent, *"Improve the report's visual hierarchy, spacing, categorical colors and dropdown contrast. Use `vqs premium` to ground the design intent and `vqs theme preview/apply/audit` to build an isolated candidate; review actual rendered pages before recommending it."*

**Correct a layout defect:** tell it, *"Find and automatically fix supported overlapping or clipped visuals; keep all measure and filter semantics, preserve the original, verify the change and report only remaining blockers."*

**Prepare a full release candidate:** tell it, *"Perform VQS candidate repair, verify on real Power BI Desktop with supported controls/DAX and prepare private evidence for an independent reviewer. Don't publish or overwrite the original without explicit authorization."*

The VQS v0.9.0 MCP server lists six tools: `vqs_xray`, `vqs_set`, `vqs_restyle`, `vqs_fleet`, `vqs_gate` and `vqs_look`.
The other thirteen (candidate repair, evidence, `vqs_visual_qa`, `vqs_theme`, `vqs_reader`) still answer when called by name;
set the environment variable `VQS_MCP_TOOLS=all` in the server configuration to list them too.
Theme apply requires an explicit disposable candidate; older agents retain
the legacy full text-envelope handshake. `vqs_promote` remains a separate,
explicit owner-authorized operation.

## 6. Safety and failure behavior

- **`pass`** means the requested evidence-backed gate passed; **`fail`** means a demonstrated violation; **`blocked`** means the evidence or capability was unavailable. A sealed stage saying `repair: pass` can coexist with overall `blocked`: **the repaired report is not necessarily accepted**.
- **Do not bypass validation** by replacing the Microsoft authoring CLI with a looser static backend for a production claim. The portable `direct` backend is useful for source-only test fixtures but isn't equivalent to Microsoft authoring or real Desktop.
- **Don't send confidential PBIPs, screenshots, model caches, credentials or tenant data to cloud agents without explicit authorization.** Use a private evidence folder and follow your client's data policies; never commit them to public GitHub.
- Wrong Desktop PID, unsaved state, stale source, inaccessible native controls or unsupported map sign-in must stop the affected check—not silently turn it green.
- `AGENTS.md` is for **developing VQS itself**, not end-user setup. The [CLI guide](CLI.md), [native user guide](USER_GUIDE.md) and [release acceptance matrix](ACCEPTANCE_MATRIX.md) give implementation and testing details.

**Bottom line:** one user request → agent-led `mode=repair` → safe isolated edits → measured verification → concise result; independent promotion remains controlled.
