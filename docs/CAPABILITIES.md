# What VQS can and cannot do

| You get | How far it goes |
|---|---|
| **A new look for a whole report** (`restyle`, `fleet`) | Brand colours, 18 palettes, dark mode, or the look of another report. Always a copy. Text stays readable on its background, and red, amber, green and colour scales keep their meaning. |
| **What readers may misunderstand** (`check`) | Charts that repeat one number because two tables are not connected, hidden filters nobody is told about, titles that name another field, sums of IDs or percentages, cut bar axes, charts that show only the top few, unmentioned logarithmic axes, missing or repeated titles, database names. Reads the set-up, not the numbers. `--ask` adds a sheet from which any AI finds far more. |
| **Where a number comes from** (`check --about`) | Filters, slicers, complete formulas, functions, tables, relationships and security roles behind a number, a visual or a page. Shows how it is made, not whether the figure is right. Needs a project or a template for the formulas. |
| **A check of any change** (`gate`) | Finds new problems, unreadable text, lost warning colours, reversed or flattened colour scales, and changed fields, filters or visuals. Names each changed formula and where readers see it. It does not matter who made the change. |
| **Pictures before and after** (`look`) | Only the pages a change can reach, with the visuals that look different. Windows with Power BI Desktop only. Reports Desktop visual errors (`visual_errors`) via Windows UI Automation and names visuals that went almost empty; does not judge layout taste or numbers. |
| **Overview and exact edits** (`xray`, `set`) | Differences between pages in one short text; edits with proof and undo. On well-made reports there is little to fix automatically. |

## Tested on

Microsoft's eight public 2026 sample reports, light and dark, every visible page next to the original in Power BI Desktop. 13 more Microsoft reports in the files only.

6 public reports (19 pages) from GitHub, light and dark, next to the original in Power BI Desktop.

260 public reports in the files only, with `v0.15.0` and `v0.16.0` (`25254fd`, `520/520` SHA-256 stamped receipts, `0` regressions): restyled in dark and light, checked with `gate --style-only` and read by `check`. [Results, 3-arm AI comparison, and what they do not show](TEST_RESULTS.md) · [v0.16.0 release notes](RELEASE_NOTES_v0.16.0.md).

The `.pbix` route: Microsoft's eight samples, light and dark; two of the results were opened in Power BI Desktop, with data. The web page was used in Chrome and Edge.

## Limits

- **VQS reads files.** It does not see how Power BI draws them, and it knows nothing about your data. Look at the pages before you use a copy.
- Colours that a measure returns cannot be adapted. When light becomes dark or the reverse, those visuals are listed.
- The search box of an image or list slicer stays white in dark mode; Power BI has no setting for its colour.
- Numbers of bars, columns and lines are judged only where the report fixes their place (or in single-series stacked bars) and the bars have one colour. Labels in treemaps are not judged. Desktop visual error detection requires Windows UI Automation on a live Power BI Desktop window (`vqs look`). Azure Maps, drillthrough pages and tooltip pages were not rendered in the tests.
- "Darker" and "lighter" in the page text are understood in English only.
- VQS does not judge taste, does not move visuals, does not touch the model and does not approve reports.
- A `.pbix` must have been saved by a current Power BI Desktop. Older ones are refused with the way out; encrypted ones cannot be read. Microsoft does not document changing a `.pbix` outside Power BI, so VQS always writes a new file: keep the original.
- Microsoft's validator does not run in the web page. The command line runs it.
- `check` knows nothing about your data and understands "by X" titles in English only.
