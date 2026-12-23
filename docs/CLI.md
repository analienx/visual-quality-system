# VQS command reference - versioned CLI/MCP

**Component boundary:** The CLI below is the primary **Power BI** VQS
interface. Word/DOCX native steps remain in separately invoked
`scripts/word_p*.py` and optional `.[word-pages]` dependency
group. The Python release validator `vqs.acceptance.run_acceptance`
supports explicit `release_scope=powerbi-core|word-docx|combined`;
this field is **not** a documented CLI flag. See
[architecture](ARCHITECTURE.md) and [acceptance](ACCEPTANCE_MATRIX.md).

Install the [v0.10.0 release wheel](https://github.com/analienx/visual-quality-system/releases/tag/v0.10.0) with `pip install <wheel-file>` (use `pip install -e .` only for development) to expose the `vqs`
entry point. Every command below was executed against synthetic fixtures
during development; see `tests/test_pipeline.py` and
`tests/test_validate_commands.py` for runnable shapes.

Exit codes: `0` pass, `1` demonstrated violation, `2` blocked
(environment, capability, or input prevents a verdict). The supported static
workflow does not establish native Desktop or live-data acceptance. Advanced
backend commands have their own readiness and authorization requirements;
no command grants a report's release approval.

**The commands most people need:** [`restyle` and `fleet`](#restyle-a-report), [`xray`](#x-ray-read-only-whole-report-map),
[`set`](#formatting-edits-on-a-working-copy-vqs-set), [`gate`](#pull-request-gate-vqs-gate),
[`look` and `reader`](#see-the-pages). The [user guide](USER_GUIDE.md) shows how they work together. The other
commands belong to the slower repair and evidence workflows ([advanced workflows](ADVANCED_WORKFLOWS.md)), where
`vqs run` executes the whole sequence with sealed stage evidence.
`vqs --version` prints the package version and `python -m vqs`
works anywhere the installed `vqs` does.


<a id="restyle-a-report"></a>
## Restyle a report (`vqs restyle`)

```bash
vqs restyle "Sales.pbip" --gallery                          # HTML page: your layout sketched in every palette
vqs restyle "Sales.pbip" --palette petrol-gold --mode dark  # themed copy; the original is never changed
vqs restyle "Sales.pbip" --brand "#0B5FFF,#FF7A00"          # the same, from 1-3 of your brand colours
vqs restyle "Sales.pbip" --style "Best.pbip"                # make it look like another report
vqs fleet "C:/Reports" --style "Best.pbip"                  # the same for every report in a folder
```

- **What it writes:** a new folder with the themed report, its model and `.pbip`. `--out DIR` chooses the folder; the default is a new one in the user state directory. The original is never changed.
- **`--palette NAME`** takes any name from `vqs theme presets` (default `executive-blue`); `--mode light|dark` (default light). Three palettes have no light version, and VQS says so when it falls back.
- **`--brand`** takes 1-3 `#RRGGBB` colours. The first leads the charts, table headers and accents. A colour stays exact unless it would be hard to see on the background; then it is made darker or lighter and the change is printed.
- **`--style`** takes the report whose look to copy, or a file that `vqs learn REPORT --out house-style.json` wrote (review it, commit it, reuse it). VQS takes the colours by role, the chart colours and the theme's fonts; light or dark follows from the report. Sizes, borders, corners and layout are not copied. Text that would be hard to read is adjusted and printed. A report without a style of its own is refused.
- **`vqs fleet FOLDER`** takes the same options, writes one checked copy per report and prints only the reports a person has to look at; `fleet.json` has all of them. Exit `0` all done, `1` some need a look, `2` nothing could be restyled.
- **`--gallery`** writes one HTML file and nothing else. It is a layout sketch with placeholder shapes, not a Power BI render. `--page NAME` picks the page.
- **Status colours:** a KPI value that stands out in red, amber or green keeps that hue. If most KPI values share the colour, it counts as the old styling and is replaced.
- **Target lines and subtitles:** a red, amber or green reference line keeps its hue; grey text-box text that is weaker than the page's titles stays muted.
- **Colour scales (maps, charts coloured by value):** if the page says "darker" or "lighter", the scale keeps its direction so the text stays true. Any other scale that ends up reversed is printed as `CHECK in Desktop`.
- **Conditional formatting:** rules are kept. Text colours in a rule keep their hue but are made lighter or darker when they would be hard to read, and each change is printed. Cell colours in a rule are treated the same way. If one rule colours the cell and another its text, VQS prints `CHECK in Desktop` instead of guessing.
- **The report's own theme:** its sizes, fonts and switches are kept; only colours change. White and grey theme colours stay white and grey areas. A scale from one colour to another (red to blue) and a red, amber or green set for a named measure keep their colours.
- **Readable text:** VQS works out what is behind each text (banner, shape, panel, row) and adjusts text that became harder to read. The output counts these as `Kept readable or meaningful`. Labels of columns and bars can sit inside the bar, so VQS does not judge them. Colours that a measure returns cannot be adapted; when light becomes dark or the reverse, those visuals are printed as `CHECK in Desktop`.
- **Left unchanged:** colours VQS cannot classify safely. The output counts them per page.
- **Exit codes:** `0` no new Microsoft validation errors or warnings; `1` new ones in the copy; `2` refused, the validator could not run (the copy is not validated) or a failed integrity check. Up to v0.9.1, `1` and `2` were swapped for new errors and a missing validator.

`vqs theme` ([engine reference](THEME_ENGINE.md)) exposes the same engine step by step. Neither command shows how a page renders: open the copy in Power BI Desktop.

<a id="see-the-pages"></a>
## See the pages (`vqs look`, `vqs reader`)

```bash
vqs look "copy/Sales.pbip" --baseline "Sales.pbip"   # changed pages, before and after, plus look.html
vqs look "Sales.pbip" --page "Overview"              # one page of one report
```

Needs Windows, Power BI Desktop with the Bridge, and Microsoft's `powerbi-desktop` command. VQS opens temporary
copies, waits until a page stops changing, crops the picture to the page, closes only the windows it opened and
deletes the copies. About 12 seconds per picture. A restyled copy has no data of its own, so it borrows the
original's when the model is identical; without any loaded data the command is `blocked` instead of showing blank
pages. **The pictures show your report's data:** they stay in a local folder until you share them. Hidden pages
are not rendered. VQS does not judge the pictures.

**Reader test (optional).** With `--baseline`, `vqs look` also writes `reader-before.txt` and `reader-after.txt`:
the same questions about both versions, made from the report's own visuals ("In "Regional sales", which category
has the longest bar?"). Give each to three fresh small models that see nothing else, save the replies as
`answers-before-1.json`, `answers-after-1.json` and so on in the same folder, then run `vqs reader FOLDER`. The
data is the same, so a changed answer means the page now tells people something else. Exit `0` same answers, `1`
changed, `2` missing or split answers. VQS never calls a model itself; sending the pictures to one is your decision.

## X-Ray (read-only whole-report map)

```console
vqs xray REPORT
vqs xray REPORT --baseline BASELINE_REPORT
vqs xray REPORT --format json
vqs xray REPORT --brief                      # short overview for agents and large reports
vqs xray REPORT --brief --pages Sales,Costs  # visuals and findings of these pages (folder-name prefixes)
```

`--brief` lists every visual with its current formatting. Above 15 pages it prints one line per page instead,
so the answer stays short; name pages with `--pages` for their details.

Read-only static PBIR/TMDL diagnostic map across all pages: page margins, fractional positions, overlaps, cross-page style/gridline drift, semantic color conflicts and multi-color bar observations, `fitToContent` table width observations, spacing findings, and model-aware `--baseline` recapture recommendations. It also flags a single
KPI card filled differently from its row (advisory when the same card is
highlighted on several pages), explicit non-zero value-axis starts on bar and
column charts, and bars that share colours without a legend.

The JSON `findings` list gives each issue a stable `id`, a `severity`
(`review` or `advisory`) and, only where the right value is certain, an exact
`fix`: JSON-pointer `replace` operations (`file`, `pointer`, `from`, `to`) for
your own working copy. `vqs xray` never applies them; `vqs set --apply` does,
on the copy you name. Apply, rerun `vqs xray`, then `vqs gate` against the original. Fails closed (`blocked`, exit `2`) on malformed positions, unreadable baselines, or broken local model links. Static checks never certify rendered visuals or live DAX data.


## Formatting edits on a working copy (`vqs set`)

```console
vqs xray REPORT --brief                       # every visual + current formatting + findings (AUTO = fixable)
vqs set REPORT --apply all --dry-run          # the exact edits VQS would make
vqs set REPORT --apply all --pages 01,02      # only these page-name prefixes; an unknown one is refused
vqs set REPORT "p1_kpi1 labels.labelPrecision=1" "p3_kpi1 border.radius=8"
vqs set REPORT --undo DIR                     # restore what one earlier run changed
vqs agents-md FOLDER                          # teach agents: AGENTS.md plus a skill in .claude/skills and .agents/skills
```

`vqs set` edits the report you name **in place**: use it on a working copy,
never on an original. Property names and value encodings come from Microsoft's
`powerbi-report-author` catalog; a wrong name lists the valid ones. Auto-fixes
copy the cross-page majority for border radius, container padding, gridline
style and KPI label weight, plus the exact `fix` operations of xray findings
(`fractional_position`, `table_fit_to_content`, `kpi_fill_outlier` and advisory findings only when named: they move visuals or are design judgements; the brief marks them OPTIONAL). Every run is
all-or-nothing and prints its proof: old -> new per edit (more than 40 edits are grouped with a count), the changed files,
that every other report/model file is byte-identical, xray review findings
before -> after, Microsoft validation and an undo command (exit `0` valid,
`1` new validation problems or unexpected changes, `2` refused or not validated). If Microsoft's validator
gives no answer before the edit, nothing is written; `--no-validate` edits without that check. Validator messages that the
report already had are counted separately and do not fail the edit.
Display-unit differences between KPI cards are advisory, and unit/precision
peers are compared only between measures of the same kind (count, percent,
currency), because units follow each value's magnitude.

## Design

```console
vqs design REPORT
vqs design REPORT --out NEW_PRIVATE_DIR
vqs design REPORT --out NEW_PRIVATE_DIR --propose
vqs design REPORT --out NEW_PRIVATE_DIR --desktop
vqs design REPORT --out NEW_PRIVATE_DIR --bundle EXISTING_BUNDLE --regions EXISTING_REGIONS
vqs design REPORT --out NEW_PRIVATE_DIR --intent SOURCE_BOUND_INTENT_JSON
```

Without `--out`, results go to a new `design-*` folder in the user state
directory (see `vqs fix` below), never into the report's checkout.
The command and corresponding MCP `vqs_design` tool
combine source story and quality diagnosis, supported candidate-only
geometry and explicit native padding repairs, and a bounded compact result.
The full audit is stored once with an explicit reference from the plan.
The result's `verdict` refers only to the requested source operation;
`coverage.acceptance` remains `not_established`. Exit 0 means the source
operation completed (including a genuine layout no-op); exit 2 is a
blocked operation. Outstanding quality or story issues remain visible.
Live capture is opt-in with `--desktop`; no independent review, publication or adoption is implied.
Existing bundle/region inputs are optional, strictly source-bound
historical diagnostics, never current candidate-render proof. Full
owner choices and repair evidence remain in local details.
Table-capacity findings remain advisory; native results are review guidance, not report acceptance.

## Simplified fixing (supported scope)

For a standalone .pbip file, one unambiguous report root, or a `*.Report`
folder, the new `vqs fix` command resolves the local model where possible,
runs the **existing** coordinator in static repair mode, and returns a compact
result while keeping sealed stage evidence on disk. It never overwrites the original:

```console
vqs doctor
vqs fix "C:/Reports/Sales.pbip"
vqs fix "C:/Reports/Sales.pbip" --format text
vqs fix "C:/Reports/Sales.pbip" --run-root "C:/private/vqs-runs"
vqs fix "C:/Reports/Sales.pbip" --report-out "C:/private/full-result.json"
```

By default, `vqs fix` writes private evidence under
`%LOCALAPPDATA%/VQS/runs` on Windows, or
`${XDG_STATE_HOME:-~/.local/state}/vqs/runs` on Unix.
An explicit `--run-root` overrides this. Run directories are never
automatically published or promoted. `vqs triage` and a `vqs design` without
`--out` use the same private location.

`--format text` is for people: each edit (page / visual: property from -> to),
owner questions with their options and the exact `vqs decisions template`
command, checks VQS could not complete (with the sealed reason), how many
whole-report `vqs xray` findings are still on the fixed copy, the fixed copy's
folder, and the owner-only `vqs promote` command with its `--run-root`. Local
paths appear only in this text; the default JSON summary (and MCP `vqs_run`)
stays path-free and adds `consistency` (`subject`, `status`, `review`,
`advisory`) for the same whole-report count. A run verdict of pass covers VQS
review checks only, not every `vqs xray` finding.

Use `vqs run ... --summary` for a compact output with explicit workflow
flags. `vqs run` without `--summary` preserves the expert JSON contract.
Exit codes remain `0` pass, `1` fail and `2` blocked. A no-safe-candidate
decision is correctly blocked, **not** proof of automatic repair success.

The path-free `vqs.run-summary/2` view verifies the private run receipt before
showing observed changes or owner questions. Its 6,000-byte UTF-8 budget
preserves complete questions. Genuine VQS typography cohorts, cross-page
visual identifiers and move option IDs remain readable; path-like private
values and Unicode controls still fail closed. `compact_overflow` and
`private_details_required` return the verified `result_ref` plus exact counts
and digests, with exit `2`. A `preflight_blocked` reason means the supplied
config/source was refused before creating a run; `receipt_missing` means an
expected stored result reference is absent. Neither invents a `result_ref`.
`status: verified` means the **receipt** was verified, not that the report
passed quality or was approved. Use `vqs decisions template` with the original
run root and `run_id` to retrieve choices privately. Use
`--report-out <file>` to save the complete private envelope for local auditing.
[Receipt contract](RFC_149_RUN_RESULTS.md)

**Private result export:** `--report-out` captures preflight
refusals as well as completed runs. Choose a new file in an existing private
directory, outside report/model and candidate trees and sealed runs. Late
export failure returns exit 2 with the actual run's receipt still available.
The legacy `fix`/owner-decision behavior is unchanged.


The clean wheel embeds the previously approved, SHA-attested Microsoft authoring
skill. `vqs doctor` checks that skill and the pinned CLI together before an
expensive repair attempt; it does not install external tools or weaken validation.
Missing/nonmatching prerequisites must be corrected rather than silently bypassed.

For recent MCP clients, `vqs_run` supplies a compact typed tool response, and
`vqs_theme` supports presets, inspect, preview, apply to an explicit separate
candidate, and audit. The original `2024-11-05` handshake and full JSON tool
response remain supported for existing consumers.

## Answering owner decisions (`--decisions`)

*Step-by-step guide with real output, answers schema and troubleshooting:
[OWNER_DECISIONS_AND_PR_GATE.md](OWNER_DECISIONS_AND_PR_GATE.md).*

When a fix is blocked because the right answer is a design choice (which
font size a cohort should use, which of two overlapping visuals moves, or
whether a repeated breakdown is intentional), VQS never guesses. Every such
finding comes back as an **answerable question** with a stable
`decision_id` and concrete options:

* `size:<literal>` / `move:<visual>:<axis>:<value>`: pre-compiled,
  precondition-checked edits applied **only to the disposable candidate**;
* `accept`: keep the current design as intentional. This is a recorded
  owner waiver, **never** a pass.

```console
vqs fix "C:/Reports/Sales.pbip" --run-id sales-1          # blocked: N questions
vqs decisions template --run-id sales-1 --out answers.json
# owner fills "owner" and one "option" per question (empty rows are skipped)
vqs fix "C:/Reports/Sales.pbip" --run-id sales-2 --decisions answers.json
```

`answers.json` (`vqs.decision-answers/1`) pins the reviewed
`source_sha256`. A changed report, an unknown decision or option, or two
options writing different values to the same property **block** before
anything is applied. Applied options run through the normal repair, exact-diff
verification and remeasure. When every remaining failing check is fully
waived, the outcome is `accepted_with_waivers`; `quality_after` still reports
the literal rule result. Missing evidence (`blocked`/`unsupported` coverage,
oracle or model findings) can never be waived. MCP clients pass the same
document as `vqs_run` `decisions=`; agents must show the options to the owner
rather than choose them.

Answers authorize a disposable candidate and scoped waivers only. They are
not G2/G4 review, G6 promotion or release approval, and nothing promotes the
original.

<a id="live-answer-regression-v02-candidate"></a>

## Live answer regression (blocked in v0.3.0)

`vqs run --live-answers` currently records the answer baseline as **blocked**
without opening the modeling connection. Existing answer artifacts do not
independently bind the queried model and Desktop PID to the reviewed source;
equal rows or a reachable server are insufficient. Legacy baselines are not
reused. [Issue #131](https://github.com/analienx/visual-quality-system/issues/131)
tracks the reviewed evidence contract needed to restore this capability.

Candidate reload and recapture also require Desktop readiness and permission;
recapture uses the PID from the latest successful candidate reload. A blocked
reload prevents recapture and live answer regression.

## Rendered before/after review (`vqs compare-renders`)

Compares source-bound page captures at pixel level and reports whether changed
pixels fall inside visual rectangles whose PBIR changed. The per-page findings
are observations to review; they do not by themselves establish whether a
repair introduced a regression.

```console
vqs capture "base/Sales.pbip"      base-renders  --live-data
vqs capture "cand/Sales.pbip"      cand-renders  --live-data
vqs compare-renders base-renders cand-renders \
  --baseline-report base/Sales.pbip --candidate-report cand/Sales.pbip
```

**Current status: the overall result is always `blocked` (exit 2).** The
existing capture readiness probe counts rows in one table; equal row counts do
not prove equal answers, filters, roles or interaction states. A stronger data
evidence interface needs independent review before a data-bound pass or fail
can be emitted. [Interface request #131](https://github.com/analienx/visual-quality-system/issues/131)
tracks that work. Per page the result carries the changed-pixel count and fraction,
the changed bounding box, the visuals the candidate edited, the rectangles the
difference was attributed to, and an `unexplained_box` for pixels outside the
edited rectangles. Page `pass` and `fail` refer only to this pixel-location
test; neither overrides the overall blocked result.

**It blocks rather than guesses.** A comparison is refused when either capture
declares `data_population: unproven` (a cache-less report renders `(Blank)`
everywhere and still captures, so comparing two blank pages proves nothing),
when readiness probe results differ or one capture was not populated, when a
capture is bound to a different source revision, when a captured PNG no longer
matches its manifest hash, when either capture omits or adds report pages, when
the source page canvases or capture scale differ, or when a canvas cannot be
measured. Mixed-size pages are measured independently against their source
dimensions. Matching
readiness hashes are not proof that the captures saw the same data.

`--margin N` dilates each edited visual's rectangle by N canvas pixels before
attribution. It is a **declared tolerance, not a measurement**, so it defaults
to `0` and the value used is recorded in the result. Raise it only with real
render evidence that Desktop draws a border or shadow outside a visual's
declared rectangle.

The result is not design approval or independent G2/G4 review or owner G6.

## Human-readable run evidence (`vqs evidence-report`)

Render a private coordinator run's sealed stage ledger as plain text:

```console
vqs evidence-report --run-root ./private-vqs-runs --run-id sales-1
vqs evidence-report --run-root ./private-vqs-runs --run-id sales-1 --out ../private-evidence.txt
```

The command verifies the run seal, stage artifact and current report/model
source identity before reporting recorded stages and owner questions. Missing,
tampered, malformed or stale evidence blocks; facts-only runs are not supported.
If before/after findings cannot be compared completely, the report says
`unknown`. Candidate contents and native rendered states are not revalidated.
The optional output must be new, outside the sealed run and original or
candidate project directories, and cannot follow links. It can contain private paths, questions and report details; keep it
private. A successful command exit `0` means a report was produced, **not**
that the report's quality passed or the owner approved promotion. Exit `2`
means the evidence or output was blocked. A hash seal detects inconsistency;
it is not a signature, independent G2/G4 review or owner G6 acceptance. The
separately returned workflow envelope is not bound by the stage-ledger seal.

## Pull-request gate (`vqs gate`)

`vqs gate` reviews a head and a baseline revision with the same static engine
and fails **only on findings the change introduces**. Comparison uses
finding *subjects* (check + page/visual/cohort/pair), so pre-existing issues
never block unrelated pull requests. `review`-severity `vqs xray`
findings are gated too: a change that adds a cross-page inconsistency (for
example one KPI card with different label precision) fails, and a cross-page
drift that spreads to another page or gains a value counts as new.
Advisory findings never gate. Each new item carries the `decision_id` that a
head-bound `accept` answer must name to excuse it deliberately.

```console
vqs gate head/Sales.pbip --baseline base/Sales.pbip --sarif vqs.sarif --github
vqs gate copy/Sales.pbip --baseline Sales.pbip --style-only  # styling work: data must be unchanged
vqs gate Sales.pbip --emit-baseline vqs-baseline.json      # store a baseline
vqs gate Sales.pbip --baseline vqs-baseline.json --decisions answers.json
```

**Meaning checks.** Against a baseline *report* the gate also asks whether the change made the report say
something else. These fail like any new finding and can be excused with the same `accept` answer:

- a red, amber or green KPI value, target line or conditional colour that is gone or changed sides (red to green);
- a conditional text colour that is below 3:1 on the table's own row colour;
- a colour scale that was reversed while the page still says "darker" or "lighter" (English only);
- text that had at least 3:1 contrast with its background and has clearly less now;
- a scale from one colour to another (red to blue) that lost its colours, or a scale whose two ends look the same now;
- a white or grey area that turned into a strong colour.

Two reports that name the same online model can be compared; `model` in the result then says that the model was not
checked. If the online models differ or cannot be read, the gate blocks.

Changed fields, filters, sorting, interactions, units and decimals, visuals or model files are listed under
`meaning.notes`, because they are often the purpose of the change. For work that should only change styling,
`--style-only` fails on them too, except units and decimals. `--style REPORT_OR_FILE` also fails on colours
outside a house style (with a baseline, only new ones); shades of a house colour and red, amber and green pass. Colours from the report's theme are resolved, but colours that a measure returns are not compared;
bookmarks are not compared. A stored JSON baseline cannot be checked for meaning, and the result says so.

Exit codes: `0` nothing new, `1` new findings, `2` blocked (unreadable head or
baseline). Capturing a baseline is its own operation, so
`--emit-baseline` *without* `--baseline` exits `0` once the file is written
and reports `baseline_written`; it does not report every existing finding as
new. `--sarif` writes SARIF 2.1.0 with `baselineState` new/unchanged in the format
GitHub code scanning accepts; `--github` prints `::error` annotations. Writing
the file is not publishing it: to get code-scanning results, your workflow must
upload it itself (`github/codeql-action/upload-sarif`, which needs
`security-events: write`). The copyable
[`examples/ci/powerbi-quality.yml`](../examples/ci/powerbi-quality.yml)
deliberately does **not**, so it ships with a read-only token and surfaces
findings as annotations only; its comments say what to add. A **blocked**
gate still writes both, as a single `vqs.gate.blocked` error naming the
reason, so an unprovable revision is annotated rather than silent. `accept`
answers bound to the head revision excuse only their own subjects. Answers
bound to the reviewed base revision (the usual flow: answer on the original,
gate the candidate) excuse only subjects the base already had, never a new
one; a stored JSON baseline accepts no base-bound answers. Anything else is
counted in `unmatched_waivers`.

### Copyable GitHub Actions workflow

Copy [the consumer workflow](../examples/ci/powerbi-quality.yml) to
`.github/workflows/powerbi-quality.yml` in the report repository. Set
`VQS_REVISION` to a **reviewed full 40-character commit** that includes
`vqs gate`, and set `HEAD_REPORT` and `BASE_REPORT` to the report's paths
relative to each checkout. For a rename, use the appropriate different paths.
The workflow checks out the exact head and base SHAs from the pull-request
event, pins its actions, Python and build tools, and installs that VQS source
revision directly from GitHub. It requires Git and access to the VQS source.
The runner image and package index remain external inputs; a locked mirror or
verified release wheel is needed if your environment requires stronger supply
chain reproducibility.

The gate and composite GitHub Action ship in v0.3.0 and continue in v0.10.0. VQS is not currently published
as a PyPI distribution. Select and review the source commit yourself, or use a
[published release artifact](https://github.com/analienx/visual-quality-system/releases/tag/v0.10.0)
after verifying its [SHA-256 digest](https://github.com/analienx/visual-quality-system/releases/download/v0.10.0/SHA256SUMS)
and supported capabilities.

The job deliberately uses `pull_request`, read-only repository permissions,
no secrets or automatic SARIF upload, and a 20-minute job timeout. It writes
SARIF to the runner's temporary directory and emits GitHub annotations;
`--sarif-root` is the head checkout, so both name repository-relative paths
that GitHub can place on the pull request's changed files (a path under the
runner's `head/` directory exists in no repository). Retain or upload the
SARIF only after reviewing your repository's permissions and data policy. CI sends
the report source to the runner and may expose names and findings in logs and
annotations, so use it only where that processing is authorized. Forked PRs
have restricted tokens and must not be given privileged secrets to make this
example work.

The gate exits `0` when it finds no new static subjects, `1` for new findings,
and `2` when it cannot compare. A missing report, a newly added report without
a baseline, or an incorrect rename path must be handled explicitly; do not
turn exit `2` into a pass. If you choose a stored baseline instead, review its
origin and the different waiver semantics described above.

The gate is static source evidence; a green gate is not native Desktop, G2/G4
or G6 acceptance.

## Agent-first automatic candidate fixing

If an AI agent owns the task, use the **existing coordinator** rather than
stringing low-level commands together yourself. Run `mode=repair` (not
`review`), and let the agent inspect, synthesize an allowlisted plan, apply
the changes **only to a disposable candidate**, verify the exact diff and
remeasure. If no safe plan exists, the workflow returns `blocked` or
`no_safe_fix` instead of guessing.

```console
vqs run "path/to/Example.Report" --mode repair --scope static --run-root "./private-vqs-runs" --run-id "autofix-001"
```

The mode is also exposed via MCP `vqs_run` with `mode="repair"`.
`scope=static` verifies source conditions only. Real desktop and DAX
regression need an authorized Windows host and explicit runtime scope;
the coordinator never auto-promotes the original. A repair/verify stage may
pass while the **overall report remains blocked** by a different defect.
See the [single-prompt AI quickstart](AI_AGENT_QUICKSTART.md) and
[auto-fix component architecture](AGENT_AUTOFIX_ARCHITECTURE.md).

## vqs status

Read-only delivery-ledger snapshot; never modifies the ledger.

```console
vqs status
vqs status --format json --ledger roadmap/work_packages.json
```

## vqs inventory

Read a PBIR enhanced-format `*.Report` folder: pages, visuals, field
bindings, source hash. Read-only; not design approval.

```console
vqs inventory path/to/Example.Report
```

## vqs theme — adaptive Light/Dark theme engine

Candidate-only re-theming by semantic role (issue #80). See
[theme engine](THEME_ENGINE.md) and [theme audit](THEME_AUDIT.md).

```console
vqs theme inspect REPORT --out theme-inventory.json
vqs theme preview REPORT --mode dark [--palette executive.json] --out plan.json
vqs theme apply REPORT --mode dark [--palette executive.json] --candidate-root ./candidates/dark
vqs theme audit ./candidates/dark --out theme-audit.json
```

## vqs premium — source-bound design preflight

For actual PBIR/PBIP reports, identify **measurable** page-design opportunities without redesigning data or querying a model. Generate a template with empty audience/question/focal fields; edit that JSON to state the owner's intent and budgets. It is tied to the exact current report source hash, so changing the report invalidates the template until re-reviewed. Results identify real page/visual IDs and rank up to three actions; `status=advisory` is **not** G2 visual acceptance.

```console
vqs premium path/to/Example.pbip --init-contract intent.json
# Edit intent.json to declare the audience, decision, focal visual and optional density budget.
vqs premium path/to/Example.pbip --contract intent.json --out premium.md
vqs premium path/to/Example.pbip --format json
```

Rules: peer-card gutter consistency, explicitly declared peer chart-title size, owner-specified content-area budget and focal prominence. Exceptions must be declared by exact rule and page. Inherited values, actual pixels, semantics and visual beauty remain unverified until native render/independent review. Output/intent files must be new (no silent overwrites). Read [premium usage and acceptance boundaries](PREMIUM_POWERBI.md).

When `--contract` is supplied, the file must contain a valid source-bound JSON
object. A JSON `null`, scalar, list, malformed or stale contract blocks with
exit `2`; omitting the option uses the unspecified-intent template instead.

## vqs measure

Emit check-ready facts for a PBIR `*.Report` folder: text contrast,
format-declaration cohorts, a per-page insight inventory (which visual
delivers which measures/dimensions), duplicate-insight grain readings,
and decomposition-tree/map best-practice bindings, cross-page
duplication grain, layout geometry, and page bounds — plus metric units
and model bindings when `--model` points at a `*.SemanticModel`
definition folder. Read-only; anything the sources cannot prove is
omitted (per-page palette assignments stay absent until explicit
per-visual series colors are measured). Feed the output to `vqs check`.

```console
vqs measure path/to/Example.Report
vqs measure path/to/Example.Report --model path/to/Example.SemanticModel/definition --out facts.json
```

## vqs cycles

Static acyclicity gate for a `*.SemanticModel` definition folder:
builds the DAX measure/column reference graph and the M
query/`let`-binding graphs, and reports cycles. Exit 0 when acyclic,
1 when a cycle is found, 2 when the folder is unreadable. Pure static
analysis; the live-engine confirmation stays a Modeling MCP step.

```console
vqs cycles path/to/Example.SemanticModel/definition
```

## vqs capture

Capture every report page through the Desktop Bridge and write
`capture-manifest.json` (source hash, page images, file hashes) for
`vqs request-review`. Selects the Desktop instance by exact PID +
report path; a wrong report, several instances without `--pid`, or an
unreported save state block with the reason. A reported unsaved flag
blocks user-owned instances absolutely; a run-owned disposable
candidate (opened by the run itself with a fresh PID, exact path,
sealed source, and run lease) records the flag instead of treating it
as proof of user edits. Needs Windows, Desktop, and
the report open — otherwise use `vqs doctor` to see what is missing.
Viewport-less captures (the actual Bridge 1.0.0 contract) bind render
identity for whole-page review with geometry calibration honestly
blocked — no pixel-to-PBIR coordinate transform is claimed.

With live data enabled, capture requires a valid positive modeling readiness
probe both before and after screenshots. Missing, malformed, empty or drifting
probe data blocks the capture rather than coercing it into `populated: true`.
The current native probe counts rows in one named table; it does not prove that
every visual is populated. Matching counts and hashes do not prove the same
values, model, answers or filters across different report versions.
Capture readiness also requires a nonblank echoed model identity and the exact
run-start report source digest, with roles, filters and period matching the
requested probe scope. Malformed or missing context blocks before screenshots;
invalid final context blocks the manifest. An echoed identity is not independent
process/model attestation or proof that two captures used equal data (#131).

Historical readiness receipts require separate review under the data-evidence
contract; this producer hardening does not retroactively validate them.
Evidence readers reject explicitly present zero, negative or malformed counts.
Older receipts that omit counts retain their previous compatibility behavior;
that omission is not proof of populated report-wide data or data parity.

```console
vqs capture path/to/Example.Report path/to/renders
vqs capture path/to/Example.Report path/to/renders --pid 1234 --scale 2
```

## vqs bundle

Portable review evidence for cross-machine or cross-agent handoff: `pack`
assembles renders + manifest + inventory + header after re-validating the
evidence; `verify` re-hashes everything and rejects tampered, incomplete,
or stale bundles (`--report` also binds to a live report folder);
`unpack` copies and verifies. Bundles may contain business-data pixels:
keep them private, never commit them.

```console
vqs bundle pack path/to/Example.Report path/to/renders path/to/bundle --fixer-id agent-a
vqs bundle verify path/to/bundle --report path/to/Example.Report
vqs bundle unpack path/to/bundle path/to/copy
```

## vqs doctor

Report which external Power BI tools are present (Microsoft-guided
report author executable, Desktop Bridge, Modeling MCP, running
Desktop) plus install identity (package version, import root,
engine/tool schemas, git SHA when discoverable). Read-only and
informational: it installs and modifies nothing — a stale editable
install is reported obvious, never auto-repaired — and always
exits 0. VQS has no ADOMD dependency.

```console
vqs doctor
```

## vqs request-review

Build a review template from a report plus a renders directory.
`capture-manifest.json` must carry three keys: `source_sha256` equal to
the report digest (stale sources block), `page_images` mapping every
PBIR page id to a unique PNG filename, and `files` mapping every PNG
to its sha256 (unbound renders block). PNGs must be at least 450px on
each side.

```console
vqs request-review path/to/Example.Report path/to/renders --fixer-id agent-a
```

Minimal `capture-manifest.json`:

```json
{
  "source_sha256": "<digest from vqs inventory>",
  "page_images": {"p1": "p1.png"},
  "files": {"p1.png": "<sha256 of p1.png>"}
}
```

## vqs check

Run a measured-facts JSON document to a sealed verdict under
`.vqs-runs/<run-id>/` (gitignored): `manifest.json` carries the terminal
status plus a `verdict_sha256` digest, with `event_count` matching the
event log. Facts sections: `rules` (the thirteen design rules),
`oracles` (question answerability, scope matching), `documents` (DOCX
well-formedness — structure only, never pagination), `models` (TMDL
inventory, binding resolution, optional freshness and RLS role).
Unknowns block; malformed entries block; duplicate `--run-id` is refused.

```console
vqs check facts.json
vqs check facts.json --run-root .vqs-runs --run-id check-01
```

Minimal passing `facts.json`:

```json
{
  "rules": {
    "typography.text_contrast": {"foreground": "#000000", "background": "#ffffff"}
  },
  "oracles": [{"oracle_scope": "a", "run_scope": "a"}]
}
```

## vqs validate-plan

Validate a repair plan *before* any execution. Any allowlist issue fails:
unknown or shell operations, unapproved model/DAX/RLS touches, writes
outside the disposable candidate root or to the original, dropped visual
ids, missing rollback.

```console
vqs validate-plan plan.json --original /orig/report --candidate-root /cand
vqs validate-plan plan.json --original /orig/report --candidate-root /cand --approve-change CHG-7
```

## vqs adjudicate-bundle

Adjudicate a review bundle on static checks only: reviewer separation,
image-capability presence, full-canvas calibration, per-page source
binding (stale images fail), observation completeness. Pixel judgment
itself needs a capable image reviewer plus real renders.
`--transport-bundle` (verified first) or `--report` (live inventory)
binds whole-source coverage; without either, coverage is unbound
and blocked. Static adjudication never passes: the ceiling is
`static_conformance: pass` with verdict `blocked` and rule
`image_review_required`.

```console
vqs adjudicate-bundle bundle.json --report path/to/Example.Report
vqs adjudicate-bundle bundle.json --transport-bundle path/to/bundle --report path/to/Example.Report --run-id review-01
```

## vqs inspect

Measure check-ready facts for a report into an envelope (read-only);
same engine as the `vqs_inspect` tool. Blocking coverage gaps
(unreadable sources) block instead of guessing.

```console
vqs inspect path/to/Example.Report --model path/to/Example.SemanticModel/definition --out inspect.json
```

## vqs repair

Validate a repair plan, materialize a disposable candidate, apply
typed visual edits only (the executor cannot touch model bytes),
and validate the candidate. Model/DAX/RLS targets fail closed
without an owner approval id. `--authoring-backend` selects the
validation route: `auto` (default) probes the Microsoft-guided
`powerbi-report-author` executable (documented distribution channel
`@microsoft/powerbi-report-authoring-cli`) and records any fallback,
`microsoft`
never falls back silently, `direct` is the explicit typed-writer
fallback. Microsoft rejection fails; warnings block unless
`--authoring-allow-warnings` is given; missing, timed-out, or
errored validation blocks. The run seals `authoring.json` and
carries a top-level `authoring` block.

```console
vqs repair plan.json --original path/to/Example.Report --candidate-root path/to/candidate.Report --run-root runs --run-id repair-1
vqs repair plan.json --original path/to/Example.Report --candidate-root path/to/candidate.Report --run-root runs --run-id repair-2 --authoring-backend direct
```
# Style policy opt-ins

`vqs.json` keeps existing `design_profile` keys opaque, but validates the
optional `design_profile.policies` namespace. Both current preferences are
disabled by default and must be enabled independently:

```json
{
  "schema_version": "vqs.config/1",
  "design_profile": {
    "policies": {
      "peer_typography_consistency": true,
      "kpi_row_height_15_percent": true
    }
  }
}
```

Unknown policy names, non-object `policies`, and non-boolean values block the
run. The effective policy and its digest are sealed with review evidence; a
legacy review without that identity must be re-run before proposal generation.
