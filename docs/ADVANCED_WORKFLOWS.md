# Advanced workflows: sealed repair, evidence and review

**Most people do not need this page.** To restyle, polish or compare a report, use the [user guide](USER_GUIDE.md). Use this page when you need a sealed candidate with recorded owner decisions, evidence bound to an exact source revision, or an independent reviewer on another machine.

These workflows are slower and stricter. In our benchmarks agents rarely needed them, and `vqs fix` still stops on matrices with a drill-down hierarchy ([#226](https://github.com/analienx/visual-quality-system/issues/226)). Over MCP their tools answer by name; set `VQS_MCP_TOOLS=all` to list them.

## Understand the result

- **Pass** means the requested evidence-backed check passed; it is not automatically report-level acceptance.
- **Fail** means a violation was demonstrated. **Blocked** means required evidence or capability is missing. A successful repair stage may still leave the overall result blocked or not accepted.
- **Needs review** lists owner-dependent questions and options. Show them to the owner. Never invent an answer or use a waiver to cover missing evidence.
- A candidate is a separate copy. Review its changes and evidence; promotion replaces the original with a backup and requires the owner's explicit decision. Use the returned `adopt` step only after that decision. See [owner decisions and adoption](OWNER_DECISIONS_AND_PR_GATE.md).

If `sales-1` asks for an owner choice, generate the answers file, let the owner choose among the offered options, then rerun with a fresh ID:

```bash
vqs decisions template --run-id sales-1 --out answers.json
# The owner edits answers.json to select offered options.
vqs fix "path/to/Sales.pbip" --run-id sales-2 --decisions answers.json
```

Choose fresh IDs for each run. If you used a custom `--run-root`, pass the same root to the template and rerun commands. The template refuses to overwrite an existing file.

The workflows below are advanced reference examples. Examples using repository fixtures or `scripts/` require a source checkout; users of the release wheel do not need one. Contributors can set up a checkout via [Contributing](../CONTRIBUTING.md).

## Workflow 1: static review (no Desktop)

Measure facts from sources, run them to a sealed verdict, and gate
model cycles, all offline:

```bash
vqs measure path/to/Example.Report --model path/to/Example.SemanticModel/definition --out facts.json
vqs check facts.json --run-id review-01
vqs cycles path/to/Example.SemanticModel/definition
```

Exits: `0` pass/acyclic, `1` demonstrated violation (or a cycle),
`2` blocked (unreadable input, unknowns). `vqs check` seals runs
under `.vqs-runs/<run-id>/` (gitignored): the manifest carries the
terminal status plus a `verdict_sha256` digest.

Try it on the committed fixtures (no PBIP needed):

```bash
vqs measure tests/powerbi/fixtures/mini_report --model tests/powerbi/fixtures/mini_model/definition
vqs cycles tests/powerbi/fixtures/cycle_model   # exit 1: known loops, see tests/powerbi/test_cycles.py
```

For a **G0-only source acceptance diagnostic**, use:

```bash
python scripts/pbip_acceptance.py path/to/Example.Report --model path/to/Example.SemanticModel/definition
```

This script measures static source quality and optional Microsoft authoring validation. A successful source check is recorded as `source_verdict: pass` but the overall `verdict` remains `blocked` (exit **2**) because it has **not** verified live native G1/G2/G4 evidence or independent G6 release authorization. A demonstrated source defect remains `fail` (exit **1**). It must never produce a production-acceptance `pass` merely because `--skip-external` was selected or the authoring CLI was missing. See the [independent acceptance gate](ACCEPTANCE_MATRIX.md).

## Workflow 2: screenshot review (Desktop)

Capture every page through the Bridge, bound to the exact source
revision and Desktop instance:

```bash
vqs capture path/to/Example.Report path/to/renders
vqs request-review path/to/Example.Report path/to/renders --fixer-id you > template.json
```

`vqs capture` refuses to guess: several Desktop instances without
`--pid`, a wrong report, an unreported save state, or a missing page
PNG all block with the reason. A reported unsaved flag blocks
user-owned instances; a run-owned disposable candidate records it
instead. Renders land next to
`capture-manifest.json` (source hash, page images, file hashes).
Without Bridge viewport metadata, captures bind render identity for
whole-page review with geometry calibration blocked, no coordinate
transform is claimed.
`request-review` re-verifies the binding and emits an **unapproved**
observation template, it never approves anything itself.

The reviewer (a human or an image-capable agent looking at real
pixels) then completes the template: one verdict + reason (≥32 chars)
per criterion per page, located failures (normalized region box,
visual id, severity, proposed fix), plus the `image_capability` and
`calibration` blocks. Only then:

```bash
vqs adjudicate-bundle template.json --report path/to/Example.Report --run-id adj-01
```

Adjudication is static and strict: unfilled observations, missing
capability/calibration, self-review, or stale images block or fail.
Without `--report` (or a transport bundle) coverage is unbound and
blocked. Static adjudication never passes at all: the ceiling is
`static_conformance: pass` with verdict `blocked` and rule
`image_review_required`, release needs a capable image review of
fresh full-canvas renders.

## Workflow 3: remote handoff (fixer → independent reviewer)

Pack evidence on the fixer's machine, verify it on the reviewer's:

```bash
# fixer
vqs bundle pack path/to/Example.Report path/to/renders path/to/bundle --fixer-id agent-a
# reviewer (any machine with the report, or none)
vqs bundle verify path/to/bundle --report path/to/Example.Report
vqs bundle unpack path/to/bundle path/to/copy
```

`verify` re-hashes every render, checks manifest/header/inventory
agreement, and `--report` rejects bundles stale against the live
source. Tampered or partial bundles fail closed. Adjudicate with
the verified transport as authority:

```bash
vqs adjudicate-bundle form.json --transport-bundle path/to/bundle --report path/to/Example.Report --run-id adj-02
```

## Workflow 4: answer owner decisions (blocked → verified candidate)

When `vqs fix` (or `vqs run --mode repair`) is blocked because the fix is
a design choice, each finding is a question with options:

```bash
vqs fix path/to/Example.pbip --run-id fix-01
vqs decisions template --run-id fix-01 --out answers.json
# set "owner" and one "option" per question (size:<n>, move:..., or accept)
vqs fix path/to/Example.pbip --run-id fix-02 --decisions answers.json
```

Answers are bound to the reviewed source digest; stale, unknown or
conflicting answers block. `accept` records a waiver (outcome
`accepted_with_waivers` when every failing check is fully waived), never a
pass, and missing evidence cannot be waived. Full guide:
[OWNER_DECISIONS_AND_PR_GATE.md](OWNER_DECISIONS_AND_PR_GATE.md).

## Workflow 5: pull-request gate (CI)

```bash
vqs gate head/Example.pbip --baseline base/Example.pbip --sarif vqs.sarif --github
```

Exits `0` when the change introduces nothing new, `1` for new findings,
`2` when head/baseline cannot be read. Store a baseline once with
`--emit-baseline vqs-baseline.json` to avoid a second checkout; that
capture exits `0` on success. A blocked gate still writes `--sarif` and
`--github` output naming why it could not compare.

## Verdict semantics

| Verdict | Meaning | Exit |
| --- | --- | --- |
| `pass` | Directly relevant current evidence satisfies the gate | 0 |
| `fail` | Demonstrated violation (bad pixels, cycle, broken binding) | 1 |
| `blocked` | Environment, capability, or data prevents a verdict | 2 |

`blocked` is never a soft pass: mandatory gates must resolve it
before acceptance (matrix §1). `unknown` is a diagnosis state, not a
verdict. A static unit-test pass never satisfies a render gate.


## Workflow 6: design review and repair (`vqs design`)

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
signal, the design route can also propose a bounded 4 to 8 PBIR-pixel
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


## Workflow 7: agent-led candidate repair (`vqs run`)

From a terminal:

```bash
vqs run "C:/Reports/Sales.Report" --mode repair --scope static --run-root "C:/private/vqs-runs" --run-id "sales-autofix-001"
```

Use your actual `*.Report` folder inside the PBIP project. This command asks VQS to **find and apply supported fixes to a disposable candidate**, not to edit the original. Use a **fresh run ID and private run root** every attempt. An agent should inspect the structured output, including `summary.candidate_status`, `summary.repair_triage.decisions`, `summary.resolved_findings`, `summary.new_regressions` and blocked stages, rather than equating a completed process with a successful report.

`--scope static` verifies source/candidate checks only. For native proof the agent must set up the supported Windows Desktop/Bridge/model/reviewer path separately and run the `desktop` scope with explicit permissions. It cannot silently treat a static result as native acceptance.


### Prompt for an agent

> **Fix my Power BI report** at `C:/Reports/Sales.pbip` using VQS. You can autonomously inspect it, prioritize the most impactful *supported* UX and correctness defects, synthesize an allowlisted repair plan, apply changes in **new disposable candidates**, verify exact source/model diffs and rerun quality checks. Use `vqs_run` with **`mode=repair`** and `scope=static` (or `vqs run --mode repair --scope static`) and keep evidence private. If a safe source-grounded theme would improve the report, preview/apply/audit it through the VQS CLI as an isolated candidate. When authorized Windows Power BI Desktop is available, inspect native renderings, supported interactions and live DAX. Iterate on evidence up to two times, never alter the original, never invent a repair, and never override an authoring validator failure. Return **Fixed / Verified / Still blocked** and the candidate path, not a long diagnostic report. Show me owner-dependent options and ask before selecting one, changing business meaning, sharing private data, or promoting the original.

This is the default for **sealed candidate repair** (formatting-only work is cheaper through the [fastest path](AI_AGENT_QUICKSTART.md)). Approval for autonomous *candidate* edits need not be repeated at each safe step. Approval for production, DAX/RLS changes, customer-data disclosure or overwriting the original is **not included**.

### What will actually happen

**Owner decisions:** when the result is blocked on a design choice, each `needs_review` entry has a `decision_id`, a `question` and `options`. Show those options to the owner (never pick for them), then call `vqs_run` again with `decisions={"schema": "vqs.decision-answers/1", "owner": ..., "source_sha256": <decision_source_sha256>, "answers": [{"decision_id": ..., "option": ...}]}` or use `vqs decisions template` + `vqs fix --decisions answers.json`. Stale or unknown answers block; `accept` records a waiver, not a pass.

1. **Understand the real report:** the agent calls `vqs_run(mode=repair)`, which invokes PBIR/TMDL inspection, source-based quality checks, and typed proposal synthesis. Missing or ambiguous measurements are **blocked** rather than invented.
2. **Fix what is safe:** the VQS repair engine only executes supported allowlisted operations (e.g. geometry/spacing, formatting and other typed visual changes), writes a separate candidate, records a rollback recipe and checks exact write boundaries. If no safe proposal exists, the agent **must not fabricate a candidate**. Read summary.repair_triage.decisions for the exact unresolved cohort or visual pair; collect fresh source-bound design/render evidence or use an owner-authorized plan. Do not repeatedly run propose with unchanged facts. [See the real Contoso hidden-visual false-positive correction and the repair handoff contract](AUTO_REPAIR_TRIAGE_2026-10-28.md).
3. **Prove the result:** verify original integrity and declared diffs, run the Microsoft Report Author structural checks where required, rerun VQS quality inspection, and optionally perform native Desktop page captures and live DAX/accessible filter comparisons. The built-in coordinator never promotes.
4. **Return a decision-ready result:** identify completed repairs, remaining blockers and evidence gaps, not just severity labels. A candidate can be source-verified while the report remains **not accepted** because native evidence or an inherited property is unresolved.

The exact module and tool responsibilities, and **why** multiple components are needed, are in the [auto-fix architecture and workflow](AGENT_AUTOFIX_ARCHITECTURE.md). In particular, **agent reasoning** and **deterministic validation** are different jobs: the agent decides what to improve, VQS verifies only what the evidence supports.

### Prompts for a specific improvement

**Premium redesign / theme:** tell the agent, *"Improve the report's visual hierarchy, spacing, categorical colors and dropdown contrast. Use `vqs premium` to ground the design intent and `vqs theme preview/apply/audit` to build an isolated candidate; review actual rendered pages before recommending it."*

**Correct a layout defect:** tell it, *"Find and automatically fix supported overlapping or clipped visuals; keep all measure and filter semantics, preserve the original, verify the change and report only remaining blockers."*

**Prepare a full release candidate:** tell it, *"Perform VQS candidate repair, verify on real Power BI Desktop with supported controls/DAX and prepare private evidence for an independent reviewer. Don't publish or overwrite the original without explicit authorization."*


## Safety and failure behavior

- **`pass`** means the requested evidence-backed gate passed; **`fail`** means a demonstrated violation; **`blocked`** means the evidence or capability was unavailable. A sealed stage saying `repair: pass` can coexist with overall `blocked`: **the repaired report is not necessarily accepted**.
- **Do not bypass validation** by replacing the Microsoft authoring CLI with a looser static backend for a production claim. The portable `direct` backend is useful for source-only test fixtures but isn't equivalent to Microsoft authoring or real Desktop.
- **Don't send confidential PBIPs, screenshots, model caches, credentials or tenant data to cloud agents without explicit authorization.** Use a private evidence folder and follow your client's data policies; never commit them to public GitHub.
- Wrong Desktop PID, unsaved state, stale source, inaccessible native controls or unsupported map sign-in must stop the affected check, not silently turn it green.
- `AGENTS.md` is for **developing VQS itself**, not end-user setup. The [CLI guide](CLI.md), [native user guide](USER_GUIDE.md) and [release acceptance matrix](ACCEPTANCE_MATRIX.md) give implementation and testing details.

**Bottom line:** one user request → agent-led `mode=repair` → safe isolated edits → measured verification → concise result; independent promotion remains controlled.
