# Guard pull requests, and accept a deliberate change

`vqs gate` compares a changed report with the original and fails only on what the change made worse. The owner can accept a single finding on purpose; everything else stays blocked.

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

<a id="owner-decisions"></a>

## Accept a deliberate change

Every new finding carries a `decision_id`. If the report's **owner** wants the change, they write an answers file:

```json
{
  "schema": "vqs.decision-answers/1",
  "source_sha256": "<source_sha256 of the changed report, from vqs gate --out result.json>",
  "owner": "Jane Doe (report owner)",
  "answers": [
    {"decision_id": "dec-df6a9a65eedd2422", "option": "accept", "note": "Overlap is intended"}
  ]
}
```

```console
vqs gate head/Sales.pbip --baseline base/Sales.pbip --decisions answers.json
```

- An answer belongs to one exact version of the report. After any edit the ids change and the answer no longer counts; `unmatched_waivers` shows how many did not match.
- Missing evidence (`blocked`) cannot be accepted.
- An AI agent shows the finding and waits. It never accepts one itself.
