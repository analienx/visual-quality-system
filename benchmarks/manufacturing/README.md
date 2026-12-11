# Manufacturing Operations benchmark v1

Independent fictional PBIP benchmark, tracked in #188 and #16. No external data source or corporate data. Seed 2604, five 1440 × 1000 pages, four tables, three relationships, 216 fact rows, twelve explicit measures.

## Generate and score

From repository root, use Python 3.11+ and a new short output directory:

```sh
python benchmarks/manufacturing/generate_manufacturing.py --out runs/mfg-v1 --seed 2604
python benchmarks/manufacturing/score_source.py --fixture runs/mfg-v1 --candidate PATH_TO_REPAIRED_PBIP --out runs/source-score.json
```

Only `seeded/Manufacturing Operations.pbip` is a fixer/reviewer input. Keep the clean reference and oracle separate. The 14 oracle entries are source mutations, not independent confirmed visual defects. Render-dependent risks require actual pixel confirmation. The clean reference is static-clean, not certified. Same seed produces byte-identical manifests. A different seed changes data only. The scorer compares exact source reference values, flags unintended control/nonseeded visual and page metadata changes, and checks model source bytes. Alternative valid repairs require independent adjudication. Source scoring is never rendered acceptance.

## Source preflight

Use an independently downloaded, checksum-verified release installation. Test CLI version/doctor and MCP initialize/tools/list. Run the installed VQS on both Contoso and Manufacturing with inventory, cycles on the model definition, and spacing-audit. Expected at v0.4.0: clean manufacturing zero static findings, seeded 11 static findings, zero on unchanged control; both models acyclic. Existing CI discovers the benchmark tests automatically on Windows and Ubuntu.

## Native acceptance

Use the standard installed coordinator sequentially with disposable candidates and a unique private run root. Obtain explicit owner permission for local Desktop and external image uploads before executing. Example command shape (replace placeholders):

```text
vqs fix "REPORT.pbip" --scope release --config PRIVATE_AUTHORIZED_CONFIG.json --run-root PRIVATE_RUN_ROOT --run-id UNIQUE_RUN_ID --reviewer muse:page_composition --specialist-provider muse:high:PINNED_AVAILABLE_MODEL --report-out PRIVATE_RESULT.json
```

Never automatically answer owner decision questions. Validate the entire populated canvas, source/data binding, supported selection/clear/restore and DAX parity. Measure actual Bridge screenshot invocations and produced images separately; share verified captures across analytical passes, require fresh runtime attestation for cross-revision reuse. Retain before/after margins, gutters, internal padding, clipping and occlusion evidence. Score only after repair. Record false positives, unintended changes, and runtime failures. Native G0-G4 and G6 remain governed by #16 and the [acceptance matrix](../../docs/ACCEPTANCE_MATRIX.md).

## Group compatibility challenge

Use `--grouped` to produce the supplementary schema-valid visualGroup case. At v0.4.0, Microsoft validation succeeds but VQS inventory refuses its group container (visual_metadata_incomplete). Preserve this separate challenge, not silently flatten it to claim support. It is not a mandatory primary benchmark input.

All real runtime evidence stays private under ignored runs/. No screenshots, caches, personal paths or credentials in Git. Neither a static score nor CI success is native certification.

### Two-subject preflight helper

```sh
python benchmarks/manufacturing/run_preflight.py --vqs PATH_TO_INSTALLED_VQS --contoso "examples/contoso-retail/Contoso Retail.pbip" --manufacturing "runs/mfg-v1/seeded/Manufacturing Operations.pbip" --out runs/preflight-unique
```

This wrapper executes source-only inventory, model-cycle analysis and spacing audit, preserving raw JSON and stderr privately. A nonzero cycle-analysis result blocks preflight. At the v0.4.0 tag the actual Contoso subject reports 30 spacing findings and a blocked dependency check (nested let inside a let binding hides later bindings: unsupported by static scope analysis). Manufacturing passes the dependency check and reports its expected 11 spacing findings. Neither subject has been live-certified by this run. The metric names in benchmark-spec.json are the required native measurement fields, not fabricated results.
