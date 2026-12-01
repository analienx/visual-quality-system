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
| `params` | Required resume object, defined below |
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

`params` has exactly these keys.

- `mode` is review, propose, or repair. `scope` is static, desktop, or
  release. `authoring_backend` is the selected backend and `fixer_id` is
  the declared fixer string.
- `report_dir`, `model_dir`, `candidate_root` and `plan_path` are private
  paths or null when that input was absent.
- `source_sha256`, `model_sha256`, `facts_sha256`, `plan_sha256`,
  `decisions_sha256` and `authoring_attestation_sha256` are digests or
  null when the input was absent or could not be bound. A required but
  unbound identity blocks the result.
- `config_sha256` and `effective_policy_sha256` are always digests. Use
  the coordinator's existing canonical config digest and
  `vqs.config.policy_sha256`, respectively. The latter hashes the two
  fully resolved style booleans in sorted, compact UTF-8 JSON without a
  trailing newline.

`result.json` has exactly five top-level fields.

| Field | Shape and checks |
| --- | --- |
| `schema` | `vqs.run-result/1` |
| `envelope` | Complete private `vqs.run/1` result, including the ordered stages, findings, plan, summary and next actions. Its run ID and verdict match the terminal manifest and event. |
| `identities` | `run_start` and `run_end` each have `source_sha256` and `model_sha256`, plus `status` (`verified`, `inapplicable`, or `blocked`). `candidate` carries the same shape plus `original_tree_sha256` and `candidate_tree_sha256`. Also bind `config_sha256`, `effective_policy_sha256`, `facts_sha256`, `plan_sha256` and `decisions_sha256`. |
| `changes` | `declared_plan_sha256`, `verification` (`verified`, `not_run`, or `blocked`), `files` and `problems`. The declared plan remains in the envelope. |
| `child_runs` | Ordered array of objects with `stage`, `run_id`, `pipeline`, `status`, `manifest_sha256` and `bindings`. |

Facts-only inputs have inapplicable source identities. A report-backed run
needs verified run-start and run-end source digests. A report with no local
model can use a null model digest only when the requested scope can proceed
with source alone and the report declares no unresolved model dependency.
An absent candidate is inapplicable and its tree digests are null. A present
candidate requires verified source and model digests where applicable, and
both original and candidate tree digests from `vqs.repair.execute.tree_digest`.
The optional input digests are
null only where those inputs were absent. Source or model drift blocks the
result. Digests come from the existing PBIR source and TMDL model functions.

The returned envelope is the verified stored envelope plus one additive
`result_ref` with `schema`, `run_id`, `path: result.json` and `sha256`. The
stored envelope has no `result_ref`. Its ordered stages must equal the
decoded sealed `stages.json` array. The terminal JSONL event fields are
`kind` (the manifest status), `verdict` (pass, fail, or blocked),
`result_sha256`, `stages_sha256` and `child_runs_sha256`. The event carries
no parent manifest digest. The manifest status and event kind map
`completed` to `pass`, `failed` to `fail`, and `blocked` to `blocked`.
The terminal event and stored envelope must agree on that verdict.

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
  Hash the canonical bytes of that exact sorted array as
  `child_runs_sha256`. Each `manifest_sha256` hashes the child's entire
  published manifest file, including its own seal field.
  Reject duplicates, inconsistent stage bindings, unsealed children and
  changed manifest bytes. The child `bindings` contains exactly
  `source_sha256`, `model_sha256`, `original_tree_sha256` and
  `candidate_tree_sha256`. Review binds the original input and remeasure
  binds the candidate. Both use null tree digests. Repair and runtime
  verification bind the original report source and model plus both tree
  digests. Match these values against the child's sealed evidence and the
  corresponding parent identities. Absent mandatory child evidence blocks.
  Verify children before sealing and before exposing their evidence.
- Independently walk the original and candidate report roots using the same
  relative-path and file-byte universe as repair tree confinement. Reject
  symlinks, junctions, reparse points, hardlinks, nonregular files and
  case-folding path collisions. Bound the inventory across both trees to
  32,768 entries, each normalized UTF-8 relative path to 4,096 bytes, and each
  file read to 32 MiB. Charge file content and every relative path plus two
  delimiter bytes against a shared 64 MiB budget. This includes unchanged
  files bound by the tree digests. Block when a limit is exceeded and sort
  the normalized POSIX paths.
  Each changed file records `path`, `kind` (`add`, `delete`, or `modify`), `before_sha256` and
  `after_sha256`. Only the absent side of an addition or deletion is null.
  Each entry also has `json_changes`, a list sorted by `pointer`. Each
  change carries `pointer`, `before`, and `after`. Use standard JSON Pointer
  escaping (`~` becomes `~0`, `/` becomes `~1`). A side is
  `{"present":false}` when absent or `{"present":true,"value":...}` when
  present, including actual nulls. Files ending in `.json`, `.pbir`, or
  `.pbip` must parse as JSON. A malformed document blocks verification.
  A readable changed `.tmdl`, `.png`, `.jpg`, `.jpeg`, or `.webp` file
  may carry an empty `json_changes` list when the confinement verifier
  authorizes that path. Any unreadable, unsupported or undeclared difference
  blocks verification.
- Legacy manifests remain readable as sealed stage ledgers. They lack
  full-result proof. Compact CLI and MCP output derives from verified v2
  results and exposes run IDs, counts, classifications and digests. Keep
  private paths, raw answers and plan values in the private full result.
  Overflow returns the result reference and complete decision/blocker
  counts and digests. Adoption guidance requires the verified result and
  current source, model and tree digest checks. Owner approval remains
  separate. Legacy full `vqs.run/1` CLI and MCP output remains a private
  compatibility route with stage-ledger proof. Compact summary and modern
  MCP projection require verified v2 result evidence.

Require fault injection after each publication step, malformed and oversized
records, duplicate keys, file and child substitution, wrong subject bindings,
changed inputs, and legacy receipts. Run the installed CLI and MCP on Windows
and Linux with two unrelated fictional projects. Data and analytical claims
still require their own scope-bound evidence from [#131](https://github.com/analienx/visual-quality-system/issues/131)
and [#142](https://github.com/analienx/visual-quality-system/issues/142).

## Compact CLI and modern MCP interface for independent review

The owner approved one compact projection for both surfaces on 27 November
2026. Absolute local paths and full values stay in the private receipt.
The following proposal leaves the private receipt producer and reader intact.

### Entry points and verification

- `vqs run --summary`, `vqs fix`, and the compact `vqs_run` projection on
  modern MCP use `vqs.run-summary/2`. MCP text and `structuredContent` encode
  the same object. Unflagged full `vqs run`, explicit `--report-out`, and the
  legacy MCP full route retain the existing private envelope. Other MCP
  tools keep their current response contracts.
- Resolve the parent result inside the invocation's private run root. Read
  it with `read_result(run_dir, current=True)`. Bind the returned reference
  to the run ID, fixed `result.json` path, schema and exact bytes. Derive
  the projection from the verified stored envelope and receipt fields.
- A historical stage ledger, absent result reference, failed verification,
  source drift or changed candidate produces a `blocked` compact response
  with a fixed reason code. The compact CLI exit uses the projected verdict.
  The full private route retains its original terminal result semantics.

### Fields and privacy

| Field | Shape |
| --- | --- |
| `schema`, `tool`, `status` | `vqs.run-summary/2`, `vqs.run`, and `verified`, `blocked`, `compact_overflow` or `private_details_required` |
| `run_id`, `result_ref` | Validated run ID or null. Reference carries verified `schema`, `run_id`, `path`, and `sha256`, or is null if verification failed |
| `verdict`, `outcome` | `verdict` is `pass`, `fail`, or `blocked`. `outcome` is `accepted`, `accepted_with_waivers`, `proposal_ready`, `regressed`, `improved_not_accepted`, `no_safe_fix`, `not_accepted`, `failed`, or `blocked` |
| `source_sha256`, `model_sha256` | Verified run-start identities or null when unavailable or inapplicable |
| `changes` | `{verification, files}`. `verification` is `verified`, `not_run`, `blocked`, or `unavailable`. Each projected file is `{change_id, kind, before_sha256, after_sha256, json_change_count}` with `kind` in `add`, `delete`, `modify`. A missing add/delete side is null. Hash the canonical private file record for `change_id`. Neither paths nor changed values are projected |
| `needs_review`, `decision_groups` | Questions are `{decision_id, check, question, options}`. Groups are `{decision_id, label, members, options}`. Each option is `{id, label, effect}` with effect `apply`, `defer`, or `waive`. `members` is the list of question IDs |
| `evidence_blockers` | Rows `{check, blocker_id, classification}`. Hash the canonical private blocker record for `blocker_id`. `classification` is `unsupported` |
| `decision_source_sha256` | Digest required by `vqs.decision-answers/1`, or null |
| `adopt` | Null or `{tool: vqs_promote, run_id, scope: static, owner_approval_required: true}` for a verified repair child of a stored `static` run only. The caller reuses the invocation's private run root |
| `counts`, `digests` | Both objects have exactly `needs_review`, `decision_groups`, `evidence_blockers`, and `changes`. Counts are nonnegative integers. Digests are lowercase SHA-256 |
| `reason_code` | Null, `preflight_blocked`, `receipt_missing`, `receipt_unverifiable`, `unsupported_result_shape`, `unsafe_display_fields`, or `response_over_budget` |

All listed keys appear in every response. Except for explicitly nullable
fields, all leaf strings and collections are required. Enforce the existing
portable run ID constraint and reject controls and path separators in IDs.
Questions and options keep their original sealed order. Groups sort by
decision ID and group members and options sort by ID. Blockers sort by
`blocker_id`. Changes follow the private receipt's normalized path order.
The canonical inputs for counts and digests are the full ordered question and
group projections, full ordered blocker projection and full verified file
projection respectively, before any field safety or byte-budget suppression.
Use the private receipt canonical JSON encoding for every hash, including the
empty aggregate array when a collection has zero entries. Exclude unverified
file rows from both the projection and its aggregate.

Both surfaces use the same allowlist and emit no filesystem paths in display
fields. The fixed `result_ref.path` is the literal receipt name `result.json`.
Do not copy exception messages, source or candidate paths, raw notes, plans,
JSON-pointer values, raw answers, shell commands or status prose. Display fields reject absolute, drive-qualified, home-relative, traversal and
unrecognized relative paths, backslashes, Unicode controls, bidi format
characters and line/paragraph separators (also after Unicode NFKC normalization).
The only forward-slash exemptions are **specific VQS semantic grammars**:
typography cohorts such as `pivotTable/grid.textSize`,
`card/labels.fontSize` and visual-container title `card/vco.title.fontSize`;
plus cross-page visual references with a 12–40-character lowercase hexadecimal
page or visual ID: `Executive_overview/364c01f845a43686f504`,
`d9bc3b8f90439bcc/what-drives-sales`, or Desktop-generated ID pairs such as
`1234567890abcdef1234/0123456789abcdef0123`. These are **entire semantic
tokens**, not path fragments: absolute, nested, trailing-path, traversal,
encoded or confusable separators still fail closed. The colon-delimited
generated geometry option `move:card1:x:320` is likewise allowed without admitting
Windows drive-relative paths such as `C:private.json`. All other slash or
drive-like strings remain unsafe, including embedded paths. A failing display
field suppresses the complete set of detailed rows, never alters a choice.

### Response states

| Status | Reason | Identity and aggregates | Details and adoption | Verdict and CLI exit |
| --- | --- | --- | --- | --- |
| `verified` | null | Verified reference, available digests, original aggregates | All projected lists. `adopt` is conditional | Stored verdict and outcome. `pass` 0, `fail` 1, `blocked` 2 |
| `blocked` | `preflight_blocked` for validation blocked *before* any run directory exists; `receipt_missing` for absent result reference on an existing run; `receipt_unverifiable` for verification failure; `unsupported_result_shape` for invalid enum, output shape, or compact-safe parent run ID | Safe invocation ID if available, otherwise null. Null reference and source/model/decision digests. Zero counts and empty-array digests | Empty lists, unavailable changes, null `adopt` | `blocked`, `blocked`, 2 |
| `private_details_required` | `unsafe_display_fields` | Verified reference, available digests, original aggregates | Empty lists, unavailable changes, null `adopt` | `blocked`, `blocked`, 2 |
| `compact_overflow` | `response_over_budget` | Verified reference, available digests, original aggregates | Empty lists, unavailable changes, null `adopt` | `blocked`, `blocked`, 2 |

The budget is 6,000 bytes for indented UTF-8 JSON and its ending LF. If the
complete safe response exceeds it, apply the overflow state above. Define a
bounded compact **parent** run ID of at most 96 UTF-8 bytes so every fallback
can fit. The coordinator's sealed repair child adds `-repair`, so adoption
may safely carry a child ID up to 103 UTF-8 bytes; validate it as a physical
single path segment, not against the parent's 96-byte projection ceiling.
A verified stored receipt with a blocked/unavailable run-start source identity
keeps its independently verified `result_ref` and aggregate evidence, while
`source_sha256`/`model_sha256` are null. A triage decision digest from such
a receipt is not independent source attestation. `status: verified` describes
the **receipt**, never implies report acceptance.
Apply display safety before size overflow. Adoption guidance requires current
source, model where applicable, and candidate identities, verified changes,
a sealed repair child, stored acceptance, no unresolved or deferred owner
questions and no evidence blockers. Verified Desktop and release results keep
`adopt` null until an equally scoped route is reviewed. Promotion still
requires explicit owner approval.

Review the field and version migration above before enabling the new wire
shape. Tests cover CLI and modern MCP equality, legacy full compatibility,
absolute paths and controls in report-derived strings, source/model/candidate
drift, malformed or swapped references, observed versus proposed edits,
unwaivable blockers, deferred questions, overflow digests, Desktop or release
scope without static adoption guidance, and installed Windows and Linux parity.
