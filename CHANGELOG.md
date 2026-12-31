# Changelog

## v0.16.0 - 2026-12-31 - fail-closed Desktop UIA, layered transparency repair, stricter redaction, and verified AI review gains

See [detailed release notes](docs/RELEASE_NOTES_v0.16.0.md) for the full review trail, 3-arm AI benchmark (`control` vs `v0.15.0` vs `v0.16.0`), and enterprise-evaluation summary.

- **Desktop UIA visual error detection and fail-closed hardening (`vqs look`):**
  - Reports Power BI Desktop visual errors (`visual_errors`) via Windows UI Automation, with bounded readiness retries for visible `"Visuals are loading..."` states (ignoring Desktop's permanent offscreen placeholder).
  - Fails closed (`needs_review` / `blocked`) on missing or unmatched page tabs, malformed or duplicate UIA results, swallowed exceptions, throwing `.NET` / PowerShell ETS property reads (`Read-UiaProp`), partial accessibility trees (`inspected < expected`), and malformed or duplicate `visual.json` metadata (including files containing both `visual` and `visualGroup`, non-bool `isHidden`, or non-string `parentGroupName`).
  - Hardened `Find-Canvas` against transient WebView2 initialization errors, fixed `PSScriptProperty` handling on Windows PowerShell 5.1, made tab matching case-sensitive, and prevented cycle loops in hidden-group resolution.
- **Restyle & colour contrast on layered/translucent surfaces (`vqs colours`, `vqs restyle`):**
  - Added bottom-to-top layered compositing (`surface_under()`), shape container-background-before-fill resolution, and `_blend_under()` so semi-transparent visuals blend against underlying layers instead of always the page paper.
  - Added `surface_bounds()` worst-case interval arithmetic (`#000000`–`#FFFFFF`) and guaranteed-AA repair for text on translucent picture-backed panels.
  - Stopped counting explicitly filled line shapes as opaque containers and prevented opaque unresolvable backgrounds from propagating `under_pic=True`.
  - Across **260 public reports** (`239` restyled, `21` refused, `237` colour-scored, `520/520` SHA-256 stamped receipts, **0 regressions** vs `v0.15.0` or original): dark mode reached **232 / 237 clean** (was `226`), **1,596 / 1,596 dark pages** (was `1,595`), **2 light visuals left** (was `9`), **4 unreadable texts** (was `7`), **28 weak texts** (was `37`); light brand colours improved to **76 unreadable** (was `82`) and **354 weak** (was `368`). `vqs gate --style-only` remained unchanged (`235/2/2` dark, `231/6/2` light).
- **Enriched `vqs check --ask`, strict 60k cap, and stronger path redaction (`vqs check`, `vqs trail`, MCP):**
  - Fixed truncation so headerless/single-page reports retain `FORMULAS` and calculated-column sections strictly within 60,000 characters (`0` of `260` reports over 60k chars; max `59,992`).
  - Redacted synthetic/local paths (`C:/...`, `localhost:...`, `./`, `../`, POSIX prefixes) across field-parameter labels, filter-only calculated columns, calculation-group items, user-defined functions, `FORMULAS` DAX literals (leaving `[format: ...]` outside), and bare unquoted role/filter values, while keeping normal text like `"Yes/No"`.
  - Fixed case-insensitive column lookup in `used_calculated_columns()`.
- **AI review comparison (`muse-ember-1.1 --effort xhigh`, 20 reports, blind A/B judges):**
  - **`v0.16.0` vs no VQS (`control`):** `129` vs `106` serious real findings (+21.7%), `10/188` (`5.3%`) vs `33/197` (`16.8%`) wrong claims (3.1x fewer), `11` wins / `3` losses / `6` ties (`p = 0.0574`), `−26.2%` API calls, `−21.0%` input tokens, `−19.5%` time.
  - **`v0.16.0` vs `v0.15.0` (direct head-to-head):** `136` vs `134` serious real, `15/188` (`8.0%`) vs `14/195` (`7.2%`) wrong claims, `10` wins / `6` losses / `4` ties (`p = 0.4545` — quality tie with slight directional edge), while cutting **API calls by 16.1%** (median `21.0 -> 15.5`), **input tokens by 11.4%**, and **duration by 12.1%**. Stale-`queryRef` errors dropped from `6` (`control`) to `2` (`v0.15.0`) to **`0` (`v0.16.0`)**.
  - Full caveats (reused 20 reports, Gemini blind judge family, `v0.15.0` contributor-mode run vs earlier default mode, `control-26` multi-turn JSONL extraction) are documented in [detailed release notes](docs/RELEASE_NOTES_v0.16.0.md).
- **Independent reviews on PR #243:** multiple review rounds (`962bb2d..96f9d87`) caught and verified fixes for P1/P2 findings covering Desktop UIA false passes, malformed/duplicate metadata, truncation, filled lines, path redaction, report `141` light-mode contrast regression, and layered transparency compositing. Subsequent hardening commits (`96f9d87..25254fd`) passed Windows CI (`1,510 passed, 5 skipped`) and the full provenance-stamped 260-report sweep.
- **Known limits / deferred to v0.17:** pre-existing `_covers()` `< 50` transparency cutoff in `vqs/colours.py` ignores 50–99% translucent overlays (unchanged from `v0.15.0`); report-level native G2/G4/G6 certification remains separate from static/CI checks.

## v0.15.0 - 2026-12-29 - company colours and dark mode that stay readable, tested on 260 public reports

- **Guide: give all your reports the new company colours**, step by step, and a README that starts with it.
- **`vqs restyle` repairs text whose colour comes from the theme** (slicer headings, cards, axes, titles, text boxes on photos), and numbers in or beside bars where the report fixes their place. Nearly black panels stay dark in dark mode; a coloured banner takes the brand colour.
- **Fixed: a gauge on its own coloured panel** kept a dark target number and a dark arc in dark mode, and **the numbers in Key influencers bubbles** could be white on a light colour. Both found by looking at the pages in Power BI.
- **Fixed: six faults that the independent reviewer found in this version's additions.** Text on a new card with its own dark fill; a dark grey bar that stayed dark in dark mode; `check --ask` left out tables and relationships between two tables and wrote half a sentence for tables without a query; `look` took a new card in the place of a chart for an emptied chart; `gate --format text` did not say what was not checked; a failed `restyle` removed an empty folder of the user.
- **Fixed: four faults that 100 reports unknown to VQS brought up.** A page colour that Power BI does not show (no transparency set, classic theme) was taken for the page's colour; a text box with only a colour was taken for see-through, although the classic theme draws it; a slicer heading lost the dark band its old theme gave it and stayed white; and VQS told people to discard a good copy because it had given a card its first colour.
- **Fixed: a group's place in the stack** counts before that of what is in it, also for groups inside groups, so the right panel is taken for a text's background.
- **Fixed: a restyle that cannot finish leaves no half-made copy** of a project behind.
- **`vqs check --ask` starts with what lies behind the pages:** row filters and unusual steps in data queries, switched-off and both-ways relationships, calculation groups and security roles. They survive when a long report is cut short.
- **`vqs look` names visuals that went almost empty** (`nearly_empty_now`) and then ends with exit code 1.
- **`vqs gate --format text`** answers in a few lines, and says which pages it cannot judge because text lies on a picture. JSON stays the default.
- **A `.pbix` hides its formulas:** `vqs check` now says how to include them with a Power BI template.
- **`pip install visual-quality-system`:** a workflow, started by hand, uploads each published release to PyPI, which gets a page of its own.
- Tried and left out of `vqs check`, because fewer than 9 in 10 hits were right on 260 public reports: queries cut to the first rows (0 of 4), added-up measures that should not be (about 2 of 5), a year fixed in a query (about 3 of 4) and charts by month that join several years (at most 5 of 14). `--ask` shows an AI the facts instead.
- **Fixed: names in other alphabets stopped VQS on Windows.** The MCP server and commands whose output went to a file or an agent failed on a character that Windows' old character set does not have, such as `ř`, `年` or `→`. Everything is UTF-8 now.
- **Fixed: colours that a report's own theme sets for one type of visual** slipped through `vqs restyle`: light blue slicer panels stayed in dark mode under light text (184 slicers in one public report), and chart titles or axis labels could be faint. 84 of 260 public reports have such settings. `vqs gate` did not see it either; it does now.
- **Fixed: page pictures in dark mode.** A picture behind a page keeps its colours, so light text landed on light pictures, in 12 of 260 public reports. When a report changes between light and dark, `vqs restyle` now makes page pictures 85% see-through and says so, and `vqs gate` fails when a page turned dark but kept its picture. Without such a change, text placed on a picture keeps its own colour. The check in `vqs gate` covers pictures that are less than half see-through.
- **Fixed: `vqs gate` reported a changed model** for a report that uses an online model while another model lies next to it. `vqs check` no longer reads that other model either.
- **Fixed after an outside review of this version:**
  - `vqs restyle`: hidden visuals no longer count as the background of visible text; a picture around the page also keeps the one on it; a theme's title bars and card fills follow dark mode; pure white or black text can become readable; funnel numbers with a fixed colour stay readable when the bars change.
  - `vqs gate`: accepts a page picture that was replaced for dark mode; compares reports whose pages are all hidden; notices a new problem also when another one of the same kind was fixed; judges text on pages that had no colour of their own; ignores panels the theme does not draw; and uses the base theme the report names.
  - `vqs check`: columns in new-style cards are figures of their own, not a split by row.
  - Wrongly shaped formatting makes a report unreadable for `vqs restyle`, `vqs gate` and the other commands that measure a report (`look`, `xray`, the browser page). It was passed on unread.
- **Fixed: deliberate black panels turned near-white in dark mode**, and a page with a see-through margin of its own stayed white under light text. Found when the measuring script was corrected after that review.
- **Fixed: white text taken from the theme became the dark page colour** in dark mode where VQS did not know what lies behind it: numbers inside bars and gauges, some slicer headers and cards. 47 of 260 public reports have such texts.
- **Fixed, dark mode:** the area around the page stayed white; a darker shade of a theme colour turned into a pale panel; small buttons and chart tooltips stayed bright; and funnel numbers that VQS recoloured could sit at 3:1 on a dark bar.
- **Fixed: a small button or shape under the middle of a visual was taken for its background**, so `vqs restyle` could write dark text on a dark page (seven invisible slicer headers in one public report).
- **Fixed: `vqs restyle` left bright panels in dark mode** when a background (also a slicer's or table's own), or a large shape or button, took a colour from the theme's chart colours (a pink gauge panel, a yellow page-wide button). They get a dark tint of that colour now.
- **Fixed: `vqs set` and `vqs restyle` failed when Microsoft's theme schema could not be downloaded.** They try again, and if it still fails they say the theme was not checked against that schema instead of reporting a new problem.
- **Fixed: a false page-margin warning.** A visual ending a fraction of a pixel past the page edge was left out, so the margin was measured from another visual. An agent moved an unrelated title box because of it.
- **`vqs gate` says what is missing** when the original was copied without its semantic model, and agents are told to copy the whole project folder.
- **Fixed: `vqs restyle` left white buttons and light cards in dark mode.** A button's fill got the colour meant for text, and new-style cards (`cardVisual`) kept their own fills and text colours, so light text could land on a light card. Found on large public reports.
- **The skill no longer lets agents rely on VQS alone.** They start with `vqs check` and then read the formulas, data queries and relationships themselves. On 30 random public reports Claude Haiku with the old text found 97 real problems, without VQS 132. With the new text, on 8 other reports: 26 against 24, serious ones 12 against 14, at about a fifth of the cost.
- **AI agents use VQS when it matters.** The texts agents read (`AGENTS.md`, the skill and the MCP server) now start with when to use VQS: after every change, not only for formatting. In our test, small models asked to swap a table for a chart had ignored the old text.
- **`vqs gate` fails when a change adds something readers would misunderstand**, such as a chart that shows the same number in every bar or an axis that no longer starts at zero, and names the chart and the fix. Before, an agent had to find its own mistake in the shortened list of `vqs check`.
- **Fixed: `vqs set` refused titles with `&`, `%`, `$`, `!` or `;`**, and stored an apostrophe in a way Power BI does not use.
- **Fixed: `vqs gate` failed after a table was removed**, because a page with only some of the usual paddings, corners or lines counted as different.
- **Fixed: the documented MCP setup** started with `python`, which fails when VQS is installed on its own (uv, pipx). It is `vqs-mcp` now.
- **`vqs check` finds charts that repeat the same number in every row or bar**, because no relationship connects that number with what it is split by, or one is switched off or filters only the other way. It names the chart, the number and the field. In 241 public reports it found 5 charts in 3 reports, all right when read by hand; for one of them Power BI itself showed the same value in every category. With one relationship of the demo report switched off it names exactly the 8 charts and tables that Power BI changed. Five hits are too few for a rate, and how many such charts it misses is not known.
- Tried and left out: a warning for slicers that change nothing (3 of its 5 hits were right), and one for a single repeated number next to others that do change (it took a flat budget line for a fault). `vqs check REPORT --about "PAGE"` still says which slicers do not change a number.
- **Microsoft's report skill** is up to date with their version of 20 December 2026. New in it: agents ask before they add a visual from the marketplace, treat what the marketplace says as untrusted, and colour scatter and treemap charts with the right rule.

## v0.14.0 - 2026-12-26 - where a number comes from, and what a change reaches

- **`vqs check REPORT --about "NAME"`**: where a number comes from. Every page and visual that shows it, also inside another formula, the filters and slicers there and which slicers cannot change it, the complete formulas, functions, tables, relationships and the security roles that reach it. It warns when every row of a chart may show the same number, checked against Power BI Desktop. Data sources are named by kind only, never by server, address or path; formulas are printed as written, and so are the row filters of security roles and queries (`Table.SelectRows`), except texts in them that look like an address, a path or an e-mail. What is printed may still contain private values. `about` in `vqs_check`.
- **`vqs gate` names changed formulas**, before and after, and where readers see them. Notes about fields, filters and sorting say what was and what is. It now also notes changed words (titles, text boxes), and `--style-only` fails on them.
- **`vqs look --baseline` shows fewer pages:** after a formula change only the pages that show it. Anything VQS cannot follow means every page, with the reason. It also names the visuals that look different, and those that do so without a reason in the files.
- **Fixed: `vqs gate --style-only` passed a copy with a changed formula in the report itself** (`reportExtensions.json`, common with shared online models). It fails now, and names the formula. `vqs check --ask` shows these formulas too.
- **Fixed:** formulas that write a name in other upper or lower case than the model were not followed (38 links in 9 of 253 public reports).
- **Fixed: `vqs check` and `vqs gate` could miss formulas.** Three quotation marks in a row inside a text (`"""`) hid the formulas after it, 161 in 9 of 214 public reports, and a text that looked like a comment or a setting cut a formula short. Small lines in table cells, "percent of total", grouped fields and calculations made in a visual are read now too.
- **Fixed: settings of a column or measure were read as part of its formula** (also the goal and status blocks of a KPI), and a text of several lines lost lines that looked like a setting. A KPI's goal, status and trend are followed as formulas of their own, and a calculated column written with `expression:` counts as one.
- **Fixed:** the order of pages missing from `pages.json` changed from run to run.
- **Fixed, from a second review before release:** `look` overlooked a visual removed from a group; backtick fences were printed as part of formulas of columns, functions and KPIs and in the before and after of `gate`, where fencing a formula also counted as changing it; a page without any number did not say so; row filters of several or combined queries read as if all held at once; a column formula written as an `expression` property over several lines was not read.

## v0.13.0 - 2026-12-25 - templates, and the formulas behind the words

Found by running every command on 22 large, recent public reports (up to 28 pages and 1,200 visuals):

- **Templates (`.pbit`)** work like `.pbix` files in all commands except `look`, and in the browser. A template keeps its formulas readable, so `--ask` shows them. Formulas of projects with an older `model.bim` are shown too.
- **`vqs check --ask` says where texts come from:** titles, subtitles, page texts and small card figures written by a measure are named, with their formula. So are measures that colour data. Colour codes no longer crowd out the page text, and a long formula shows its end, where its result is.
- **Fixed false alarms in `vqs check`:** a hidden slicer that only holds a setting, such as a target of 95%, is not "part of the data". `--ask` still shows the hidden value. Subtitles, and texts written by a formula that names the chosen value, count as telling the reader.
- **`vqs restyle` names formulas with fixed colours**, once each, with their colours and pages. Pictures drawn by formulas (SVG, HTML) kept their old colours without a word before. The longest output fell from 36,600 to 2,700 characters.
- **Fixed restyles that `vqs gate` rejected:** shaded table cells keep their direction when the page says "darker = higher", and the highest value stays visible against the table. Bars that shared one colour still share one.

## v0.12.1 - 2026-12-24 - who checks what

- The skill now says who answers what: `vqs check` for facts, any model with `--ask` for meaning, a strong model for calculations, the person for intent. Agents prove each finding against the sheet, finish one report before the next and no longer open Power BI Desktop for this question. Tried with Claude Haiku, Sonnet and Opus on Microsoft's public samples.

## v0.12.0 - 2026-12-24 - what would readers misunderstand?

- **VQS in the browser** (`web/`): choose a `.pbix`, read what readers may trip over, pick a look, download a new `.pbix`. The same Python code runs inside the page; nothing is uploaded.
- **Ordinary `.pbix` files** for `restyle`, `fleet`, `learn`, `check`, `gate`, `look`, `xray` and the MCP tools. A `.pbix` in gives a new `.pbix` out, with its data model copied byte for byte. Unsafe, damaged, encrypted and older files are refused in plain words.
- **New `vqs check`** and MCP tool `vqs_check`: what readers may misunderstand, worst first, with the fix. Thirteen rules, chosen by reading their hits in public reports, such as hidden filters, only the top few, a logarithmic axis, calendar order, slices made of averages. The old `check` command, removed in v0.11.0, did something else.
- **`vqs check --ask`**: a prepared question for any AI, with a short sheet of what every page shows, how it is made and what it hides. Also a copy button in the browser and `judge` in `vqs_check`.
- `vqs look` says so when Power BI Desktop waits at its sign-in window.
- The sketch in `--gallery` shows readable chart names.

## v0.11.0 - 2026-12-24 - only what proved useful

VQS now does two things: give reports a new look (`restyle`, `fleet`, `learn`, `theme`) and check whether a change did harm (`gate`, `look`, `reader`), with `xray` and `set` for the overview and exact edits. Apart from the fixes below, their results are the same as in v0.10.0.

- **Removed commands:** `fix`, `run`, `design`, `triage`, `premium`, `review`, `inspect`, `check`, `measure`, `cycles`, `propose`, `repair`, `verify`, `verify-runtime`, `promote`, `run-status`, `decisions`, `visual-qa`, `spacing-audit`, `compare-renders`, `compare-authoring`, `evidence-report`, `capture`, `plan-capture`, `prepare-preview`, `bundle`, `review-images`, `request-review`, `adjudicate-bundle`, `regions`, `assurance`, `validate-plan`, `inventory` and `status`. They were slow, hard to use and had not made reports better. v0.10.0 is the last version that has them.
- **Removed MCP tools:** all except `vqs_xray`, `vqs_set`, `vqs_restyle`, `vqs_fleet`, `vqs_gate` and `vqs_look`. The setting `VQS_MCP_TOOLS` is gone.
- **Removed Python modules** behind these commands, including the Word checks. About two thirds of the code.
- The gate no longer writes a temporary evidence folder.
- **Fixed:** on a page that says "darker = higher", eight of the built-in dark palettes made the two ends of the map scale nearly equal.
- **Fixed false alarms in `vqs gate`:** a gold-to-pale-gold scale counted as two different colours, a dark navy card counted as a strong colour, and `--style-only` failed on a scale that only turned because the page went from light to dark.
**Fixed after running VQS on new public reports:**

- **More reports work:** older and newer PBIR format versions are read. Before, only a fixed list was accepted, so a Power BI update could lock you out. An unknown major version still blocks.
- **Reports made by other tools:** a theme version that is missing or written as text no longer stops `restyle`.
- **New Power BI versions:** when Microsoft has not published the file schemas yet, `restyle` and `set` run all other checks and say which one was skipped. Without a connection the answer is still "not validated".
- **No blame for old theme mistakes:** problems that were already in the report's own theme are listed as a note, not as new errors. Microsoft's validator skips such a theme in the original, so it can show more errors for the copy than for the original.
- **`vqs gate` with older models:** a `model.bim` is compared as a whole file, and other models in the same folder no longer block a report that names its own.
- **Colours:** red target lines on the second axis stay red, a barely tinted page background stays neutral, a "darker = higher" scale keeps its direction when a dark page turns light, and funnel charts no longer get a setting they do not have.
- A path that is too long for Windows is explained in plain words.

**Fixed after looking at public reports in Power BI Desktop**, where every file check had passed:

- **Grey instead of dark:** a half see-through page background mixed with Power BI's white margin, so a dark page came out grey with weak text. The margin is now dark too, and `vqs gate` judges text on the page colour a reader really sees.
- **Strips on slicers:** titles and items had their own tint. They now have the colour of the visual.
- **Ragged panels:** on a page where visuals touch each other or the edge and had the same colour as the page, they stay one area.
- **Funnel numbers** are light on dark bars.

**Also:**

- `vqs doctor` no longer looks for the Modeling MCP server, which VQS does not use any more.

## v0.10.0 - 2026-12-23 - restyle that works on real reports

Found by rendering Microsoft's eight public 2026 sample reports in light and dark mode.

- **`vqs restyle` keeps the report's own theme** and changes its colours only. Text sizes, fonts and switches stay, so numbers no longer get cut off in their cards.
- **Dark mode is readable on reports that use Power BI's newer default theme:** secondary text, axis labels, gridlines, borders, buttons, selected tabs and data bars.
- **White and grey theme colours stay white and grey areas.** They no longer turn into chart colours behind tables and pages. White shapes are not painted in the brand colour.
- **Colours with a meaning stay:** a scale from one colour to another (red to blue), and a red, amber or green set for a named measure.
- **Text is checked on what is really behind it:** a banner, a shape, a panel or a painted cell. If the new colours make it harder to read than before, it is adjusted, and the output counts these repairs.
- **`vqs gate` resolves theme colours** and fails when text drops below 3:1 (also reference lines, card details and slicers), a two-colour scale loses its colours, both ends of a scale become the same, or a white or grey area turns into a strong colour.
- **`vqs gate` compares two reports that use the same online model.** The result says that the model was not checked. Different or unclear models still block.
- **`vqs restyle` prints `CHECK in Desktop`** for visuals whose colours come from a measure when the mode changes, because it cannot adapt those.
- **Fixed:** a malformed text box could crash the measurement.
- **Fixed:** `vqs gate` blocked on some large reports with "baseline geometry is missing failing findings".

Known limits: colours that a measure returns are listed, not adapted. Labels inside bars, columns and treemaps are not judged. Restyling a copy a second time turns muted KPI text into full-strength text. Azure Maps visuals could not be rendered for this check, because they need a sign-in.

## v0.9.2 - 2026-12-23 - validation that cannot be fooled by long lists

- **Fixed:** `vqs set` and `vqs restyle` compared only the first 50 problems Microsoft's validator reported. On a report with more, a new error or an unreachable schema server could go unnoticed. Every problem now counts.
- **Fixed:** `vqs restyle` now reports new validator warnings, and a report that became invalid without a listed error.
- **Changed exit codes of `vqs restyle`:** `1` means new validation problems in the copy, `2` means not validated or refused. They were swapped.
- **Changed:** `vqs set` writes nothing when Microsoft's validator gives no answer before the edit (exit `2`). `--no-validate` edits without the check.
- **Fixed:** `vqs_xray` with `brief` always answered `pass` over MCP. It now gives the real result, and the text shows it too.
- **Fixed:** blank or unknown names in `--pages` are refused, `vqs set` refuses an edit outside the named pages, and the overview lists pages without visuals.
- **Fixed:** `vqs xray --brief --out FILE` writes the file; option combinations that were silently ignored are refused; `vqs agents-md` refuses a missing folder or a broken marker instead of crashing or doing nothing.

## v0.9.1 - 2026-12-22 - large reports, and docs that show how to use it

- **Short answers for large reports.** `vqs xray --brief` prints one line per page above 15 pages; `--pages` (MCP `pages`) shows the visuals of the pages you name. `vqs set` groups more than 40 edits by kind, and `vqs restyle` shortens its list of kept meanings. A complete job on a 150-page report now returns about 4,300 tokens instead of 78,000.
- **Fixed: `vqs set` ended with exit 1 when the report already had validator warnings.** Only problems that the edit adds count now; the older ones are shown as such.
- **Fixed: `vqs restyle` called a copy validated when Microsoft's schema server was unreachable.** It now says "not validated", which is not a pass. `vqs set` follows the same rule.
- **The agent skill covers large reports:** whole-report commands instead of page by page, and which pages to render.
- **Documentation rewritten around what you want to do:** README, [user guide](docs/USER_GUIDE.md) and [AI agent setup](docs/AI_AGENT_QUICKSTART.md) with prompts. The repair and evidence workflows moved unshortened to [advanced workflows](https://github.com/analienx/visual-quality-system/blob/v0.10.0/docs/ADVANCED_WORKFLOWS.md).

## v0.9.0 - 2026-12-22 - see it, copy it, scale it, prove it

- **`vqs restyle --style REPORT`** makes a report look like another one. `vqs learn REPORT` writes that look (colours by role, chart colours, theme fonts) to a small `vqs.style/1` file. Unreadable text colours are adjusted and printed; a report without a style of its own is refused.
- **`vqs gate --style`** fails on colours outside the house style; with a baseline, only on new ones. Shades of a house colour and red, amber and green are allowed.
- **`vqs fleet FOLDER`** restyles every report in a folder into checked copies and lists only the ones a person has to look at.
- **`vqs look REPORT [--baseline ORIGINAL]`** renders pages in Power BI Desktop (Windows) from temporary copies and writes cropped before and after pictures plus one HTML page. It closes only the windows it opened.
- **`vqs reader FOLDER`** compares what small models read on those pictures before and after. `vqs look` writes the prompts; VQS calls no AI service itself.
- **`vqs gate` checks meaning.** Against a baseline report it now fails when a red, amber or green signal is lost, turns green from red, or becomes unreadable, and when a colour scale contradicts the page's text. Changed fields, filters, sorting, units, visuals and model files are listed; `--style-only` fails on them, except units. Accept a deliberate change with the `decision_id` that each new item now shows. **This can fail pull requests that passed before.**
- **`vqs restyle` runs the same check** on its own result and prints problems as `CHECK in Desktop`.
- **An agent skill ships with the package.** `vqs agents-md FOLDER` now also installs it to `.claude/skills/vqs` and `.agents/skills/vqs`: which command for which request, the order of steps, how to read results and what to look for in the pictures. A `SKILL.md` that VQS did not write is kept.
- **The MCP server lists six tools instead of thirteen:** `vqs_xray` (with `brief`), `vqs_set`, `vqs_restyle`, `vqs_fleet`, `vqs_gate` and `vqs_look`. The older repair and evidence tools still answer when called by name; `VQS_MCP_TOOLS=all` lists them again. The server sends a short guide when an agent connects, so no `AGENTS.md` is needed.
- **Fixed: a map could say the opposite of its colours.** In dark mode the colour scale was reversed, so a title like "darker = higher" became false. If the page says darker or lighter (in English), the scale now keeps its direction; any other reversed scale is reported as `CHECK in Desktop`. **Look again at dark copies made with v0.8.0 or earlier that contain maps or gradient charts.**
- **Fixed: `vqs set --apply all` could make gridlines harsher.** It copied only the style of the usual gridline ("solid"), not its transparency, thickness and colour.
- **Fixed: subtitles lost their hierarchy.** Grey text-box text that was weaker than the page's titles got the title colour; it now stays muted.
- **Fixed: red, amber or green target lines turned grey.** They keep their hue in a readable shade.
- `vqs restyle` prints `Meaning kept:` instead of `Status colour kept:`.

## v0.8.0 - 2026-12-22 - restyle a report in one command

- **`vqs restyle REPORT`** writes a themed copy, compares Microsoft validation before and after, and prints which `.pbip` to open. New errors or a failed integrity check exit 2; a validator that could not run exits 1 and is never reported as a pass.
- **`--brand "#hex[,#hex,#hex]"`** builds a full light or dark palette from brand colours with readable contrast and distinguishable chart colours. Adjusted colours are printed old -> new.
- **Status colours keep their meaning.** KPI values that stand out in red, amber or green, and text colours in conditional rules, keep their hue in a shade readable on the new background; each change is printed. Clashing cell-background rules are reported, not changed.
- **`--gallery`** writes one self-contained HTML page sketching the report's own layout in every palette. It is a sketch, not a render.
- **Fixed: theming was refused for no reason.** A first colour on a visual without formatting was read as a selector change and blocked 5 of 14 public test reports.
- **Fixed: theming could write an invalid report.** A report without a custom theme got one without the `reportVersionAtImport` Microsoft requires, while VQS said pass. The base theme's value is now copied; a report that names none is refused. **Reports themed with v0.7.1 or earlier may have this error: theme them again.**
- **`vqs --help`** starts with the few main commands. Every existing command is unchanged.

## v0.7.1 - 2026-12-20 - real-world reports

Found by running v0.7.0 on 14 public PBIR reports (5 could not be read; now 2, which Microsoft's validator also rejects).

- **`xray --brief` never reads a blocked report as clean.** It printed "0 findings" with exit 0 when the full xray was blocked; it now prints the blocked reason and exits 2.
- **Microsoft's bookmark index.** `definition/bookmarks/bookmarks.json` with `items` (children are bookmark names) is read; the legacy `groups` shape still is. Wrong-shaped indexes still block.
- **Folders with several semantic models.** The model the report names in `definition.pbir` `byPath` is used; a folder whose report names none of its models still blocks.
- **Blocked reasons name the cause**, e.g. `page_metadata_incomplete (page1, width/height)` or `unsupported_report_version (definition/report.json, ...)`.
- **`vqs set` / `--undo`** block with a message (exit 2) instead of a Python traceback when the project cannot be resolved; `--apply all` with nothing AUTO-fixable says "nothing to change" (exit 0) and names OPTIONAL fixes.
- **Fewer false findings.** A field-less visual (text box, panel) behind another visual that it fully contains is a background, not an overlap, matching the gate's existing `layout.no_visual_overlap` rule; gaps wider than 64 px are section breaks and are not compared as gutters (`max_gutter` rule). On the 12 now-readable reports overlaps fell from 16 to 1. **This loosens `vqs gate`** for gaps wider than 64 px (gutter findings are gated); neither rule change had a separate owner OK.

## v0.7.0 - 2026-12-20 - findings agents can act on

- **`vqs set` and `vqs xray --brief` for token-lean agents.** `--brief` lists every visual with its current formatting and marks findings VQS can fix (AUTO). `vqs set REPORT --apply all|RULE` makes those edits; `vqs set REPORT "VISUAL object.property=value" ...` makes your own, encoded by Microsoft's catalog. Each run is all-or-nothing on the working copy you name and prints proof (changed files, every other file byte-identical, xray before -> after, Microsoft validation, `--undo` command). `vqs agents-md FOLDER` writes the quick path into AGENTS.md.
- **Fewer false alarms on KPI number formats.** Label precision/display-unit peers are compared only between measures of the same kind (count, percent, currency, from TMDL `formatString`), and decimals only between cards shown in the same units; display-unit differences are advisory and no longer fail `vqs gate`.
- **One starting path.** `vqs --help`, the end of `vqs xray` and the VQS skill now lead with `xray --brief` -> `vqs set --apply all --dry-run` -> `vqs gate`; `vqs fix`/`vqs run` remain the sealed candidate and Desktop evidence workflows. Table-width, fractional-position, single-highlighted-KPI and advisory fixes are OPTIONAL and never part of `--apply all`.
- **`vqs gate` gates `vqs xray` findings.** New review-severity consistency findings (label precision/display units, cross-page drift, colour conflicts, table width, KPI fill, truncated bar axes, spacing) now fail the gate; a drift that spreads to another page counts as new. Off-canvas visuals no longer make the spacing audit unmeasurable. **Breaking:** stored baselines move to `vqs.gate-baseline/3`; v2 files block until regenerated with `--emit-baseline`.
- **`vqs xray` findings list** with stable ids, `review`/`advisory` severity and exact JSON-pointer fixes where the value is certain (agents apply them to their own copy; VQS never does). New checks: lone tinted KPI card, explicit non-zero bar axis start, bars sharing colours without a legend. Title-vs-slicer bottom-edge "drift" is no longer reported.
- **Readable first run.** `vqs --help` and the end of `vqs xray` point to one path: xray -> `vqs fix --format text` -> `vqs gate`. `vqs fix --format text` lists edits, owner questions with options and the exact answer command, checks VQS could not complete with their reason, what is left, the fixed copy and the owner-only promote command. `vqs design` no longer needs `--out`; it and `vqs triage` default to the user state directory instead of writing into the project. `vqs premium` Markdown shortens raw evidence.
- **Honest pass.** The run summary (CLI JSON and `vqs_run`) carries optional `consistency`: whole-report `vqs xray` review/advisory counts still on the candidate (or the original), `unknown` when unmeasurable. **Interface:** new optional field in the `vqs_run` output schema.
- **Offline schema hiccups.** Microsoft validation is retried (3 s, 10 s) when its only warnings are `PBIR_SCHEMA_UNREACHABLE`; a persistent outage blocks with a plain "retry when online" reason instead of a generic warning review, and `vqs design` puts the blocked reason in its next step.
- **Known limit:** a matrix whose row hierarchy has a drilled-up level (`active: false`) leaves duplicate-grain evidence incomplete, so `vqs fix` blocks on both bundled Contoso examples (follow-up issue).
- **`vqs_run` summary** lists each edit (page, visual, property, from, to) without file paths, and the tool description states that its verdict covers VQS review checks only.

## v0.6.0 - whole-report PBIR X-Ray and lower-noise spacing diagnostics

**Published 11 December 2026.** Adds read-only `vqs xray` / `vqs_xray` (13th MCP tool) for whole-report PBIR mapping and model-aware `--baseline` recapture planning, narrows `spacing-audit` false-positive exemptions (`multiRowCard`, dropdown slicers, `0..4 px` stacked header textboxes), and updates bundled `SKILL.md` guidance with explicit static limitations (PR #222, merge `f296363`, independent cross-family Claude review `#6283009601`). No G2/G4/G6 report-level acceptance. [Release notes](docs/RELEASE_NOTES_v0.6.0.md).

## v0.5.0 - agent-first design and repair

**Published 9 December 2026.** New compact CLI/MCP design workflow, coordinated candidate repairs, persistent disposable Desktop rendering with per-page witness checks, bounded residual repair, conservative visual measurements and run-scoped PNG cache. Table capacity is advisory. Native engineering benchmark passed on Desktop 2.160.1233.0. No G2/G4/G6 report-level acceptance. [Release notes](docs/RELEASE_NOTES_v0.5.0.md).

## v0.4.1 - native readiness, canvas calibration, visual groups & repair stabilization

**Published 4 December 2026. No G2, G4 or G6 report-level acceptance is claimed.**
Live two-report native Desktop certification remains a separate explicit gate.
Full detail and limits: [release notes](docs/RELEASE_NOTES_v0.4.1.md).

- **Complete multi-table data readiness & cache provenance (PR #190, `vqs/powerbi/modeling.py`, `vqs/capture.py`, `vqs/repair/execute.py`):**
  probes every required report-bound table (including nested PBIR `Aggregation`/`HierarchyLevel` bindings and local TMDL DAX dependencies) or the full live model twice via `COUNTROWS`, reconciles declared `TableCount` against distinct valid table names via read-only `table_operations List` (failing closed on incomplete/duplicate/malformed/contradictory inventory or unsupported full-model ports), tightens auxiliary table classification to require zero columns when metadata is present, and seals byte-identical `.pbi/cache.abf` carry-over provenance in `repairs.json`.
- **Colored, dark-theme & tall canvas calibration (`vqs/visual/canvas.py`, `vqs/visual/regions.py`, `vqs/visual/compare.py`, `vqs/review/bundle.py`):**
  supports framed colored/dark-theme and pillarboxed tall page boundaries, refuses top-banner occlusion, and unifies bounded `<=1px` integer-rounded uniform scaling (`verify_canvas_scale`) across canvas extraction, review bundles, region crops, and before/after pixel comparison (`compare_renders`).
- **Schema-valid PBIR `visualGroup` & `parentGroupName` coordinate authority (`vqs/pbir.py`, `vqs/visual/composition.py`, `vqs/visual/regions.py`):**
  resolves nested group canvas coordinates, propagates hidden-group ancestry, excludes non-rendered group containers from region crops, and fails closed on rotated, cyclic, or dangling groups.
- **Microsoft `'bool'` property encoding & per-operation repair isolation (`vqs/powerbi/author/compile.py`, `vqs/coordinator.py`):**
  compiles valid PBIR `'bool'` properties and partitions plans via `compile.partition_plan()` so blocked operations stay isolated in `held_operations` without halting unrelated valid repairs.
- **Recursive nested Power Query M `let ... in ...` analysis (`vqs/powerbi/cycles.py`):**
  analyzes nested M `let` scopes cleanly without false outer cycles or missed inner cycles.

## v0.4.0 - intelligent visual QA, spacing & padding audit, and trusted runtime gating

**Published 4 December 2026. No G2, G4 or G6 report-level acceptance is claimed.**
Live two-report native Desktop certification remains a separate explicit gate.
Full detail and limits: [release notes](docs/RELEASE_NOTES_v0.4.0.md).

- **Authoritative coordinator visual QA gate & trusted capture proof (WP-51–WP-55, PR #186):**
  wires `run_visual_qa` directly into `vqs run` / `vqs fix` `_handoff_stage`, sealing
  `visual-qa.json` and `capture-receipt.json`, replacing boolean freshness flags with an
  in-process HMAC-bound `CoordinatorCaptureProof`, and enforcing mandatory full-page &
  required composition/legacy check coverage (preserving PBIR-verified matrix-free
  `not_applicable`) on every entry path.
- **Change-impact capture planning & verified lineage (`vqs/capture_plan.py`, `vqs/capture.py`):**
  computes deterministic PBIR/model/runtime page fingerprints, requires allowlisted live
  `vqs.data-snapshot-attestation/1` + live Bridge-measured viewport + verified multi-hop
  parent lineage for cross-revision reuse (failing closed to `full_capture` otherwise), and
  adds model-bound `vqs.review-cache/2` review deduplication.
- **Deterministic spacing, design-system & source-fidelity audit (`vqs spacing-audit`, `vqs/visual/spacing_audit.py`, `vqs/repair/spacing_repair.py`):**
  checks margins, `1–8px` edge drift, horizontal & vertical gutters, peer sizing, container
  padding, modal design-system drift, and source-bound axis/unit/filter fidelity; synthesizes
  per-finding-verified spacing repairs for isolated candidates in runtime scopes.
- **Pixel QA v2, z-order occlusion & fail-closed state diffing (`vqs/visual/pixel_quality.py`, `vqs/visual/state_diff.py`):**
  measures header-to-body gap, body margins, type-aware padding skew, edge clipping, local
  WCAG contrast, error/`(Blank)` states, table scrollbars, opaque foreground occlusion, and
  fail-closed cross-filter state diffs.
- **Targeted specialists & CLI/MCP surfaces (`vqs visual-qa`, `vqs_visual_qa`, `--specialist-provider`):**
  adds 9 target-crop specialists with task-specific coverage when paired with a verified
  whole-page sweep, `vqs spacing-audit`, `vqs visual-qa`, `vqs_visual_qa` (11 MCP tools),
  and `--specialist-provider` / `--reviewer` flags across CLI and MCP.

## v0.3.0 - actionable triage, sealed receipts, and verified PR gate

**Published 1 December 2026. Power BI static source scope only. No G2, G4 or G6
acceptance is claimed.** Native Desktop before/after demos (WP-44 / #173,
WP-48 / #179) remain blocked by Desktop dirty-on-open / witnessed-Save behavior,
and human author pilot sessions (WP-49 / #178) remain to be run on the released
wheel. Full detail and limits: [release notes](docs/RELEASE_NOTES_v0.3.0.md).

- **Actionable `vqs triage` onboarding (WP-43 / #171):** prioritized findings,
  clear page/visual locations, accurate owner-decision counts, `--format json`,
  and malformed/non-ASCII path hardening.
- **Duplicate-analysis false-positive reduction (WP-40 / #170):** distinguishes
  visuals differing by saved filters/slicers, visual interactions, aggregation,
  axis scale, or value display formatting.
- **Independently opt-in style policies (WP-42 / #172):** peer typography
  consistency and 15% KPI row-height rules are now off by default across review,
  repair, remeasurement, CLI, and MCP unless opted in.
- **Geometry-aware PR regression gate and baseline v2 (WP-41 / #176):**
  `vqs gate` detects worsening overlap area and per-edge overflow even when
  another edge improves; introduces `vqs.gate-baseline/2` with effective
  policy digest and full geometry measurements.
- **Grouped typography decisions and explicit deferral (WP-45 / #175):**
  groups related typography questions, adds explicit `defer`, and enforces
  strict stale-answer rejection when the source digest changes.
- **Sealed complete run results and path-free compact interface (WP-46 / #177, #149):**
  atomically seals `vqs.run-manifest/2` and `vqs.run-result/1` with exact
  verified change records (surfaced by `vqs evidence-report`), introduces the
  path-free `vqs.run-summary/2` compact CLI/MCP output with privacy redaction,
  and retains compatibility with historical runs and legacy MCP clients.
- **Pinned composite GitHub Action for PR gating (WP-47 / #174):** adds root
  `action.yml` and `scripts/consumer_gate.py` with read-only permissions,
  exact head/base SHA checkout, physical checkout/symlink attestation, and
  diff-proven file/line GitHub annotations. Verified live on a hosted PR
  (`ubuntu-24.04`: seeded overlap exit `1` + line-248 annotation in run
  `46660942644`; clean edit exit `0` + zero error annotations in run
  `46661210447`), plus `python-version: '3.12'` compatibility fix for
  `ubuntu-latest` (Ubuntu 26.04, caught in run `46660620565`).
- **Frozen author usability pilot protocol (WP-49 / #178):** adds reviewed
  `docs/USABILITY_PILOT_PROTOCOL.md` for measuring usefulness, false alarms,
  and seven-day retention on two fictional reports.

## v0.2.0 - evidence you can hand to someone else

Scope frozen by the owner on 16 November 2026 ([#159](https://github.com/analienx/visual-quality-system/issues/159)).
**Power BI static source scope only. No G2, G4 or G6 acceptance is claimed.**
Full detail and limits: [release notes](docs/RELEASE_NOTES_v0.2.0.md).

- **`vqs compare-renders` (experimental):** reports, per page, where two
  exact-source captures differ in pixels and whether those differences fall
  inside the rectangles of visuals whose PBIR bytes changed. **The overall
  verdict is always `blocked` in this version, so the command always exits 2**,
  and no input supplies the missing answer evidence; read the per-page
  observations, not the verdict. Containment in an edited rectangle is an
  observation, **not attribution or causation** - another visual, a theme
  effect or a data change can move pixels inside the same rectangle. It
  refuses to run on unproven data population, a missing or unpopulated
  readiness probe, differing readiness probe hashes, a capture bound to another
  revision, differing page sets/canvas/scale, or an unmeasurable canvas. The
  probe hashes `COUNTROWS` on one table, so **equal hashes neither prove equal
  data nor establish causation**. `--margin` is a declared tolerance,
  defaulting to 0 and recorded in the result.
- **`vqs evidence-report`:** a readable account of a sealed run's **stage
  ledger** - recorded stage statuses, comparable before/after check names,
  owner questions and the candidate path. It **does not list the edit set** and
  says so; inspect the candidate and change evidence for actual edits.
  Complete-envelope binding is deferred (#149).
- **Copyable agent/CI quality gate:** `examples/ci/powerbi-quality.yml` runs
  `vqs gate` on a pull request against its base revision, pinned to a reviewed
  commit, writing SARIF and `::error` annotations. It refuses a placeholder
  revision, an absolute report path or a `../` traversal. Exercised against a
  simulated consumer layout with repository-relative SARIF output; **actual
  annotation placement on a pull request was not observed**, and third-party
  repository use remains outstanding.
- **Capture readiness and guided adoption hardening:** readiness states what it
  does and does not prove instead of implying data; the adoption command is
  shell-safe.
- **Behaviour change: the compact result is held to a 6,000-byte budget.**
  `vqs fix` / `vqs_run` previously printed an unbounded compact result, so a
  report with many cohorts could emit tens of kilobytes into an agent's
  context. The printed result is now measured in encoded UTF-8 bytes and kept
  within the budget by giving up restatable guidance first (`next_actions`,
  then `remaining`, then `blocked_reasons`), then `regressions`, and the
  decision record (`owner_decisions`, `waived`, `changes`, `fixed`) last. A
  question the owner has **already answered** is a redundant echo and is given
  up first, matched by its own `decision_id`; a question that is still
  **unanswered is never dropped**, however many of its siblings were answered,
  because answers are partial by design. Entries are only ever dropped whole,
  and every omission is counted in a new `omitted` map. **Owner questions and
  their options are never truncated:** if mandatory decision content exceeds the budget on its own,
  the result instead carries `compact_overflow` and an empty `needs_review`,
  stays `blocked`, and directs the reader to the full result before answering.
  That overflow form is itself measured against the budget: optional scalars
  are surrendered in a fixed order and listed in `omitted_fields`, and a
  `run_dir` too long to print is replaced by a `{bytes, sha256}` stand-in so
  it stays identifiable. `verdict`, `outcome`, `acceptance` and
  `promotion_performed` are never surrendered.
  Two consequences worth planning for: the budget engages on ordinary runs,
  not only pathological ones - a routine repair of the committed fictional
  Contoso report prints about 5,990 bytes and already trims guidance - and
  `next_actions` and `blocked_reasons` were, as before, capped at 8 and 12
  entries in the compact view, so their `omitted` counts are relative to that
  capped view rather than to the sealed run. Use `--report-out <file>` or the
  sealed envelope in `run_dir` whenever the complete result matters.
- **Behaviour change:** `vqs premium --contract` now fails closed when the
  supplied JSON is `null` or any other non-object, and a wrong-shaped archetype
  is reported as a contract error (WP-35 / #144).
- **Deferred to the v0.3 / acceptance track and not blocking this version:**
  data/answer evidence parity (#131), analytical design critique (#142),
  complete-envelope sealing (#149), and the native two-report demonstration
  (#152, #16, #115-#120).

## v0.1.2 - verifiable decisions and regression gates

Packages the functionality merged after v0.1.1 as one release, after a review
of the whole `v0.1.1..main` delta. **Power BI static source scope only.** No
native Desktop behaviour, Shape Map country clicking, contextual tooltip hover
or Word/DOCX certification is added, and no report-level G2/G4/G6 acceptance is
claimed. See [release notes](docs/RELEASE_NOTES_v0.1.2.md) and the
[open-issue reconciliation](https://github.com/analienx/visual-quality-system/blob/v0.10.0/docs/V012_ISSUE_RECONCILIATION.md).

### Release review fixes

Each was reproduced before being fixed and carries a negative control.

- **Owner waivers can no longer clear missing evidence.** `run_check` reports
  `fail` whenever any check fails, which masks a co-existing `blocked` finding
  in the verdict, and the waiver path only looked at `fail`. On the committed
  Contoso report, `vqs run --mode review --decisions` with every failing check
  waived returned `verdict=pass`, `acceptance=true` and
  `outcome=accepted_with_waivers` while two oracles stayed `blocked` in the
  sealed findings. Waivers now require an empty non-waivable set, the run
  reports the honest `blocked` verdict, and the summary names the unprovable
  checks in `unwaivable_findings` plus `blocked_reason`.
- **`owner-decision:` is authority, not a string prefix.** `--plan` and
  `--decisions` are mutually exclusive, so a hand-written plan carrying that
  marker claimed an authority no sealed answer backs; it now blocks, and the
  refusal names `--decisions` as the real route. The same refusal covers
  `vqs repair` and MCP `vqs_repair`, which execute a plan file directly:
  the public Python API also rejects caller-supplied owner-operation authority.
  The private coordinator implementation accepts trusted internal operation sets;
  it is not authentication or a sandbox for in-process Python code.
- **One overlap conflict keeps one subject.** Four branches omitted `pair=`, so
  `subject_of` fell back to `visual=` and identity changed with the facts,
  making `vqs gate` report a spurious `new` plus a spurious `fixed` for an
  unchanged conflict and silently voiding an owner `accept`.
- **A blocked gate is no longer silent.** An unreadable visual document blocks
  the comparison, and `--sarif`/`--github` were skipped entirely, so CI got
  exit 2 with nothing to annotate. A blocked gate now emits one
  `vqs.gate.blocked` SARIF error and one `::error title=...` annotation; exit
  codes are unchanged. Annotations use the runner's `::error <properties>::`
  syntax: the earlier `::error,title=` form (blocked gate, or a new item
  without a file) was printed as plain log text, not annotated.
- **`vqs gate --emit-baseline` without `--baseline` exits 0** and reports
  `baseline_written`. It previously wrote the file and then exited 1, failing
  the documented CI step that had just succeeded.
- `vqs decisions template --out` refuses symlinks and opens exclusively; it
  previously followed a link and wrote through to its target.
- The `adopt` command is quoted for the shell the owner runs it in:
  PowerShell on Windows, with every PowerShell single-quote delimiter
  (`'`, U+2018, U+2019, U+201A, U+201B) doubled, and `shlex.quote` on
  Linux/macOS. A POSIX-quoted command pasted into PowerShell truncated a run
  root containing an apostrophe and executed text after a typographic quote.
  The guided result also no longer drops owner questions after the twelfth
  or declared changes after the fiftieth (backported from #136 and #140).
- The Microsoft metadata gate admits `visual.visualContainerObjects*` as well
  as `visual.objects*` — the two layers the typed binder addresses and the
  measurer emits — so capability is decided by Microsoft's catalog. Because a
  refusal rejects the whole plan, one owner-answered container-title size
  previously discarded every other answered edit in the run.
- Native source-identity guards compare **content identity** (sha256 + size)
  instead of the full snapshot, so Desktop re-writing identical PBIR bytes no
  longer aborts a genuine capture as "source changed".
- An interrupted Desktop PID lease no longer blocks every later capture.
  `claim_artifact` publishes its owner record atomically (a complete file,
  hard-linked into place), so a live claim is never visible without an
  owner, and takes over an ownerless lock only once it is
  `STALE_LOCK_SECONDS` (60 s) old and still the same file. Takeovers are
  serialised by a built-in OS file lock, so two claimants can never both take
  over one abandoned lock. A lock naming an owner is never taken over.
- A report name containing U+2028, U+2029 or U+0085 no longer crashes a run.
  Events are written with those characters raw inside JSON strings, and the
  event log was read with `str.splitlines()`, which also breaks there; `vqs fix`
  stopped with a `JSONDecodeError` traceback and left an unreadable ledger
  (present since v0.1.1). The log is now split on `\n` only.
- Desktop PID attestation shares one CIM probe and one
  `CommandLineToArgvW`-correct parser (`vqs.powerbi.os_process`) instead of a
  second script and a quote-matching regex.
- The Windows Desktop probe pins the Power BI Desktop version, always records
  the installed ProductVersion, fails when it disagrees with the version the
  recorded evidence names, and refuses to fetch an unverified installer. Its
  push trigger is scoped to `main`.
- Removed a private session-handover note that had been published in `docs/`.

### Acceptance

The cross-platform clean-wheel runner now exercises the chain this release is
about — `fix` → `decisions template` → answered `fix` → `changes` → explicit
adoption, plus `gate` → SARIF — on Ubuntu and Windows across Python
3.11-3.13, with stale answers, unusable answers and a forged owner proof as
negative controls. At the reviewed runtime revision `5422e0d`, hosted Windows
Python 3.12 passed 2,269 tests (7 skipped); Ubuntu Python 3.11–3.13 each passed
2,230 tests (46 skipped). All 14 hosted checks and six clean-wheel environments
passed. Final publication changes release documentation only.
Native Desktop, G2/G4 and G6 acceptance remain separately gated;
[#115](https://github.com/analienx/visual-quality-system/issues/115),
[#116](https://github.com/analienx/visual-quality-system/issues/116),
[#117](https://github.com/analienx/visual-quality-system/issues/117),
[#120](https://github.com/analienx/visual-quality-system/issues/120) and
[#16](https://github.com/analienx/visual-quality-system/issues/16) stay open.

### Legible, adoptable fix results

- `vqs fix` / `vqs_run` results now include `changes` (page, visual, property, from → to for every candidate edit) and, for a verified candidate, `adopt`: the exact `vqs promote` command and `vqs_promote` arguments, so neither a person nor an agent has to guess internal run ids. Adoption stays an explicit owner step that keeps `<report>.vqs-backup`.
- AGENTS.md: rules for owner decisions (agents never pick options), adoption, the PR gate, the disposable Desktop probe, subprocess encoding and author-side reviews.
- `vqs doctor` reports the installed Modeling MCP version (it showed `unknown` although `0.5.0-beta.16` answers `--version`); every doctor version probe now runs with stdin closed so a stdio server cannot block it.
- `vqs gate --decisions`: answers written on the original (base) revision now acknowledge the findings that still exist in the candidate head instead of counting as `unmatched_waivers`. They never excuse a finding the change introduces, and a stored JSON baseline accepts none.
- `vqs capture` without `--live-data` says what it does not prove: `modeling` carries `data_population: unproven` and a `--live-data` next action (a cache-less candidate renders `(Blank)` everywhere and still captures). No `data_readiness` is fabricated.
- Capture manifests fill `desktop_version` from the PID's own `PBIDesktop.exe` ProductVersion when the Bridge omits it (Bridge 1.0.0 does), with `desktop_version_source` `bridge` / `os-executable`.
- Native owner-laptop run on Power BI Desktop with a non-ASCII scratch folder: see the table in `docs/V012_NATIVE_G_ACCEPTANCE.md`.

### Review follow-ups for owner decisions and the PR gate

Findings from an independent code review of PR #122, each with a regression test:

- A check with any still auto-fixable conflict can no longer count as fully waived (previously `accepted_with_waivers` could excuse an unwaived overlap).
- `vqs gate` fails closed (blocked) when the review produced no findings, instead of reporting "nothing new"; the baseline is reviewed with the same `--config` as the head.
- Finding subjects always include the page, so identical visual names on duplicated pages no longer share a decision id; automatic candidates and owner decisions for the same conflict share one subject, so gate identity no longer changes with fixability.
- `vqs run --mode review --decisions` accepts the ids from a repair-run template (envelope findings are normalized like sealed findings).
- Owner-merged plans keep report-wide `affected_pages` for shared theme/palette ops.
- Windows process and UIA output is forced to UTF-8, so non-ASCII PBIP paths (for example `Přehled.pbip`) attest correctly; the probe now runs from a non-ASCII folder.
- Found by that non-ASCII probe run: Bridge, authoring CLI and Modeling MCP output (UTF-8 from Node) was decoded with the Windows locale code page, so native Save and capture refused genuine sessions in non-ASCII folders. Every text-mode subprocess now pins its encoding, enforced by a source-scan test.
- The Windows probe pins `@microsoft/powerbi-desktop-bridge-cli@1.0.0` (no silent upstream-latest installs).

### Answerable owner decisions, PR gate, review fixes

- **Answerable owner decisions:** every `needs_owner_decision` now has a stable `decision_id` bound to the reviewed source digest, a question and options (pre-compiled typed edits or an `accept` waiver). `vqs decisions template` + `vqs fix/run --decisions answers.json` (MCP `vqs_run decisions=`) apply the owner's choices to the disposable candidate through the normal repair/verify/remeasure path. Stale, unknown or conflicting answers block. Fully waived runs report `accepted_with_waivers`; missing evidence is never waivable. On the committed Contoso report this turns *blocked, no candidate* into a verified candidate with exactly 7 declared PBIR changes and no regressions.
- New owner-only recipe `format.declare_explicit` adds a size to an existing unscoped properties entry where a visual inherits it; the Microsoft metadata gate admits owner-chosen `fontSize`/`textSize` `D` literals typed by the CLI catalog.
- **PR gate:** `vqs gate HEAD --baseline BASE` fails only on newly introduced findings, with SARIF 2.1.0, GitHub annotations, stored baselines and head-bound waivers.
- **Review fixes:** Desktop PID lease released on modeling launch failures; wrong-shaped/`null` PBIR containers block instead of crashing (found by fuzzing every CLI read path); DOCX absolute OPC targets and corrupt parts; corrupt lock files; JSON `Infinity` scale; exactly-one-PBIP for the Corporate region check; physical-file PBIP comparison (Windows launch casing verified on a real Desktop 2.159 runner); iterative DAX/M cycle search for deep chains; least-privilege workflow tokens.
- **Verified on real Power BI Desktop 2.159 (disposable GitHub Windows runner, `windows-desktop-probe.yml`):** native Save witness and strict attestation no longer require the optional `psutil` package (built-in CIM, `vqs.powerbi.os_process`); native capture now requires Desktop to still be clean after capture (observed: `screenshot-all` leaves a saved report clean); freshly opened PBIPs report unsaved changes and correctly block until a witnessed Save.

### Bounded native Corporate Region interaction

- Added exact-PID native Corporate Sales Region UI Automation and fail-closed DAX comparator.
- Verified real Europe / Latin America / Europe round trip on a separately saved disposable Corporate PBIP. All three collapsed ComboBox states and rendered KPI percentages matched independent region DAX, distinct from the other region; source remained unchanged.
- Used TogglePattern on the exact region option followed by ExpandCollapsePattern.Collapse. Invoke or SetValue alone had not committed the selection.
- Packaged the PowerShell adapter inside the wheel; no simulated mouse coordinates, no false G6 auto-approval.
- [Native G2/G4 acceptance](docs/V012_NATIVE_G_ACCEPTANCE.md) and [issue #120](https://github.com/analienx/visual-quality-system/issues/120).

### Next G2/G4 evidence and safe native rebaseline

- Added strict read-only two-native-Save provenance auditing: a material first-Save transition stays blocked, while a *separate* second Desktop session may attest a new exact saved source without relaxing the original guard.
- Added exact-PID Desktop Bridge page-capture source binding, including source and model hashes/mtimes before and after screenshot collection and all native page IDs.
- Added repeatable local-only source/PNG acceptance-subject manifests with explicit distinction between hash-only evidence and native source-bound evidence; all human reviewer and owner G6 fields remain false.
- Independently reproduced Corporate Spend offline-geo source normalization and verified a second strict Save plus 3/3 source-bound native pages. Additional Corporate region G4 actuation and human/owner approval remain outstanding.
- [Reproduction and evidence boundaries](docs/V012_NATIVE_G_ACCEPTANCE.md) | [G6 gate issue #16](https://github.com/analienx/visual-quality-system/issues/16).

## v0.1.1 - agent-first usability (30 October 2026)

- **Clean-install authoring:** distribute the hash-locked Microsoft authoring skill resources inside the wheel; verify the same approved SHA and pinned CLI on preflight. `vqs doctor` now reports the real authoring readiness instead of presence-only success. No validator downgrade or auto-install.
- **One command:** `vqs fix <report.pbip>` uses the existing repair coordinator, resolves the actual report and unique model, generates private run IDs, preserves the source, and prints a decision-ready result. `vqs run --summary` is opt-in; its existing full JSON contract remains default.
- **Agent context:** compact MCP structured output for protocol versions supporting it, with full sealed evidence preserved on disk; keep explicit `pass/fail/blocked`, original preservation and no automatic promotion.
- **Protocol compatibility:** legacy stdio clients remain operational; add 2025 handshake and 2026 stateless discovery/per-request metadata, correct result envelopes, and output schema hints.
- **Theme agent workflow:** `vqs_theme` exposes existing preview/apply/audit through MCP with disposable candidate output required for writes; no additional theme families.
- **Acceptance:** six installed-wheel runner configurations (Ubuntu/Windows, Python 3.11-3.13) and all 14 protected checks passed. Real Contoso PBIP auto-repair, modern/legacy MCP, theme preview/apply/audit, and Microsoft authoring were exercised. Original files remained unchanged. Native Desktop G2/G4/G6 acceptance stays separately gated. [Release evidence](docs/RELEASE_NOTES_v0.1.1.md).


## Versioned production distribution · v0.1.0 (28 October 2026)

The owner authorized publishing a **supported-scope installable distribution**. Its versioned wheel/sdist and SHA-256 checksums are available from the [GitHub v0.1.0 Release](https://github.com/analienx/visual-quality-system/releases/tag/v0.1.0). This is a **local source-review/CLI/MCP product**, not a hosted API or a Power BI tenant rollout. Its production support boundary is source-grounded checks, deterministic triage, supported disposable candidate repair and evidence/agent protocol; advanced native Desktop interactions remain proof-gated engineering preview.

**Important:** public software distribution is **not** independent report-level G2/G4/G6 acceptance. Shape Map country clicking, true Tooltip hover, generalized native repair reload and optional Word/DOCX certification remain outside the supported production scope. See [the full release contract](docs/PRODUCTION_DISTRIBUTION_v0.1.0.md) and [actual reproducible Contoso example](docs/VERIFIED_CONTOSO_SHOWCASE.md). Production publication must not close [#16](https://github.com/analienx/visual-quality-system/issues/16) or [#17](https://github.com/analienx/visual-quality-system/issues/17).


## Public five-page synthetic Contoso reference — 28 October 2026

**Owner-authorized public publication of a fully source-bound fictional Power BI example.** This is an **engineering-preview exhibit**, not a signed production release or software version/tag. The separate private Corporate Spend report, its data, private model/cache and private interaction receipts remain excluded.

- **The artifact is usable.** [Open the full PBIP](examples/contoso-retail-verified/Contoso%20Retail.pbip), including its explicitly fictional model cache, to see populated native visuals without an external data service. All 12 M partitions are internally synthetic; private file paths/credentials are excluded. Both the public PBIR source and strict native-saved ZIP are included because Microsoft Desktop Save drops two schema metadata declarations.
- **The media actually belongs to the report.** Five authentic full Desktop PNGs and five cropped WebP previews are published with individual SHA-256 hashes, crop boxes and source identity: [verified five-page showcase](docs/VERIFIED_CONTOSO_SHOWCASE.md) and [machine-checkable manifest](docs/media/contoso-verified/PROVENANCE.json). CI fails on a changed source, ZIP/model/content mismatch, absent page, missing or changed screenshot, or accidental local settings.
- **The engineering checks are specific.** Genuine saved-source witness, 2024+Europe live four-KPI DAX, **8/8 native Year/Region UIA actions + baseline** and source/model bytes unchanged throughout the interaction test. The last separate automated pixel review found **zero P1/P2 visual observations** on these five images; it is **not** a different authorized human reviewer. Microsoft's authoring CLI validated the normalized project (0 errors / 0 warnings).
- **The established 14-family gallery stays correct.** The existing 28 Light/Dark modes and 56 source-bound real screenshots continue to refer to their own historical Contoso/PBIR candidate hashes. We do **not** swap out the old sample or falsely claim those older images were captured from the new final reference.

### Precise boundaries

This change approves publishing the synthetic **example**, **not** a production release. Shape Map country-specific selection, genuine hidden Tooltip hover and arbitrary third-party Desktop interactions are still outside confirmed G4 scope. A distinct authorized human G2/G4 reviewer and publisher G6 owner approval are not recorded. Issues [#16](https://github.com/analienx/visual-quality-system/issues/16) (core acceptance) and [#17](https://github.com/analienx/visual-quality-system/issues/17) (consumer release) remain open until their actual unmet gate conditions are resolved.

Read the [agent auto-fix guide](docs/AI_AGENT_QUICKSTART.md), [architecture](https://github.com/analienx/visual-quality-system/blob/v0.10.0/docs/AGENT_AUTOFIX_ARCHITECTURE.md), [full public example](docs/VERIFIED_CONTOSO_SHOWCASE.md), and [two-subject acceptance ledger](docs/POWER_BI_CORE_ACCEPTANCE_2026-10-28.md). Word/DOCX quality remains independent.


## Native saved-source provenance — 27 October 2026 (engineering preview)

**Latest evidence and limitations:** [27 October engineering notes](docs/RELEASE_NOTES_2026-10-27.md). Protected PRs [#97](https://github.com/analienx/visual-quality-system/pull/97) and [#98](https://github.com/analienx/visual-quality-system/pull/98) merged with required CI/authoring/R6 checks. Microsoft's native Desktop Save strips two metadata schemas; the new disposable-only auto-fix restores only those fields. A separate exact-PID/UIA Save provenance witness allows an explicitly verified native-save source route without weakening the original default age gate.

On two unrelated disposable Desktop PBIPs, real local `byPath` model/source attestation now has a **positive** witness. Fictional Contoso's source-bound Year/Region DAX and eight native actions plus baseline matched; the unrelated private report's native Region On → Off → On readback matched live region-filtered/unfiltered DAX. These are verified **engineering runs**, not independent G2/G4. Desktop becomes dirty again after supported UI interactions despite unchanged physical source, so strict terminal saved-state attestation correctly blocks until the independent acceptance contract is resolved. There is **no production tag or G6 approval**; [#16](https://github.com/analienx/visual-quality-system/issues/16) stays OPEN.

## P1 Desktop native Year control compatibility — 27 October 2026

- Power BI Desktop 2.159 exposed Year slicer options through `TogglePattern` instead of the older `SelectionItemPattern`. The native Windows adapter now supports both, verifies exact selected state and permits only the intended toggle direction; the Python attestation layer recognizes only `TogglePattern.ToggleOn` for Year selection and `TogglePattern.ToggleOff` for clearing.
- After upgrading Desktop, the real disposable Contoso report passed **9/9 native Year/Region UI Automation steps** with live DAX agreement. Strict loaded-file source attestation remained blocked because the Desktop host continues to report unsaved changes even after clean launch. This patch does **not** authorize G2/G4/G6 certification or a production tag; independent acceptance remains [issue #16](https://github.com/analienx/visual-quality-system/issues/16).

## Agent-led Power BI engineering integration — 26 October 2026

**Current consolidated notes:** [26 October engineering update](docs/RELEASE_NOTES_2026-10-26.md). This is an **engineering preview**, not a production tag or independently approved release.

- **Agent-first auto-fixing / premium onboarding:** [merged PR #85](https://github.com/analienx/visual-quality-system/pull/85) (merge [`c36a7e1`](https://github.com/analienx/visual-quality-system/commit/c36a7e189f232d83fc80e76a8970a8536b3fc3a8)) makes the README an agent-led repair landing page and prominently links the [5-minute MCP/CLI setup](docs/AI_AGENT_QUICKSTART.md) and [component-by-component auto-fix architecture](https://github.com/analienx/visual-quality-system/blob/v0.10.0/docs/AGENT_AUTOFIX_ARCHITECTURE.md). Supported typed source fixes go to isolated candidates with verification, not automatic report overwrites or production promotion.
- **Power BI Desktop source assurance:** [merged PR #83](https://github.com/analienx/visual-quality-system/pull/83) (merge [`48757e5`](https://github.com/analienx/visual-quality-system/commit/48757e570da52f465a2f69b6479c8b230d4a1e77)) adds opt-in, fail-closed exact-PBIP OS/Bridge identity and saved-state verification, including declared local semantic model source checks. A native disposable report with unsaved state was correctly **blocked**, not falsely accepted.
- **Themes:** [PR #81](https://github.com/analienx/visual-quality-system/pull/81) and follow-up documentation [PR #82](https://github.com/analienx/visual-quality-system/pull/82) are merged. 14 Light/Dark families, 28 modes, source-bound authentic gallery and associated static/native default-state checks are in `main`. **Implementation issue [#80](https://github.com/analienx/visual-quality-system/issues/80) is closed**; its outstanding dynamic state and independent release acceptance obligations were consolidated into still-open [#16](https://github.com/analienx/visual-quality-system/issues/16).
- **PBIPDocumenter engineering handoff:** [merged PR #84](https://github.com/analienx/visual-quality-system/pull/84) ([`8aade94`](https://github.com/analienx/visual-quality-system/commit/8aade94a944ec85d2c2aab3f50b79572cf5ac10e)) now ships a version-pinned consumer integration guide, fail-closed CLI/manifest example and installed-package parity tests. Independent source-inventory parity is supported on two unrelated reports; actual consumer migration, native parity and production G6 remain open in [#17](https://github.com/analienx/visual-quality-system/issues/17) and [#16](https://github.com/analienx/visual-quality-system/issues/16).

**Hosted verification:** the merged README/agent-guide PR #85 passed Windows/Linux CI, Microsoft authoring and R6. These results establish supported **engineering checks**, not independent two-PBIP G2/G4 or release-owner G6 acceptance.

## Adaptive themes integrated into main — 26 October 2026

Owner-approved [PR #81](https://github.com/analienx/visual-quality-system/pull/81)
was merged to `main` at [`9770a52`](https://github.com/analienx/visual-quality-system/commit/9770a52f934daf45c72b1081e11b87009f95ea0b).
The 14-family / 28-mode adaptive-theme feature, its exact-source native
Contoso evidence (140 captures, 364/364 pixel/control checks) and the
56-image public gallery are now integrated. The original authoring commit
`6bb62da` remains in Git history for provenance. The full local test suite
passed 1,860 tests (11 skipped), and all PR CI, authoring and R6 jobs passed.

**Release boundary:** this was approval to merge the **feature**, not
independent `powerbi-core` production acceptance. The two unrelated
PBIP G2/G4 scenarios and broader release G6 remain open in
[issue #16](https://github.com/analienx/visual-quality-system/issues/16).
The implementation issue [#80](https://github.com/analienx/visual-quality-system/issues/80)
has since been **closed as completed**; its unverified P3 interaction checks
were explicitly moved to issue #16, **not marked passed**.


## Native gallery verified against current authoring source — 25 October 2026

- **Source:** GitHub authoring commit [6bb62da](https://github.com/analienx/visual-quality-system/commit/6bb62da26d7589dca492571fa5f2ee444e369117) and [workflow run 40224195761](https://github.com/analienx/visual-quality-system/actions/runs/40224195761). All 2,352 downloaded candidate files matched the local candidate set.
- **Pre-capture QVS:** 28/28 approved Light/Dark modes passed with zero categorical-color findings.
- **Native Desktop:** 140/140 genuine five-page captures; **364/364** source-specific pixel checks passed (308 charts, 28 closed dropdowns, 28 line legends). Graphite Red had zero suspect green/teal pixels across its ten pages under the documented screening rule.
- **Publication:** 56 authentic derived WebP previews and 28 palette/control swatches; the provenance file binds source, candidate, model, palette, raw captures and public-image digests.
- **Boundaries:** open flyouts, broad G2/G4 interactions, unrelated PBIPs and explicit owner G6 promotion are **not approved** by this evidence. PR #81 remains draft and unmerged.



**Native line-legend polish:** Fixed implicit black line-series legends on dark theme surfaces by applying the explicit, contrast-checked theme token. New source/visual regressions verify bindings and label-color role stay intact; the exact-source native recapture is documented above.

## Complete approved-theme native gallery — 25 October 2026 (PR #81 draft)

The README now highlights seven curated Power BI theme families instead of
showing the entire long catalog above the product documentation. A dedicated
[14-family Desktop gallery](docs/REAL_THEME_SHOWCASE.md) shows **all 28
Light/Dark variants** with **56 authentic report screenshots** (two
representative pages per mode), backed by **140 private full-page native
captures** from the exact GitHub-generated PBIP candidates. The complete
palette reference includes **28 separate color/control previews**, with
distinct themed dropdown and selection surfaces.

The generic Organic color direction is anchored in cobalt and vivid magenta
with green and sky-blue accents; Sunny retains orange, peach and grey
in its appearance roles. Their categorical data colors were adjusted
for readability separately from lighter brand-inspired control backgrounds.
All 28 modes passed source QVS acceptance *before* capture, followed by
**140 native chart-series pixel checks + 28 dropdown checks**. A single
unexpected Electric Atelier Dark rendering was discarded and recaptured,
rather than lowering the screenshot tolerance. All generated public assets
are hash-bound to source/candidate/model/palette identities.

This is a validated candidate and gallery update; separate G2/G4 interactive
review and G6 merge approval remain outstanding.

## Native category-pixel acceptance correction, 25 October 2026 (PR #81, unmerged)

A second native screenshot review found two genuine quality-control gaps:
the gross-margin target chart rendered *Electronics* and *Sports &
Outdoors* in exactly the same below-target red, and the 40/9
multi-category separation allowed near-duplicates in the seven-category
charts. The new QVS HIGH finding `color.category_conditional_shared_status`
prohibits the wildcard conditional bar fill from silently passing as
categorical identity. The 4–7-category screening bounds are now
CIELAB ΔE76 >=45 and approximate color-vision distance >=15,
while 2–3 categories retain >=50 and >=19.

Contoso target bars now encode three distinct categories while preserving
the 35% reference line, GM values and DAX. The former cumulative regional
waterfall has been explicitly changed to a color-distinct regional
variance **column comparison** (same variance DAX and grouping; no implicit
waterfall total). Graphite Red remains green-free. All 28 candidate
modes passed the updated QVS hard gate **before** Desktop capture.

The corrected subtitle and native screen acceptance gate were published
in source commit `587eda95c46770bdffd0c20992506c8bfbb94426`. After native model refresh, 50 real
Power BI Desktop screenshots were independently verified with 100
category/series chart-region pixel checks across the ten featured modes.
Thirty WebP previews and eighteen color swatches were regenerated and
verified by SHA-256 at exactly that source revision.
This is a draft engineering candidate, **not a production G2/G4/G6 signoff**.

**Deep-dive region single-color source flaw:** Replaced the three identical default-orange regional sales bars with uniquely scoped native colors. QVS now fails source validation on categorical bar/column visuals missing per-category assignments altogether. Expanded per-mode native evidence to all five pages: 11 chart regions × 28 modes, plus actual dropdown and legend colors (364 pixel checks). Any incomplete/blank native screenshot is quarantined and re-captured; an exit code alone is not visual acceptance.

## Unreleased candidate — 2026-10-24 (draft PR #81; NOT on main)

**Adaptive Power BI report themes:** 14 newly approved palette families in paired
Light and Dark modes (28 new variants), additive to four unchanged legacy
presets. Bounded `vqs theme inspect/preview/apply/audit` safely generates
new PBIP candidates without altering source reports, semantic bindings or
business meaning. Native Desktop review identified and corrected two
appearance defects: a hardcoded unscoped chart wildcard fill and low-contrast
automatic legend/subtitle text. The existing supported chart and numeric
gradient handling, source/model invariance checks and rollback remain intact.

**Verifiable public showcase:** 50 actual populated Desktop page captures
from ten featured Sunny, Organic, Graphite Red, Indigo Ember, and Petrol & Gold Light/Dark candidates,
with 30 cropped WebP previews published in the
[real gallery](docs/REAL_THEME_SHOWCASE.md). The other 9 families appear as
18 original token-color swatches in the
[approved library](docs/APPROVED_THEME_LIBRARY.md)—not claimed as native
report screenshots. Hashes, candidate/model/source identity and exact
rendering commit are recorded in the
[public gallery manifest](docs/images/adaptive-showcase/PROVENANCE.json).
The homepage and [documentation landing page](docs/README.md) were simplified
for first-time users and independent reviewers.

**24 October categorical readability correction:** a visual review exposed
weak separation across many bar/line series. Removed an erroneous test that
*required Graphite Red to remain nearly monochromatic*; re-optimized all
28 categorical eight-color sets, preserving each first accent and numeric/
business encodings. Added tested CIELAB and approximate color-vision
simulations (Machado matrices applied in linear-light RGB), required
new-preset load-time validation, and two read-only
`vqs premium` source-risk findings. Native full-page captures for all ten
showcased Light/Dark modes, plus the three-page public gallery per mode and
the other 18 palette swatches, have been **regenerated from the GitHub-hosted
`dddae21` artifacts**, with new SHA-256 provenance.

**Quality boundary:** full GitHub CI, Microsoft
authoring validation and source audit were green during preparation.
GitHub CI checks and independent visual/interaction G2/G4 review remain
separate from production signoff. Draft PR #81 **must not merge** without
the separate owner G6 approval. [Theme release-candidate record](docs/RELEASE_NOTES_THEME_2026-10-24.md).

**25 October category-level QA correction:** Existing theme-wide color
separation missed the real Electronics/Sports & Outdoors pair and a flat
Retail/Online wildcard. QVS premium now resolves PBIR scoped category names
and active ThemeDataColor assignments, emits HIGH severity findings
`color.category_series_collision` and
`color.category_wildcard_shared_fill`, and records exact RGB/distance/page/
visual evidence. The 28-mode Microsoft authoring job and its separately
invocable pre-capture gate require **zero** such findings before publishing
a screenshot-ready candidate. Rebalanced all 28 category ramps while
retaining the Organic blue/pink/green/sky-blue and Sunny orange/grey
visual vocabularies. Source-bound `dddae21` candidates passed
28/28 with zero category collisions before real Desktop recapture.
The published 5-family gallery now contains 50 native page captures,
30 downscaled public screenshots and 18 swatches.

## Unreleased — 2026-10-21 (main branch; Power BI engineering preview, no GitHub Release)

> This is an **engineering integration**, not a production release or an independently accepted Power BI product. See the [21 October Power BI engineering evidence and release-candidate notes](docs/RELEASE_NOTES_2026-10-21.md).

### Power BI core — published on `main` (acceptance independent)

- **Mixed-size native PBIR pages:** support distinct per-page canvas dimensions (including tooltip pages) during capture and review-bundle verification without assuming a single pixel-to-PBIR transform. Exact per-page source identity is mandatory; unverifiable geometry remains `blocked`. After Windows was unlocked, `vqs capture --live-data` succeeded for **all three** pages of a real converted Microsoft Corporate Spend PBIP and **all five** pages of Contoso Retail, with individually hash-verified, re-verified private bundles. Source/model evidence and limited native interactions are present; **pixel-coordinate calibration and independent release acceptance remain blocked**. See the associated capture PR and issue #16.

### Integrated in `main`

- **PR #63 (merged):** Power BI becomes VQS's primary product and independently gated `powerbi-core` acceptance scope. Optional Word/DOCX has its own `word-docx` gate; historical `combined` records still work.
- **PR #64 (merged; `f24660c`):** native Power BI Desktop QA and scoped assurance, including full-page rendered checks, source/model interaction traces, .NET UI Automation for supported controls, and constrained composition repair in disposable candidates.
- **PR #66 merged:** newcomer-first README, GitHub/Windows execution guidance, Power BI-first architecture. **PR #67 merged:** portable Windows symlink negative control. **PR #68 merged:** bubble-map-only label policy; no false Shape Map warning.
- **PR #69 merged:** source-hashed owner-authored premium design preflight, top-three measured advice, and advisory `assurance` integration.
- **PR #70 merged:** page-specific source-bound capture dimensions for mixed report/Tooltip sizes; missing viewport calibration stays blocked.
- **PR #71 merged:** exact doubled-DPI (six-row/12px) Desktop dotted-border detection plus independent sidebar proof; all five real Contoso pages captured and losslessly cropped as **verified report-only canvases** while unknown universal geometry remains blocked.
- **README showcase reproducibility:** committed the exact five-page Contoso Retail PBIP and 12-table, self-generating synthetic TMDL semantic model behind all five public screenshots. A fresh Power BI Desktop open and refresh reproduced real KPIs and the Shape Map without a published ABF cache. New CI regression guards page identities, source and model SHA-256, and all published image digests.
- **21 October live validation:** two unrelated PBIPs, **8/8 native pages**, genuine populated Modeling MCP probes, **9 Contoso Year/Region events** and Corporate **Europe→Latin America→Europe** interaction with pixel-identical screenshot restoration. No private business evidence uploaded. [See the actual engineering run](docs/RELEASE_NOTES_2026-10-21.md).
- **Not approved for production:** two unrelated PBIP engineering subjects now exist; independent G2 visual review, reliable per-visual pixel calibration, country-map/G4 scope, and trusted G6 reviewer/owner release authority remain blocked.

### Pending independent acceptance / not tagged for release

- **Premium P19 (#65):** the historical local candidate `8a31cde` was not recoverable and is not a remote GitHub commit. A smaller, separately reviewed implementation now adds `vqs premium` with source-bound design intent, focused geometric/explicit-style diagnostics, top-three advice, and advisory integration in `vqs assurance`. The current merged functionality is [PR #69](https://github.com/analienx/visual-quality-system/pull/69) with green hosted checks—not the missing historical commit. The separate optional three-perspective model critique is **not shipped**; existing opt-in screenshot review remains available. No G2/G4/G6 approval is implied.
- **Word/DOCX native work:** draft branch/PR sequence (including #62); still independently gated. No Word/DOCX tagged release.
- **Fabric/web adapter:** deferred (#18).

### Historical development notes

The entries below are preserved as **point-in-time candidate-branch records**. Their `Unreleased` headings and “not merged” labels reflect the status when authored; they are **not current `main` status**. Check the merged PRs and the engineering release note above for current integration truth.

---

## Unreleased (work/wp02-integration-r2 — R6 E01-E08, draft PR #31, NOT merged)

- R6 trust remediation for issue #22 on the integration candidate
  branch (draft PR #31, unmerged; no work package verified):
  - E01 scoped projection identity: one binding per projection
    keyed by page/visual/role/projection; missing `queryRef`
    blocks as `query_ref_missing` + `actual_unknown`.
  - E02 gate-specific producer capability: `vqs.check/1` observes
    G0 only; `run_check` strips caller seal keys, seals the actual
    observation, and binds its own envelope.
  - E03 suite binding for G6 via canonical suite digest.
  - E04 reviewer/editor/promotion split: review binds both run
    ids; promotion has no registered authorities and blocks.
  - E05/E06 verified review authority: whole-source completeness
    needs a verified transport or live report inventory; static
    adjudication never passes (`image_review_required` ceiling).
  - E07 Microsoft-guided authoring: new `vqs/powerbi/author` port
    (auto/microsoft/direct); pbir-cli/BPA legs removed from
    doctor, probes, and `pbip_acceptance.py`; repair seals
    `authoring.json`.
  - E08 truthful public surface: `docs/JOURNEY.md` (oracle-tested
    installed-command walk), ADR 0001, README/CLI/USER_GUIDE/
    ARCHITECTURE status corrections.
- P1-U7 typography declaration rule: `format_declaration_consistency`
  proves effective values (explicit declarations prove themselves;
  inherited readings may carry a render-adapter-proved `effective`).
  Proven-different fails; mixed explicit/inherited with an unknown
  effective value is unknown (`needs_render_evidence`), never a
  visual-quality fail; all-default passes; proved-equal passes with a
  hygiene-only notice kept separate from the verdict. Narrow typed
  `format.unset_override` (preferred when safe) and `format.set_explicit`
  ops bind, apply, verify, and synthesize only with a proved effective
  value plus named provenance; unproven bindings need the owner.
  Tests `tests/test_u7_typography.py`; `scripts/smoke.py` honest
  blocked (rule unknown on the mixed mini_report fixture, not fail).
- P1 items 32-37 install/version hygiene and authoring correction:
  new `vqs --version` and `python -m vqs` (`vqs/__main__.py`); `vqs
  doctor` reports an `installation` check (package version,
  import/package root, engine/tool schemas, git SHA when
  discoverable) that flags stale editable installs without ever
  modifying them; the Microsoft authoring identity is recorded as
  the `powerbi-report-author` executable from
  `@microsoft/powerbi-report-authoring-cli` in probe/validate
  records, doctor, and docs; the legacy `--skip-pbir` alias is
  removed (no pbir.tools hook remains). Tests
  `tests/test_p1_install.py` plus `tests/test_doctor.py` updates.
- P1 items 30-31 live answer regression: the coordinator baseline now
  persists the query/scope/result evidence per DAX question, so the
  `answer_regression` stage re-asks the identical scoped query against
  the candidate (previously the rebuild lost DAX/scope and could only
  block); non-empty filters/period stay fail-closed with the exact
  blocker. Tests `tests/test_p1_answer_regression.py`.
- Oracles `tests/test_r6_e01_bindings.py` … `tests/test_r6_e08_journey.py`
  (two-project journey included); hosted lanes
  `.github/workflows/authoring.yml` (real-CLI probe) and
  `.github/workflows/r6-oracles.yml` (per-oracle counts).
- No ledger, issue, or PR state advances here: independent Codex
  acceptance review stays pending.

## Unreleased (agent-first review candidates — NOT merged)

- Six draft PRs with green hosted CI (3.11/3.12/3.13) await Codex
  review; none is merged and no work package is verified:
  WP-00 baseline audit (#24 @ `e684078`), trust remediation #22 /
  WP-01 contracts slice (#25 @ `34a768f`), unified PBIR/TMDL facts
  (#26 @ `2e26fa1`), shared CLI/MCP engine (#27 @ `a8fe7c9`),
  runtime/data interfaces (#28 @ `f2dc7af`), visual candidate
  repair + answer preservation (#29 @ `d1f1c4d`).
- Ledger carries draft-PR evidence pointers; workflow states stay
  `planned`/`active` per the DAG prerequisite gate.
- New `docs/TEMPLATE_AUTHORING_CONTRACT.md` defines the post-repair
  authoring milestone (contract only, no implementation).

## Unreleased (work/vqs-hardening-insights)

- `vqs measure` now records a per-page insight inventory (visual,
  title, bound measures/dimensions/roles) and runs three new checks:
  `insight.no_duplicate_grain` (same/contained insight twice on one
  page fails), `chart.decomposition_tree_dimensions` (Analyze plus at
  least two distinct ExplainBy dimensions), and
  `chart.map_location_binding` (map needs a location column; TMDL data
  category proves or withholds the geographic verdict).
- Honest-facts hardening: per-page palette assignments omitted until
  explicit per-visual series colors are measurable; contrast pairs each
  page's text with its own background; unit classification proves only
  percent (`%`) and carries other formats verbatim; cohort nulls cover
  only visuals declaring the owner object; cycle gate is case-insensitive,
  reports self-loops and string/prefix-safe M edges, and counts tables.
- Capture/bundle/evidence hardening: quoted shell fallback, bridge
  payload shape guards, save-state and source-staleness checks,
  traversal-safe render names, pack/unpack rollback, header/inventory
  cross-checks, tamper re-verification.

## Unreleased (work/xpage-layout-maps)

- New rules: `insight.no_cross_page_duplicate_grain` (one breakdown
  must not repeat on another page; bare cards exempt as the summary
  pattern), `layout.no_visual_overlap`, `layout.visuals_within_page`,
  and `chart.map_location_labels` (bubble maps must show category
  labels unless a heatMap layer carries the encoding).
- `vqs measure` inventories geometry, page bounds, label configuration,
  and a per-visual `customized` flag; `pbip_acceptance.py` reports a
  `pbir bpa` summary section (titles/sizing/alt-text stay BPA's lane).
- Shared grain validation core between the two duplication rules.

## Unreleased (work/topclass-repo)

- Top-class repo front door: rewritten README (badges, quickstart,
  transcript, architecture diagram), repo description/topics.
- `vqs capture`: Bridge screenshots bound to exact PID/path/source
  with `capture-manifest.json`; honest blocked reasons.
- `vqs bundle pack/verify/unpack`: portable review evidence for
  cross-machine/agent handoff with re-hash verification.
- `request-review` templates stamp `image_source_sha256` per page so
  adjudication checks real binding instead of false-failing.
- Hygiene: `docs/USER_GUIDE.md`, `CONTRIBUTING.md`, this changelog,
  CI workflow, `examples/quickstart.py`, `scripts/smoke.py`,
  versioned `.agents/skills/vqs/` skill.

## 2026-09-26 — No-cycles gate and acceptance runner (`ecdcdfd`)

- `vqs/powerbi/cycles.py` + `vqs cycles`: static DAX/M/`let`
  acyclicity gate with synthetic TMDL fixtures. Contoso: 55 objects,
  17 queries, zero cycles, matching the live-engine verdict.
- `scripts/pbip_acceptance.py`: `vqs measure` plus optional
  `pbir validate --all` in one JSON verdict.

## 2026-09-26 — WP-19 measurement adapter (`b3bed75`)

- `vqs/powerbi/measure.py` + `vqs measure`: text contrast, palette
  assignments, format-declaration cohorts with explicit default
  nulls, metric units, sorted model bindings.
- `vqs doctor`: capability reporter (always exit 0, installs nothing).
- Ledger/tests/STATUS to the honest 14-package truth (WP-19 active,
  independently verified stays 0).
- Recorded Power BI tool-interface decision: Modeling MCP primary,
  Bridge for Desktop, direct PBIR facts, pbir-cli optional DLL-free,
  ADOMD none.
- Contoso parity: 4 sections, 63 cohorts, 59 units, 25 bindings.

## 2026-09-26 — DES-06 format consistency (`abadf14`)

- `typography.format_declaration_consistency` rule: declaration-only
  cross-visual consistency cohorts.

## Earlier

- Offline VQS core: pipeline, CLI (`inventory`, `request-review`,
  `status`, `check`, `validate-plan`, `adjudicate-bundle`),
  acceptance core, ledger DAG validator, TMDL parsing with quoted
  identifiers.


**25 October native chart clarity completion:** Seven categorical Contoso visuals
now use native per-category PBIR scope selectors referencing theme series
colors; these are category identity encodings rather than numerical ramps.
The genuine country Shape Map remains a quantitative FillRule example.
Graphite Red's positive bar and waterfall increase use theme-aware blue
rather than green, with predicates, thresholds, measure bindings and negative
red unchanged. The label now explains business value without naming a color.
The public gallery adds Indigo Ember and Petrol & Gold to the original
three-feature family comparison, for 50 total private native page captures
and 30 public screenshot derivatives from the new exact-head candidate revision.