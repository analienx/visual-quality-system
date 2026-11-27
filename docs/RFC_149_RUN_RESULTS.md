# Sealed coordinator results

Draft for independent review of [#149](https://github.com/analienx/visual-quality-system/issues/149)
and [WP-46](https://github.com/analienx/visual-quality-system/issues/177). The
current coordinator seals the stage ledger before constructing the return
value. A successful stage seal cannot tell a consumer whether the returned
summary or its changes came from that run. This draft specifies the new
commit point and what a reader must verify.

## Exact artifacts

The versioned parent manifest is `vqs.run-manifest/2`. The `pipeline` remains
`vqs.run/1`. Required terminal fields are listed below. Unknown versions fail
closed. Required fields may only be null where documented.

| Field | Shape and checks |
| --- | --- |
| `schema`, `pipeline` | Exact version strings above |
| `run_id`, `resumed_from` | Safe single-segment run IDs. `resumed_from` is null for a fresh run. |
| `status`, `sealed` | `completed`, `failed`, or `blocked`. `sealed` is true. |
| `params` | Existing coordinator resume parameters. The source, model, facts, config, effective policy, plan and answers digest fields keep their current names. The result independently binds these fields to the inputs it examined. |
| `event_count`, `events_sha256` | Positive event count and digest of the exact JSONL bytes |
| `artifacts` | Exactly `stages` and `result`, each an object containing a fixed `path` (`stages.json` or `result.json`) and `sha256` |
| `bindings` | Object with `tool: vqs.run/1` and `child_runs_sha256` |
| `sealed_sha256` | Digest of the canonical manifest bytes with this one field removed |

Every digest is a lowercase 64-character SHA-256 hex string. Canonical bytes
use UTF-8 without a BOM, Python JSON with sorted keys, compact separators,
`ensure_ascii=False`, `allow_nan=False`, and exactly one terminal LF. Producers
and verifiers hash the bytes that were published. Readers reject duplicate
keys, non-finite numbers and unknown structure. Bound manifest and result reads
to 32 MiB each, JSON nesting to 64, and strings and collection counts to the
file limit. Reach a bound or parse error by returning blocked. Each JSONL
line uses the same strict reader and the event log is bounded to 64 MiB.

`result.json` has exactly five top-level fields.

| Field | Shape and checks |
| --- | --- |
| `schema` | `vqs.run-result/1` |
| `envelope` | Complete private `vqs.run/1` result, including the ordered stages, findings, plan, summary and next actions. Its run ID and verdict match the terminal manifest and event. |
| `identities` | `run_start` and `run_end` each have `source_sha256` and `model_sha256`, plus `status` (`verified`, `inapplicable`, or `blocked`). `candidate` carries the same shape. Also bind `config_sha256`, `effective_policy_sha256`, `facts_sha256`, `plan_sha256` and `decisions_sha256`. |
| `changes` | `declared_plan_sha256`, `verification` (`verified`, `not_run`, or `blocked`), `files` and `problems`. The declared plan remains in the envelope. |
| `child_runs` | Ordered array of objects with `stage`, `run_id`, `pipeline`, `status`, `manifest_sha256` and `bindings`. |

Facts-only inputs have inapplicable source identities. A report-backed run
needs verified run-start and run-end source digests. A report with no local
model can use a null model digest only when the requested scope can proceed
with source alone and the report declares no unresolved model dependency.
An absent candidate is inapplicable. A present candidate requires verified
source and model digests where applicable. The optional input digests are
null only where those inputs were absent. Source or model drift blocks the
result. Digests come from the existing PBIR source and TMDL model functions.

The returned envelope is the verified stored envelope plus one additive
`result_ref` with `schema`, `run_id`, `path: result.json` and `sha256`. The
stored envelope has no `result_ref`. Its ordered stages must equal the
decoded sealed `stages.json` array. The terminal JSONL event fields are
`kind` (the manifest status), `verdict` (pass, fail, or blocked),
`result_sha256`, `stages_sha256` and `child_runs_sha256`. The event carries
no parent manifest digest.

## Verification and recovery

- The coordinator claims an exclusive lease for the parent run ID using the
  existing artifact lock with a unique owner token, then creates the run
  directory exclusively. A conflicting writer stops. Release only the owned
  lease. An interrupted attempt stays immutable and requires a new run ID.
- Publish `result.json` and `stages.json` through unique same-directory
  temporary files, flush both and atomically replace each destination. Append
  and flush the one terminal event. Flush and atomically publish the manifest
  last. Sync the containing directory where the OS supports it. On hosts
  without directory sync, a machine failure can lose a published entry and
  the next reader must verify the whole sequence again.
- A missing, unsealed or inconsistent manifest makes the attempt incomplete,
  even with a terminal event present. Status and result consumers apply this
  check before returning terminal success. Retrying uses `resumed_from` and a
  fresh run ID. Revalidate source, model, facts, config, plan and candidate
  bindings. Reuse independently sealed child work only. An interrupted
  parent's unsealed stages and result do not authorize reuse.
- Bind children only for stages that produced a sealed run: `review` and
  `remeasure` use `vqs.check/1`, `repair` uses `vqs.repair/1`, and a sealed
  runtime verification uses `vqs.verify-runtime/1`. Resolve each child by
  validated ID under the same physical run root. Sort by stage and run ID.
  Reject duplicates, inconsistent stage bindings, unsealed children and
  changed manifest bytes. Require source/model bindings for the reviewed
  subject and original/candidate bindings for repair and runtime verification.
  Verify children before sealing and before exposing their evidence.
- Independently walk the original and candidate report roots using the same
  relative-path and file-byte universe as repair tree confinement. Reject
  symlinks, junctions, reparse points, hardlinks, nonregular files and
  case-folding path collisions. Sort normalized POSIX paths. Each changed file
  records `path`, `kind` (`add`, `delete`, or `modify`), `before_sha256` and
  `after_sha256`. Only the absent side of an addition or deletion is null.
  Each entry also has `json_changes`, a list sorted by `pointer`. Each
  change carries `pointer`, `before`, and `after`. Use standard JSON Pointer
  escaping (`~` becomes `~0`, `/` becomes `~1`). A side is
  `{"present":false}` when absent or `{"present":true,"value":...}` when
  present, including actual nulls. Readable non-JSON files have an empty
  `json_changes` list.
  Any unreadable or undeclared difference blocks verification.
- Legacy manifests remain readable as sealed stage ledgers. They lack
  full-result proof. Compact CLI and MCP output derives from verified v2
  results and exposes run IDs, counts, classifications and digests. Keep
  private paths, raw answers and plan values in the private full result.
  Overflow returns the result reference and complete decision/blocker
  counts and digests. Adoption guidance requires the verified result and
  a current source and candidate check. Owner approval remains separate.

Require fault injection after each publication step, malformed and oversized
records, duplicate keys, file and child substitution, wrong subject bindings,
changed inputs, and legacy receipts. Run the installed CLI and MCP on Windows
and Linux with two unrelated fictional projects. Data and analytical claims
still require their own scope-bound evidence from [#131](https://github.com/analienx/visual-quality-system/issues/131)
and [#142](https://github.com/analienx/visual-quality-system/issues/142).
