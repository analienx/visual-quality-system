# VQS command reference

Install with `pip install visual-quality-system`, or the [v0.15.0 release wheel](https://github.com/analienx/visual-quality-system/releases/tag/v0.15.0) with `pip install <wheel-file>` (use `pip install -e .` only for development). `vqs --version` prints the version; `python -m vqs` works too.

| Command | What it does | Changes files |
|---|---|---|
| [`restyle`](#restyle-a-report) | Themed, checked copy of a report | writes a copy |
| [`fleet`](#restyle-a-report), [`learn`](#restyle-a-report) | The same for a folder; save a report's look as a style | writes copies |
| [`check`](#check-what-readers-may-misunderstand-vqs-check) | What may readers misunderstand? | no |
| [`gate`](#pull-request-gate-vqs-gate) | Did a change make the report worse? | no |
| [`look`, `reader`](#see-the-pages) | Pictures before and after (Windows) | no |
| [`xray`](#x-ray-read-only-whole-report-map) | Overview and differences between pages | no |
| [`set`](#formatting-edits-on-a-working-copy-vqs-set) | Exact formatting edits, with undo | edits the report you name |
| [`theme`](#vqs-theme) | Palettes step by step: inspect, preview, apply, audit | writes a copy |
| `agents-md`, `mcp` | [Connect an AI agent](AI_AGENT_QUICKSTART.md) | writes the agent files |
| [`doctor`](#vqs-doctor) | Which outside tools are installed | no |

Exit codes: `0` fine, `1` needs attention, `2` could not be done or checked. `2` is never a pass. No command approves a report.
The [user guide](USER_GUIDE.md) shows how the commands work together. All commands except `set` and `theme` also take an ordinary `.pbix`, and all of those except `look` take a template (`.pbit`).

<a id="restyle-a-report"></a>
## Restyle a report (`vqs restyle`)

```bash
vqs restyle "Sales.pbip" --gallery                          # HTML page: your layout sketched in every palette
vqs restyle "Sales.pbip" --palette petrol-gold --mode dark  # themed copy; the original is never changed
vqs restyle "Sales.pbip" --brand "#0B5FFF,#FF7A00"          # the same, from 1-3 of your brand colours
vqs restyle "Sales.pbip" --style "Best.pbip"                # make it look like another report
vqs fleet "C:/Reports" --style "Best.pbip"                  # the same for every report in a folder
```

- **From a `.pbix`:** a new `.pbix` named `NAME light.pbix` or `NAME dark.pbix` in `--out DIR`, or exactly `--out NEW.pbix`; an existing file is never overwritten. A `.pbit` gives a new `.pbit`. Only the report inside is replaced. The data model is copied byte for byte and never opened, so VQS sees that a model changed, not how. Power BI's signature over its settings (`SecurityBindings`) belongs to one file and is left out; Power BI writes a new one when you save.
- **What it writes for a project:** a new folder with the themed report, its model and `.pbip`. `--out DIR` chooses the folder; the default is a new one in the user state directory. The original is never changed.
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
- **Readable text:** VQS works out what is behind each text (banner, shape, panel, row) and adjusts text that became harder to read. The output counts these as `Kept readable or meaningful`. Labels of columns and bars can sit inside the bar, so VQS does not judge them. VQS never changes formulas. Measures that return colours, or draw pictures (SVG, HTML) in fixed colours, are named with the pages that use them: as `CHECK in Desktop` when light becomes dark or the reverse, otherwise as a note.
- **Left unchanged:** colours VQS cannot classify safely. The output counts them per page.
- **Exit codes:** `0` no new Microsoft validation errors or warnings; `1` new ones in the copy; `2` refused, the validator could not run (the copy is not validated) or a failed integrity check. Up to v0.9.1, `1` and `2` were swapped for new errors and a missing validator.

`vqs theme` ([engine reference](THEME_ENGINE.md)) exposes the same engine step by step. Neither command shows how a page renders: open the copy in Power BI Desktop.

## Check what readers may misunderstand (`vqs check`)

```bash
vqs check "Sales.pbix"
vqs check "Sales.pbix" --format json
vqs check "Sales.pbix" --ask            # a question for any AI, with a sheet of what each page shows and hides
vqs check "Sales.pbip" --about "Net sales" --about "Margin %"   # where these numbers come from
```

Read-only. Prints the five worst kinds of findings with places and the fix, and names the rest. JSON has all.

| Finding | When it is reported |
|---|---|
| A chart repeats the same number in every row or bar | None of its numbers depends on the field that splits it: no relationship in use carries a filter from that field's table to their data, and no formula reads the table. Charts, maps, tables and matrices. Needs a project (`.pbip`) or a template (`.pbit`). Says nothing about add-on visuals, models with calculation groups, or a chart in which another number does change |
| Readers see only part of the data and are not told | A page or the whole report is filtered, the filter is hidden from readers (or set in a slicer nobody can see), and no text on the page mentions its value. Switches (true, false, small numbers, "not blank") and settings that leave no data out, such as a target, are ignored |
| A visual adds up IDs, years or codes | The field's name says so and it is summed |
| A title promises something the chart does not show | The title says "by X", the report has a field X, and nothing like it is in the chart. English titles only |
| Bars do not start at zero | The axis start is fixed above zero |
| Only the first or last few are shown and nothing says so | A Top N filter, without "top", "largest" or the number in the title or on the page |
| An axis is logarithmic and nothing says so | The value axis has the setting, and no text mentions it |
| Months or weekdays are not in calendar order | A text column such as "Weekday Name" without a sort-by column. Needs a project (`.pbip`) or a template (`.pbit`): a `.pbix` does not show it |
| Slices or stacked bars are averages or percentages | One such value split into parts. Shares and average sizes are left alone, because those do add up |
| A big number is a sum of percentages or averages | Cards, KPIs and gauges only |
| Visuals with the same title show different things | On one page, with different fields, not on top of each other |
| A chart has no title | And no text near it either |
| Readers see names from the database | `cust_nm` or "Sum of Qty" shown in a table, a card or an automatic title |
| Page tabs still have their default name | "Page 1", in reports with more than one page |

**`--ask`** prints a question and, for every page readers can reach: page texts, filters (and whether readers can see them), and for each visual its title, fields, how they are added up, labels that differ from the field's name, axis starts, log scales, sorting, top-N limits, what drives the colours, and the measures that write titles and texts. For projects and templates the DAX of the measures follows; a very long formula shows its start and its end. A `.pbix` shows formulas only when someone left a model script (TMDL view) in it, and the sheet says that they may be out of date. Queries and data sources are never included. Exit `0`, or `2` when the report cannot be read. The MCP tool `vqs_check` returns the same text as `judge`, cut at 60,000 characters with a note.

**`--about NAME`** follows one number back to its data: a number, a field, a visual's title or a page, in any case, and repeatable. It prints every page and visual that shows it, also inside another formula such as a difference or a sentence, on hidden, drill-through and tooltip pages too; the filters and slicers there, and which slicers cannot change it; the complete formulas step by step, the functions and calculation groups they use, where each table is loaded from, the rows its query leaves out, relationships with the tables in between and switched-off ones, and security roles, also those on connected tables when a relationship carries the rule. `NO RELATIONSHIP` or `NO FILTER` warns when a chart splits a number by a table that is not connected to it, or only by a relationship that is switched off or filters the other way: every row may then show the same number. Plain `vqs check` reports only the certain cases of this. Data sources are named by kind only, never by server, address or path; formulas and the conditions of row filters are printed. An answer over 60,000 characters is cut, the list of pages first, and says so. It shows how the number is made, not whether the figure is right. An unknown name is refused with close matches (exit `2`). In `vqs_check` pass `about`, a list. A `.pbix` hides its formulas, so there only filters and fields appear.

Hidden visuals are skipped, and so are hidden pages unless a button leads there. VQS reads the set-up, not the numbers. We read samples of every rule's hits in 241 public reports and removed the rules that were often wrong, so silence is not proof that a report is clear. Exit `0` nothing found, `1` findings, `2` could not be read. Up to v0.10.0 another command had this name.

<a id="see-the-pages"></a>
## See the pages (`vqs look`, `vqs reader`)

```bash
vqs look "copy/Sales.pbip" --baseline "Sales.pbip"   # changed pages, before and after, plus look.html
vqs look "Sales.pbip" --page "Overview"              # one page of one report
```

Needs Windows, Power BI Desktop with the Bridge, and Microsoft's `powerbi-desktop` command. VQS opens temporary
copies, waits until a page stops changing, crops the picture to the page, closes only the windows it opened and
deletes the copies. About 12 seconds per picture. A `.pbix` brings its own data. A restyled project copy has none, so it borrows the
original's when the model is identical; without any loaded data the command is `blocked` instead of showing blank
pages. **The pictures show your report's data:** they stay in a local folder until you share them. Hidden pages
are not rendered. VQS does not judge the pictures, with one exception: a chart, table or card that showed data before and
**shows almost nothing now** is named, and the command ends with exit code `1`. It compares how much is drawn, not what: a wrong
number, or an error message inside the visual, is for you to see.

With `--baseline`, only pages the change can reach are shown. When only formulas changed, those are the pages that show
them, directly or through another formula. Any other change of the model (a column, a relationship, a query, a role), or a formula
used outside formulas, means every page, and the result says why. The picture list also names, per page, the visuals that
**look different**, those that look different **without a reason in the files**, and those that **changed but look the same**.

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
vqs gate Sales.pbip --baseline original/Sales.pbip --format text   # a few lines instead of JSON
vqs gate Sales.pbip --emit-baseline vqs-baseline.json      # store a baseline
vqs gate Sales.pbip --baseline vqs-baseline.json --decisions answers.json
```

With a baseline report, the gate also fails when a change adds something from the list of `vqs check`, such as a chart that repeats one number in every bar. It names the visual and the fix (`meaning.readers...`). Problems the baseline already had do not count.

**Meaning checks.** Against a baseline *report* the gate also asks whether the change made the report say
something else. These fail like any new finding and can be excused with the same `accept` answer:

- a red, amber or green KPI value, target line or conditional colour that is gone or changed sides (red to green);
- a conditional text colour that is below 3:1 on the table's own row colour;
- a colour scale that was reversed while the page still says "darker" or "lighter" (English only);
- text that had at least 3:1 contrast with its background and has clearly less now;
- a scale from one colour to another (red to blue) that lost its colours, or a scale whose two ends look the same now;
- a white or grey area that turned into a strong colour.

Two reports that name the same online model can be compared; `model` in the result then says that the model was not
checked. If the online models differ or cannot be read, the gate blocks. A model in the older `model.bim` format is compared as
a whole file.

Changed words, fields, filters, sorting, interactions, units and decimals, visuals or model files are listed under
`meaning.notes` with the old and the new value, because they are often the purpose of the change. `meaning.formulas` names every
changed formula with its text before and after and where readers see it. For work that should only change styling,
`--style-only` fails on them too, except units, decimals and a colour scale that turned because the page went from light to dark or back. `--style REPORT_OR_FILE` also fails on colours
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

The gate and composite GitHub Action ship in v0.3.0 and continue in v0.15.0. From v0.15.0, VQS is
also on PyPI as `visual-quality-system`. Select and review the source commit yourself, or use a
[published release artifact](https://github.com/analienx/visual-quality-system/releases/tag/v0.15.0)
after verifying its [SHA-256 digest](https://github.com/analienx/visual-quality-system/releases/download/v0.15.0/SHA256SUMS)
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

## Optional gate rules (`--config vqs.json`)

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

Unknown policy names, non-object `policies`, and non-boolean values block.

<a id="vqs-theme"></a>

## Themes step by step (`vqs theme`)

The steps behind `vqs restyle`, for when you want to see or edit the plan first. See
[theme engine](THEME_ENGINE.md) and [theme audit](THEME_AUDIT.md).

```console
vqs theme inspect REPORT --out theme-inventory.json
vqs theme preview REPORT --mode dark [--palette executive.json] --out plan.json
vqs theme apply REPORT --mode dark [--palette executive.json] --candidate-root ./candidates/dark
vqs theme audit ./candidates/dark --out theme-audit.json
```

<a id="vqs-doctor"></a>

## vqs doctor

Shows which outside tools are present (Microsoft's validator, the Desktop Bridge, a running Power BI Desktop) and which VQS is installed. It installs and changes nothing and always exits `0`.
