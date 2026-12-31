# Agentic Power BI Design Benchmark (Issue #220)

Independent, controlled paired A/B evaluation harness for [Issue #220](https://github.com/analienx/visual-quality-system/issues/220): measuring whether an intelligent Power BI coding agent produces **better visual design and analytical storytelling, at lower total resource cost or with greater reliability**, when **VQS** is available compared with an identical baseline agent without VQS.

> **Current status (P0 foundation):** Protocol, rubric, 10-task pilot manifest, separate correctness oracles, paired runner, thin CLI adapters, blind packet assembler, statistical analyzer, and offline unit tests are implemented. **No paid pilot or confirmatory agent runs have been executed yet**, and **no product effectiveness claim is made**.

## Baseline tool parity and observed versions

Both arms (**A: realistic baseline** and **B: VQS available**) receive identical model/reasoning settings, task briefs, resource budgets, and official Microsoft Power BI tools. Arm A has no VQS package, MCP config, or VQS instructions exposed; Arm B adds pinned VQS (`v0.5.0`) on an **intention-to-treat** basis (VQS calls are optional and actual adoption is logged).

| Component | Arm A (Baseline) | Arm B (VQS available) | Pinned / observed version |
| --- | --- | --- | --- |
| VQS CLI / MCP (`vqs`, `vqs-mcp`) | Not exposed | Exposed (optional, ITT) | `0.5.0` |
| Microsoft Report Author CLI (`powerbi-report-author`) | Exposed | Exposed | `0.5.0` (skill `1.0.5`, `bc42aaf7`) |
| Microsoft Desktop Bridge CLI (`powerbi-desktop`) | Exposed | Exposed | `1.0.0` |
| Microsoft Modeling MCP (`powerbi-modeling-mcp`) | Exposed | Exposed | `0.5.0-beta.16` |
| Power BI Desktop (hosted runner / local observed) | Same host | Same host | `2.160.1233.0` hosted / `2.159.883.0` local |
| Agent harness adapters | Identical | Identical | `claude` `2.1.340` (`--bare --strict-mcp-config`), `codex` `0.154.0` (`--ephemeral --ignore-user-config`) |
| Python & custom agent scripts | Permitted | Permitted | Python `>=3.11` (`3.12.10` observed) |

## Resource budget proposal (awaiting explicit approval)

No paid model calls are executed until the owner approves the budget and reviewer panel:

| Stage | Scope | Per-run cap (standard / complex / multi-page) | Upper-bound API cap | Human review panel |
| --- | --- | --- | --- | --- |
| P0 smoke pair | 1 in-repo task (`pilot-D1`), 2 mock or 2 live runs | Mock: `$0` / Live smoke: `<= $8` | `$0` (mock) / `<= $16` (live smoke) | Engineering verification only |
| P0 10-task pilot | 10 tasks x 2 arms x 1 rep = 20 runs (1 model) | `$4` / `$8` / `$10` | `<= $136` upper bound | 3 independent reviewers (calibration) |
| P1 confirmatory (1 model) | 30 tasks x 2 arms x 2 reps = 120 runs | Revised by pilot power analysis | Approved post-pilot | >= 3 independent human reviewers / pair |
| P1 confirmatory (2 models) | 30 tasks x 2 arms x 2 reps x 2 models = 240 runs | Revised by pilot power analysis | Approved post-pilot | >= 3 independent human reviewers / pair |

## Directory layout

- `protocol.json` - Pre-freeze machine-readable protocol (arms, randomization, checkpoints, budgets, provisional thresholds, bootstrap settings, ablations).
- `prompts/` - Byte-for-byte shared `task_template.md`, `arm_a_baseline.md`, and `arm_b_vqs.md`.
- `rubric/` - Anchored 100-point rubric (`rubric.json`, 7 dimensions summing to 100) and blind rating form schema (`review_form_template.json`).
- `tasks/pilot_corpus.json` - 10-task pilot corpus manifest (2 per category A-E; 4 immediately runnable on repo Contoso fixtures, 6 pending curated redistributable fixtures).
- `tasks/oracles/pilot_oracles.json` - Independent correctness oracles stored separately from agent briefs.
- `common.py` - Pure-stdlib PBIP hashing, atomic JSON writes, path/secret sanitization, deterministic counterbalanced randomization, and environment inventory.
- `adapters/` - Thin agent/capture interfaces (`mock.py`, `claude_code.py`, `codex_cli.py`, `desktop_preview.py`).
- `run.py` - Thin paired A/B runner with fresh isolated workspaces, checkpoints, failure persistence, standardized 1x infra retry, and resumable trial IDs.
- `evaluate.py` - Independent correctness oracle (`PASS`/`FAIL`/`NOT_RUN`, never uses VQS scores as judge) and blind reviewer packet assembler with automated leak detection.
- `analyze.py` - Coverage validation, failure-aware primary scores, stratified paired task-cluster bootstrap 95% CIs, one-sided non-inferiority bounds, censored equal-quality reach analysis, ICC/ordinal agreement, and pilot power estimator.

## Reproducing offline verification

```bash
# Run offline unit tests (protocol, randomization, mock A/B pair, broken artifacts, leak checks, statistics)
python -m pytest -q tests/test_agentic_design_benchmark.py

# Run a zero-cost mock A/B smoke pair on disposable Contoso (never modifies originals)
python benchmarks/agentic-design/run.py --task pilot-D1 --adapter mock --out ./tmp-smoke-trial --seed 20261209

# Evaluate independent correctness and build anonymized blind packets
python benchmarks/agentic-design/evaluate.py --trial-dir ./tmp-smoke-trial --out ./tmp-smoke-eval

# Inspect installed environment and CLI versions (read-only)
python benchmarks/agentic-design/run.py --inventory
```

## Limitations

- `benchmarks/agentic-design/` is completely standalone (zero imports from `vqs`) so Arm A can execute without VQS installed and evaluation remains independent of VQS scoring.
- Live DAX numeric oracle checks require an attached Desktop + Modeling MCP runtime; without one they explicitly report `NOT_RUN` (never `PASS`).
- 6 of the 10 pilot manifest entries (`pilot-A2`, `pilot-B2`, `pilot-C1`, `pilot-C2`, `pilot-D2`, `pilot-E2`) require curating and hashing redistributable public/fictional PBIP fixtures before executing the full 10-task pilot.
- Paid remote runs should only be triggered via explicit manual dispatch of `.github/workflows/agentic-design-benchmark.yml` with an approved cost cap.
