# From "blocked" to a verified candidate: owner decisions and the PR gate

VQS never guesses design intent. Some findings can only be fixed by a person
choosing, for example *which* font size a group of visuals should share, or
whether a repeated breakdown on two pages is deliberate. Before November 2026
such findings were a dead end. Now each one is an **answerable question**: the
owner picks an option once, and VQS applies and verifies it in a disposable
candidate.

The second half of this guide covers `vqs gate`, which reuses the same
finding identity so pull requests fail **only on problems they introduce**.

> **Boundary.** Answers authorize edits to a *disposable candidate* and scoped
> waivers. They are not G2/G4 review, G6 promotion or release approval, and
> nothing here changes or promotes the original report.

## The three-step loop

```console
vqs fix "C:/Reports/Sales.pbip" --run-id sales-1           # 1. blocked, with questions
vqs decisions template --run-id sales-1 --out answers.json  # 2. owner fills one option per question
vqs fix "C:/Reports/Sales.pbip" --run-id sales-2 --decisions answers.json   # 3. apply + verify
```

`vqs decisions template` reads the sealed run from the same run root that
`vqs fix` used (pass `--run-root` if you used a custom one) and refuses to
overwrite an existing file.

### 1. What a question looks like

This example shows a typography question for a source with complete evidence
and the `design_profile.policies.peer_typography_consistency` option enabled.
Use the decision ID and options from your own run's `needs_review` output.

```json
{
  "decision_id": "dec-c3a1e541cbe3cb7c",
  "check": "typography.format_declaration_consistency",
  "question": "Which size should every visual in cohort pivotTable/grid.textSize use?",
  "cohort": "pivotTable/grid.textSize",
  "options": [
    {"id": "size:10D", "effect": "apply",
     "label": "Use 10 for all 2 visuals in pivotTable/grid.textSize (1 edit(s) in the candidate)"},
    {"id": "size:11D", "effect": "apply",
     "label": "Use 11 for all 2 visuals in pivotTable/grid.textSize (1 edit(s) in the candidate)"},
    {"id": "accept", "effect": "waive",
     "label": "Keep the current design as intentional (owner waiver; recorded, never a pass)"}
  ]
}
```

| Option kind | Offered for | What it does |
| --- | --- | --- |
| `size:<literal>` | Font/text-size cohorts whose members are all exactly addressable | Rewrites differing explicit sizes (`format.set_explicit`) and adds the size where a visual inherits it (`format.declare_explicit`, owner-only) |
| `move:<visual>:<axis>:<value>` | Large or ambiguous overlaps with no automatic nudge | Moves one visual flush to a side of the other; each option is checked in-canvas and overlap-free against every neighbour |
| `accept` | Individual questions that offer a waiver | Records an owner waiver for exactly that finding subject |
| `defer` | An answerable question you want to revisit | Keeps the question open without applying an edit or recording a waiver |

Values come only from what the report already declares. VQS never invents a
size that none of the visuals uses.

### 2. The answers file (`vqs.decision-answers/1`)

```json
{
  "schema": "vqs.decision-answers/1",
  "source_sha256": "<copied by the template from the run>",
  "owner": "Jane Doe (report owner)",
  "answers": [
    {"decision_id": "dec-c3a1e541cbe3cb7c", "option": "size:10D",
     "note": "Match the other pivot tables"},
    {"decision_id": "dec-df6a9a65eedd2422", "option": "accept"}
  ]
}
```

| Field | Rule |
| --- | --- |
| `schema` | Must be `vqs.decision-answers/1` |
| `owner` | Required, non-empty: who decided (recorded in sealed evidence) |
| `source_sha256` | The reviewed report digest. Edit the report and every id changes |
| `answers[].option` | One of the question's option ids. Rows left empty are skipped |
| `answers[].note` | Optional short rationale, sealed with the run |

Template rows also carry `question` and `choices` for convenience; VQS ignores
them when reading answers.

### 3. What happens on the answered run

1. The report is reviewed again and decisions are re-synthesized.
2. Answers are bound to them. **Any** of the following blocks the run before a
   single byte is written: a different `source_sha256`, an unknown decision or
   option, a duplicated decision, or two options writing different values to the
   same property.
3. Chosen edits join the plan and run through the normal repair pipeline:
   precondition-checked recipes, exact-diff verification, remeasure, regression
   comparison.
4. The summary reports `owner_decisions` (who chose what), `waived_findings`
   and the usual `resolved_findings` / `remaining_findings`.

Typography and the 15% KPI row-height rule are both off by default. To see the
answer and candidate workflow with complete source evidence, use the twin-card
fixture in `tests/test_review_followups.py`. In the committed fictional Contoso
report, some visual pairs require more evidence. Answering an existing question
leaves those pairs unresolved and adoption blocked until the evidence is available.

### Seeing and adopting the result

A verified compact result lists observed changes by opaque ID and digest.
Read the private `result.json` for file names and before-and-after values.
An eligible static result includes this adoption descriptor.

```json
{"adopt": {"tool": "vqs_promote", "run_id": "sales-2-repair",
           "scope": "static", "owner_approval_required": true}}
```

Use the repair `run_id` and the private run root from your original run.
After explicit owner approval, supply those values and the approval record to
`vqs promote` or its MCP equivalent `vqs_promote`.

Adopting is the owner's call. It re-checks both digests, replaces the original
report and keeps it as `<report>.vqs-backup`. Static scope is still not native
Desktop, G2/G4 or G6 acceptance.

**Windows shell:** The legacy private `agent_summary` adoption guidance can
include a shell command quoted for **PowerShell**, not **Command Prompt**
(`cmd.exe`). This does **not** apply to `vqs.run-summary/2`: its public
`adopt` object contains structured `tool`, `run_id`, `scope` and
`owner_approval_required` fields, **never a generated shell command**.
For the compact interface, review the verified local receipt, obtain explicit
owner approval, then construct `vqs promote` arguments yourself using the
original private run root and `adopt.run_id` (or call `vqs_promote`).
If using a legacy generated command, preserve PowerShell quoting; for other
shells, quote every argument anew. Do not expose private paths via the compact
result or assume a successful static repair constitutes release acceptance.

### Outcomes

| Outcome | Meaning |
| --- | --- |
| `accepted` | Candidate passes with no waivers needed |
| `accepted_with_waivers` | Every remaining failing check is **fully** waived by the owner. `quality_after` still reports the literal rule result |
| `improved_not_accepted` | Something was fixed, something unwaived remains |
| `blocked` | Answers rejected, evidence missing, or nothing applicable |

A check counts as waived only when *every* one of its subjects was accepted.
Waiving one of two typography cohorts leaves the check open.

### What can never be waived

Missing evidence: `blocked`, `unknown` or `unsupported` findings (coverage,
oracle, model and render-evidence gaps). These have no `accept` option, and a
waiver list cannot turn them green.

### MCP agents

`vqs_run` returns the same questions in `needs_review`. Show the options to the
owner, and never choose for them. Then call `vqs_run` again with
`decisions={...}`, the same document as `answers.json`. Use
`decision_source_sha256` from the first result as `source_sha256`.

When several typography questions offer the same choice, the CLI and MCP
show a `decision_groups` entry. To choose for the whole group, put its
`decision_id` and a listed option in the answers file. Leave the member
answers empty. A group can apply a shared setting or defer its members.
To keep a particular design as intentional, use that question's individual
`accept` option.

Decision IDs bind to the reviewed source and effective style policy. If
either changes, generate new questions and collect new answers. Older answer
files remain readable, and IDs from before policy binding require a refresh.

Choose `defer` to keep a question open. A run can still apply unrelated
candidate edits and verify them. If deferred questions remain, the run
withholds acceptance and adoption guidance. A defer-only run with no safe
edits produces no candidate.

Missing measurements appear under `evidence_blockers`. Collect the
requested evidence before reconsidering those findings. When compact output
overflows, consult the full run result before answering.

## Pull-request gate (`vqs gate`)

### Minimal consumer workflow

Copy [`examples/ci/powerbi-quality.yml`](../examples/ci/powerbi-quality.yml) into the
consumer repository and replace `REVIEWED_VQS_COMMIT` with a full 40-character VQS
commit that the consumer has reviewed. The commit is deliberately not filled in here:
the action reference is part of the consumer's supply-chain decision and must be an
immutable release source, never a branch, tag, or invented future digest.

The action accepts one required repository-relative `report-path`. When a pull request
renames the report, set `base-report-path` to its old location; otherwise the head path
is used at both revisions. It reads the exact `pull_request.head.sha` and
`pull_request.base.sha` from the event, checks out and attests those revisions, rejects
lexical and physical path escapes, and installs VQS from the action's separately pinned
`github.action_path` checkout. It does not install or execute the consumer PR as VQS
code. The sample grants only `contents: read`.

Gate failures become workflow annotations on repository-relative report files. A line
number is included only when the corresponding head/base PBIR source diff proves a
changed line; otherwise the annotation remains file-level. Exit 0/1/2 retains the v2
`pass`/`fail`/`blocked` meaning below. A green action is static evidence only, not native
Desktop, G2/G4, or G6 acceptance. Exact file and line annotation placement on a
hosted GitHub pull request was verified on disposable PR #183 against
`analienx/visual-quality-system@7993e73b9b33be9034bdf3ca2258e4bf5ac35a6b`
(seeded overlap exit `1` with line-248 annotation in run `46660942644`;
reverted clean edit exit `0` with zero error annotations in run `46661210447`).

```console
vqs gate head/Sales.pbip --baseline base/Sales.pbip --sarif vqs.sarif --github
```

* **Identity.** Findings are compared by check and page, visual, cohort, or
  pair. The gate flags new findings and existing geometry that gets worse.
* **Exit codes.** `0` no regression · `1` regression · `2` head or baseline
  unreadable. A coverage issue severe enough to stop measurement (an
  unreadable visual or model document) refuses the comparison rather than
  counting as new: the gate blocks with exit `2`, because an unprovable
  revision must never read as "nothing new".
* **Geometry.** The gate compares each visual's four overflow edges and each
  pair's intersection area in PBIR canvas units. Any edge increase is a
  regression, even when another edge improves. Overlap comparisons keep the
  existing intentional background exemption. Use `--out` for the before/after
  measurements and classifications.
* **Outputs.** `--sarif` writes SARIF 2.1.0 with `baselineState` new/updated/unchanged
  for GitHub code scanning. `--github` prints `::error` annotations. `--out`
  writes the full JSON. A **blocked** gate still writes SARIF and
  annotations, as one `vqs.gate.blocked` error carrying the reason, so the
  most severe outcome is the one CI can actually see.
* **Stored baselines.** `vqs gate main/Sales.pbip --emit-baseline vqs-baseline.json`
  writes a version 3 baseline with the base source digest, effective style
  policy digest, complete geometry including zero measurements, and the
  gated `vqs xray` findings. Reuse it with `--baseline vqs-baseline.json`.
  Version 1 and 2 files block: regenerate them from the base revision using
  the head's style policy (version 2 lacks xray findings, so every existing
  consistency finding would otherwise read as new). A successful standalone capture exits `0`.
* **Waivers.** `--decisions answers.json` excuses `accept` answers bound to the
  *head* revision. Answers bound to the reviewed *base* revision (you answered
  on the original and the PR head is the candidate) excuse only subjects the
  base already had, provided the head hasn't worsened their geometry.
  A stored JSON baseline carries no reviewed
  source and accepts no base-bound answers. Answers for any other revision
  match nothing and are counted in `unmatched_waivers`.

Typical result for a change that alters one card label size with peer
typography consistency enabled:

```json
{"verdict": "fail",
 "counts": {"new": 1, "unchanged": 5, "waived": 0, "fixed": 0},
 "new": [{"check": "typography.format_declaration_consistency",
          "subject": "typography.format_declaration_consistency|cohort=card/labels.fontSize"}]}
```

A ready-to-copy GitHub Actions workflow is in
[CLI reference: pull-request gate](CLI.md#pull-request-gate-vqs-gate).

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `decision answers were written for a different source revision` | The report changed after the template was made. Re-run `vqs fix`, regenerate the template, answer again |
| `unknown or stale decision dec-…` | The id belongs to another run or revision. Use the template from the latest run |
| `pass either an owner plan or decision answers, not both` | `--plan` and `--decisions` are exclusive |
| `run predates answerable decisions` | The template run was made by an older VQS. Re-run `vqs fix` |
| A question has only `accept` | Not every member was exactly addressable, so a partial edit would leave the cohort inconsistent. Fix it in the source, or waive it |
| Gate reports `unmatched_waivers > 0` | The answers target neither the head nor the reviewed base, or a base-bound answer names a finding the change introduced. Regenerate them against the head |
| Microsoft authoring backend refuses a size edit | The metadata gate admits `fontSize`/`textSize` on `visual.objects` only. Container-title sizes (`vco.title`) can be applied in `--scope static` with `--authoring-backend direct`; Desktop/release scope requires the Microsoft backend and keeps refusing them |

## Python repair API boundary

The public `repair_candidate` API, CLI `vqs repair`, and MCP `vqs_repair`
do not accept caller-supplied owner-operation authority. Owner-only operations
use the coordinator's answer-validation flow (`vqs fix --decisions` or
`run_workflow` with decisions). Its private repair implementation receives the
exact validated operation set as trusted internal input. Python callers can
import private functions or modify process state; this separation is not a
sandbox, cryptographic signature, or authentication of the person answering.
