# VQS v0.7.0: Cheaper agent formatting path and a gate that catches consistency regressions

**Published 20 December 2026.**

VQS v0.7.0 gives AI agents a short static path for Power BI formatting work. `vqs xray --brief` shows the problems, `vqs set` makes exact all-or-nothing edits on a working copy with proof and undo, and `vqs gate` checks that a change made nothing worse. `vqs gate` now also fails on new whole-report consistency findings. Existing CLI and MCP entry points remain available.

<a id="what-is-new"></a>

## What is new

- **`vqs set` (all-or-nothing formatting edits):**
  - `vqs set COPY "VISUAL object.property=value" ...` edits many properties in one call. `--apply all|RULE` makes the exact fixes xray found.
  - Every run prints its own proof: old → new per edit, the changed files, that every other report and model file is byte-identical, xray findings before → after, Microsoft validation, and an `--undo` command.
  - Malformed or wrong-shaped `visual.json`, contradictory values and failed writes refuse the run with nothing changed. Edits are in place, so point it at a working copy.
- **`vqs xray --brief`:** a compact view of every visual (type, box, title, fields, current formatting) and each finding, marked AUTO (in `--apply all`) or OPTIONAL (judgement calls such as table width, fractional positions, a single highlighted KPI card and advisory findings).
- **`vqs agents-md FOLDER`:** writes the quick path plus Microsoft PBIR editing notes into the project's `AGENTS.md`, inside a delimited block that keeps existing notes.
- **Gate catches consistency regressions (`vqs gate`):** a new `review` xray finding, or cross-page drift that spreads to another page, is a regression. Each new item carries a `decision_id` the owner can accept on purpose.
- **New xray checks:** a single KPI card tinted differently from its row, bar or column axes that explicitly start above zero, and bars that share colours with no legend. Findings have stable IDs and, where the right value is certain, exact JSON-pointer fixes.
- **Fewer false alarms:** KPI display units and decimals are compared only between measures of the same kind (count, percent, currency), and decimals only between cards in the same units. Display-unit differences are advisory. The repeated "title edge vs slicer" warning is gone.
- **Easier first run:** `vqs --help`, the end of `vqs xray`, the VQS skill and the agent quickstart lead with the quick path. `vqs fix`/`vqs run` results list each edit as page, visual, property, old → new, and say how many whole-report findings remain. `vqs design` writes to the user's run folder by default. A flaky Microsoft schema server is retried twice and then reported as "retry when online", never as a pass.

## Measured effect (read the limits)

Codex `gpt-6.2-sol` on a synthetic 8-page report, one run per arm, API-equivalent prices. In round 4 (effort high), the VQS arm used a pre-release build (`9a1f022`):

| Task | No VQS | Plain editing notes | VQS quick path |
|---|---|---|---|
| Formatting named in the prompt | $0.132 | $0.110 | **$0.090** (−32% / −18%) |
| Open "polish pages 1–6 for leadership" | — | $0.256 | $0.348 (+36%), but fixed more by VQS's own checks |

- **Round 3 (effort xhigh, named task):** −55% vs no VQS, so the saving did not replicate at the same size.
- **Where the saving comes from:** most of it comes from the instructions, which is why `vqs agents-md` writes both.
- **On open tasks:** VQS costs more and finds more.
- **Limits:** one run per arm, nothing rendered, no human judgement. The "fixed more" score is VQS's own, which favours the VQS arm.

## Breaking change

Stored gate baselines move to `vqs.gate-baseline/3`. A version 2 baseline blocks with a message; regenerate it with `vqs gate BASE --emit-baseline FILE`.

## Install

```bash
python -m pip install ./visual_quality_system-0.7.0-py3-none-any.whl
npm install --global @microsoft/powerbi-report-authoring-cli@0.5.0
vqs --version
vqs xray "path/to/Sales.pbip" --brief
```

## Verification and limits

- **What's included:** [PR #225](https://github.com/analienx/visual-quality-system/pull/225) and the stacked [PR #227](https://github.com/analienx/visual-quality-system/pull/227).
- **What's not included:** the open WP67 render and convergence branches (#127, #181, #185, #189, #195, #199, #200, #202, #204, #207, #209, #211, #213) and the benchmark harness PR #221.
- **Guide text:** the guide `vqs agents-md` writes differs from the benchmarked text by one added line: run `vqs set` on a working copy.
- **Release process:** the version bump shipped inside PR #227 rather than a separate release PR, so one CI run covers the release content.
- **MCP:** `vqs set` and `xray --brief` are CLI-only. MCP-only agents still get the `vqs_xray` map and the candidate-repair route.
- **Reviews:** author-side only (Claude, posted as COMMENT reviews). **No independent verifier has reviewed this release**, and there is no report-level G2/G4/G6 acceptance.
- **Known limits:**
  - [#226](https://github.com/analienx/visual-quality-system/issues/226): `vqs fix` blocks on matrices with a drill-down row hierarchy, including both bundled Contoso examples.
  - Unit and decimal grouping are static heuristics. Full-precision KPI values and auto-scaled line axes need rendering to see.
  - `vqs set` edits the report it is given.
