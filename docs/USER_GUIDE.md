# VQS user guide

End-to-end workflows with copy-paste commands. Command details live in
[CLI.md](CLI.md); gates and test IDs in
[ACCEPTANCE_MATRIX.md](ACCEPTANCE_MATRIX.md).

<a id="setup"></a>

## Start with the published release

Download the [v0.6.0 wheel and SHA256SUMS](https://github.com/analienx/visual-quality-system/releases/tag/v0.6.0). From the download directory, print the wheel's hash:

```bash
python -c "import hashlib; from pathlib import Path; print(hashlib.sha256(Path('visual_quality_system-0.6.0-py3-none-any.whl').read_bytes()).hexdigest())"
```

Compare the printed value to the wheel's line in `SHA256SUMS`. If they differ, stop and download the files again. Then install and run:

```bash
python -m pip install ./visual_quality_system-0.6.0-py3-none-any.whl
npm install --global @microsoft/powerbi-report-authoring-cli@0.5.0
vqs doctor
vqs xray "path/to/Sales.pbip"
vqs design "path/to/Sales.pbip" --out "private/design-01"
```

Use `--propose` to plan only, or `--desktop` for opt-in native review with the supported Bridge and modeling tools. The legacy `vqs fix` workflow below remains available.

`doctor` reports available capabilities; it does not install missing tools. A source review can run without Power BI Desktop, but production authoring requires the pinned Microsoft validator. See [capabilities and limits](CAPABILITIES.md).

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
model cycles — all offline:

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
whole-page review with geometry calibration blocked — no coordinate
transform is claimed.
`request-review` re-verifies the binding and emits an **unapproved**
observation template — it never approves anything itself.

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
`image_review_required` — release needs a capable image review of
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

## Privacy rules

Renders may show business data. Keep renders, bundles, `.abf`
caches, credentials, and `.vqs-runs/` out of public git (all
gitignored by default). Never attach real screenshots to public
issues; use hashes, page/visual IDs, and finding descriptions.
Cloud submission of data or images requires explicit owner approval and must follow the applicable organization data-handling and privacy policies.
