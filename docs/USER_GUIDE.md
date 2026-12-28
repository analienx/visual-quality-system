# VQS user guide

VQS makes Power BI reports look better and more consistent, and checks that nothing was harmed. It runs on your machine, calls no AI and gives the same result every time. You can use it by hand, or let an AI agent use it ([agent setup](AI_AGENT_QUICKSTART.md)).

**On this page:** [Is it for you?](#is-it-for-you) · [Install](#start-with-the-published-release) · [Pick a job](#pick-a-job) · [Large reports](#large-reports) · [Read the results](#read-the-results) · [When something goes wrong](#when-something-goes-wrong) · [Privacy](#privacy)

## The quickest way: in your browser

[Open VQS](https://analienx.github.io/visual-quality-system/), choose a `.pbix`, and you get:

1. **What readers may trip over**, in plain words, with the fix in Power BI. To find more, copy the prepared question into any AI assistant.
2. **A new look:** your brand colours, a ready-made palette or the look of another report, light or dark, sketched on your own layout.
3. **A new `.pbix`** with all its data, compared with the original before you download it.

The page runs VQS inside the browser. Your report is not uploaded, and the original is not changed. A 700 MB file took about a minute. Open the new file in Power BI Desktop and look at every page before you share it. The rest of this guide is for the command line, which can do more: many reports at once, pictures, pull requests and exact edits.

## Is it for you?

| Your situation | Use VQS? |
|---|---|
| A large report, or many reports, that should share one look | **Yes.** This is where it helps most: one command covers every page |
| Reports in Git, and changes arrive as pull requests | **Yes.** `vqs gate` catches harm without AI and without cost |
| Visuals with colours set by hand, which a Power BI theme cannot change | **Yes.** `vqs restyle` changes those too |
| An AI agent edits your reports | **Yes.** It gets short overviews, exact edits and an independent check |
| One small report with few custom colours | Power BI's own theme switch may be enough |
| You want a better story, other charts or a new layout | **No.** VQS does not judge taste and does not move visuals for you |

**Files:** `restyle`, `fleet`, `check`, `gate`, `look`, `learn` and `xray` take ordinary `.pbix` files and Power BI projects (`.pbip` with PBIR files). Templates (`.pbit`) work too, except in `look`, because they hold no data. `set` and `theme` need a project: in Power BI Desktop use **File > Save as > Power BI project**. A `.pbix` saved by an older Power BI must be opened and saved once in a current one. A `.pbix` that is encrypted (some sensitivity labels do that) cannot be read.

<a id="setup"></a>

## Start with the published release

1. Install Python 3.11 or newer and Node.js.
2. Download the wheel and `SHA256SUMS` from the [latest release](https://github.com/analienx/visual-quality-system/releases/latest) into one folder.
3. In that folder, check the download, then install it and Microsoft's report validator:

```bash
python -c "import hashlib; from pathlib import Path; print(hashlib.sha256(Path('visual_quality_system-0.15.0-py3-none-any.whl').read_bytes()).hexdigest())"
python -m pip install ./visual_quality_system-0.15.0-py3-none-any.whl
npm install --global @microsoft/powerbi-report-authoring-cli@0.5.0
vqs doctor
```

The first line must print the value that `SHA256SUMS` lists for the wheel. If not, delete the file and download it again. `vqs doctor` shows what is missing. Only `vqs look` needs Power BI Desktop; everything else runs without it, also on a Mac or in CI.

## Pick a job

Commands accept the `.pbip` file or its folder. Put quotes around paths with spaces.

### 1. Give a report a new look

```bash
vqs restyle "Sales.pbip" --gallery                                  # your layout in every palette; open the HTML and choose
vqs restyle "Sales.pbip" --palette petrol-gold --out "C:/Work/new"  # apply a palette
vqs restyle "Sales.pbip" --brand "#0B5FFF,#FF7A00" --mode dark --out "C:/Work/dark"
vqs restyle "Sales.pbip" --style "Best.pbip" --out "C:/Work/like-best"
```

You get a **copy**: a project gives a project, a `.pbix` gives a new `.pbix` with its data. The original is never changed. Read three lines of the output:

- `Custom colours left unchanged`: `0` means everything was covered.
- `CHECK in Desktop`: places a person should look at, for example a reversed colour scale.
- `Microsoft validation`: must say "no new errors". "NEW ERRORS" or "NEW WARNINGS" names what the copy added. "not validated" is not a pass.

Red, amber and green keep their meaning, and unreadable text colours are corrected. `--style` copies colours and theme fonts, not sizes, borders or layout.

### 2. See what readers may misunderstand

```bash
vqs check "Sales.pbix"
```

The worst findings come first, each with the places and the fix in Power BI. For example: a page shows only 2014 and nobody is told, a title says "by Product Category" but the chart shows continents, a big number adds up customer IDs. VQS reads how the report is set up, not its numbers, so it cannot say whether the figures are right.

**Rules find only part of it.** `vqs check "Sales.pbix" --ask` prints a question for any AI assistant, together with a short description of what every page shows and hides. Paste it into the assistant you use, or let your agent answer it. An agent that can open the files should also read the formulas and data queries itself: in our tests agents that relied on VQS alone missed real mistakes there. It holds page texts, field names, filter values and, where readable, formulas; it holds no data tables. Check that you may share those with that assistant.

**Where does this number come from?** `vqs check "Sales.pbip" --about "Net sales"` lists every filter that reaches it, the complete formulas and the tables behind them. Works with a number, a visual's title or a page name. A `.pbix` hides its formulas, so save it as a project (`.pbip`) or template (`.pbit`) first.

`0` nothing found, `1` findings, `2` could not be read. [All rules](CLI.md#check-what-readers-may-misunderstand-vqs-check)

### 3. Make pages consistent

```bash
vqs xray "Sales.pbip"                              # what differs between pages
vqs set "copy/Sales.pbip" --apply all --dry-run    # the exact edits, nothing written
vqs set "copy/Sales.pbip" --apply all              # make them
```

`vqs set` **edits the report you name**, so use a copy or a committed Git folder. `--apply all` only copies what most pages already do (corners, padding, gridlines, bold KPI labels). Findings marked OPTIONAL are for you to decide. Every run prints an undo command.

Differences in position and size are reported but not changed.

### 4. Check what a change did

```bash
vqs gate "changed/Sales.pbip" --baseline "original/Sales.pbip" --style-only
vqs look "changed/Sales.pbip" --baseline "original/Sales.pbip"
```

`gate` compares files: it fails on new inconsistencies, lost or unreadable warning colours, colours that contradict the page's text and, with `--style-only`, on changed fields, filters, sorting or model. `look` (Windows, Power BI Desktop) makes pictures of the changed pages, before and after, plus a `look.html` that shows them side by side. **Use both:** the gate cannot see how a page renders.

### 5. Give all your reports the new company colours

New logo, new colours, and dozens of reports to change. VQS makes a checked copy of every report in a folder. You look at the ones it lists, and at a few of the others.

1. **Put copies of the reports in one folder**, for example `C:/Reports`. `.pbix`, `.pbit` and Power BI projects can be mixed, also in subfolders.
2. **Try the colours on one report** and look at every page:

   ```bash
   vqs restyle "C:/Reports/Sales.pbix" --brand "#0B5FFF,#FF7A00" --out "C:/Work/try"
   ```

   The first colour leads. `--mode dark` makes it dark, and `--gallery` shows ready-made palettes. Do you have one report that already looks right? Use `--style "Best.pbip"` instead of `--brand`.
3. **Do the whole folder** with the same options:

   ```bash
   vqs fleet "C:/Reports" --brand "#0B5FFF,#FF7A00" --out "C:/Work/new-brand"
   ```

   The originals are not changed. The answer counts the reports that are done and names every other one with the reason; `fleet.json` in the output folder has all of them.
4. **Read the reasons:**

   | It says | What to do |
   |---|---|
   | `custom colours left unchanged` | Open that page. The colour comes from a rule, a formula or an add-on visual, so change it there if it is an old brand colour |
   | `CHECK in Desktop` | Open that page. A colour may no longer match what the text says |
   | `refused` | The report cannot be read, for example an old format or an incomplete project. It was not copied |
   | `failed` | Do not use that copy |
5. **Look at real pages.** Open each listed copy, and a few that are done, in Power BI Desktop. On Windows, `vqs look COPY --baseline ORIGINAL` puts the pages before and after next to each other.
6. **Prove that only the look changed:** `vqs gate COPY --baseline ORIGINAL --style-only`. It fails if a field, filter, sorting or the data model changed.
7. **Publish the copies yourself**, and keep the originals until people have used the new ones.

**What VQS does not change:** logos and other pictures, colours written inside formulas (DAX), and the colours of some add-on visuals. Replace the logo by hand.

**The same look next month:** save it once with `vqs learn "Best.pbip" --out house-style.json`, keep the file in Git and pass it as `--style house-style.json`. In pull requests, `vqs gate` with the same `--style` names colours that are not yours.

### 6. Guard pull requests

```bash
vqs gate head/Sales.pbip --baseline base/Sales.pbip --github
vqs gate head/Sales.pbip --baseline base/Sales.pbip --style house-style.json
```

Old problems never block a pull request, only new ones. Copy [this GitHub Actions workflow](../examples/ci/powerbi-quality.yml) and see [how to accept a deliberate change](OWNER_DECISIONS_AND_PR_GATE.md#pull-request-gate-vqs-gate).

## Large reports

VQS always covers every page and gives the same result for the same input, so size changes only the time:

| Report | Files to read by hand | Time for restyle, fix and all checks | Text an agent has to read |
|---|---|---|---|
| 50 pages, 540 visuals | about 960,000 tokens | about 1.5 minutes | about 2,800 tokens |
| 150 pages, 1,620 visuals | about 2.9 million tokens | about 2.5 minutes | about 4,300 tokens |

Measured on one laptop with v0.9.1: an overview, `restyle`, `set --apply all` and `gate`, without pictures. The test reports are copies of the pages of our fictional Contoso example, so a real report of that size will have more variety and different times.

How to work with one:

1. Restyle or `set --apply all` the whole report. Do not go page by page.
2. `vqs xray REPORT --brief` lists one line per page. Add `--pages NAME,NAME` for details of single pages (names are the page folder names, shown in brackets).
3. Run `vqs gate` on the whole report: its answer stays short.
4. `vqs look` needs about 25 seconds per page, so pick pages: `--page "Overview" --page "Sales"`. Take one page of each layout, every page named in a `CHECK` line and the pages people use most.
5. Limit an edit to a few pages with `vqs set COPY --apply all --pages NAME`.

## Read the results

| Exit code | Meaning | What to do |
|---|---|---|
| `0` | Done, nothing new found | Look at the pages |
| `1` | Something needs attention | Read the listed findings |
| `2` | Could not be done or checked | Read the reason. **Never treat this as a pass** |

A pass is not an approval. VQS compares files and rules; whether the report is good is your decision.

## When something goes wrong

| Message or problem | Reason and fix |
|---|---|
| `report must be an existing .pbip ...` | Wrong path |
| `stored in an older format` | Open the `.pbix` in a current Power BI Desktop, save it and try again |
| `waits at its sign-in window` | Power BI Desktop is not signed in. Sign in once, then repeat |
| `not validated` | Microsoft's validator is missing, or its schema site cannot be reached (offline, or it refuses after very many requests). `vqs set` writes nothing. Run `vqs doctor`, wait, then repeat |
| `has not published the file schemas` | Your Power BI is newer than Microsoft's public schemas. All other checks ran |
| `version_missing` or `model is missing` | The project is incomplete. Open it in Power BI Desktop and save it again |
| `no loaded data` from `vqs look` | Open the original in Power BI Desktop, refresh, save, then repeat |
| Colours left unchanged | They come from a measure, an image or a custom visual. Change them there |
| "No style of its own" from `--style` or `learn` | That report uses Power BI's defaults. Pick another one, or use `--brand` |
| `gate` fails on a change you want | [Accept that one finding](OWNER_DECISIONS_AND_PR_GATE.md#owner-decisions) with its `decision_id` |
| An edit was wrong | Run the `undo:` command that `vqs set` printed |

Still stuck? [Open an issue](https://github.com/analienx/visual-quality-system/issues) with the command and the message, without report data or pictures.

<a id="privacy-rules"></a>

## Privacy

VQS sends nothing anywhere, also not from the web page, except that Microsoft's validator may download its public schemas. Pictures from `vqs look` and files under `%LOCALAPPDATA%\VQS` can show business data: do not commit them and do not attach them to public issues. An AI agent that reads your report or its pictures sends them to its provider. Cloud submission of data or images requires explicit owner approval and must follow the applicable organization data-handling and privacy policies.

## More

[Every command and option](CLI.md) · [Use it with an AI agent](AI_AGENT_QUICKSTART.md) · [Capabilities and limits](CAPABILITIES.md)
