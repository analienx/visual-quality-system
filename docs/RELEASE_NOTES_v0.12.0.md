# VQS v0.12.0: what will readers misunderstand?

A Power BI report can be correct and still mislead: a page shows only 2014 and nobody is told, or a title says "by Region" and the bars are age groups. This version finds such things, in ordinary `.pbix` files, and helps any AI find the rest.

## What is new

- **`vqs check REPORT`** lists what readers may misunderstand, worst first, with the places and the fix. Fourteen rules, no AI. (The old `check`, removed in v0.11.0, did something else.)
- **`vqs check REPORT --ask`** prints a question for any AI assistant with a short sheet of the report: what every page shows, how each visual is made, what is filtered out of sight, choices already made in slicers, labels that hide another field, and the formulas of a project. Agents get the same through the MCP tool `vqs_check`.
- **VQS in the browser:** choose a `.pbix`, read the findings, copy the question for your AI assistant, pick a look and download a new `.pbix`. Nothing to install, nothing is uploaded.
- **`.pbix` files** work in `restyle`, `fleet`, `learn`, `check`, `gate`, `look` and `xray`. A new `.pbix` is written, with the data model copied byte for byte. `set` and `theme` still need a project.
- `vqs look` says so when Power BI Desktop waits at its sign-in window.

## Is a simple prompt not enough?

Often it is, so we measured it: "What would the people who read this report misunderstand?", asked with the whole `.pbix` and tools, and asked with only the VQS sheet. Claude Sonnet and Claude Haiku, effort high, two runs for each line and report. Two of Microsoft's public samples held nine known problems: one that was there already and seven we planted, all written down before the runs, and a wrong axis label we noticed while preparing. Two more items on that list turned out to be our own mistakes and were dropped.

| | Known problems found | Cost per report | Time |
|---|---|---|---|
| VQS rules only | 4 of 9 (3 before this test improved them) | nothing | 1 to 2 s |
| Whole file, Sonnet | 9 and 8 of 9 | $0.41 to $1.07 | 1.5 to 6 min |
| Whole file and the rule findings, Sonnet | 9 of 9, twice | $0.35 to $0.83 | 1.5 to 2.5 min |
| VQS sheet only, Sonnet | 9 of 9, twice | $0.11 to $0.21 | about 1 min |
| VQS sheet only, Haiku | 9 of 9, twice | about $0.01 | 1 to 2 min |

**What this does not show.** The sheet was written by the person who planted the problems, and it was improved after the first runs, so 9 of 9 flatters it. On three samples that were not prepared, the sheet led to sharp findings, but the model with the whole file went deeper ($0.92 to $1.34, 5 to 7 minutes): it installed a reader for the data model and recalculated the numbers. Only that way did it see that a "monthly" variance was a running total, or that a sales "channel" was made up from the product type. If a report matters that much, let an agent do that as well.

So: with a capable agent and a dollar per report, a simple prompt is enough. The sheet is for a quick reading, for many reports, for people who only have a chat window, and for small models. The rules are for pipelines, where the answer must be the same every time.

## Where the rules come from

We tried about twenty-five ideas on public reports and read what they flagged. To keep the test fair, the reports were split by project first: rules were written on 126 reports, then run on 115 others that had not been looked at for these rules.

Kept: five new rules, and slicers that are set but hidden from every reader.

| New rule | Real on reading, reports used for writing | Real on reading, reports held back |
|---|---|---|
| A chart leaves something out and does not say so | 3 of 7 | 5 of 7 |
| Only the top few, not said | 4 of 4 | 1 of 1 |
| Logarithmic axis, not said | 1 of 1 | 1 of 1 |
| Weekdays or months not in calendar order | 1 of 1 | no case |
| Slices or bars made of averages | 1 of 2 | no case |
| A slicer that is set but hidden | 1 of 3 | 1 of 1 |

The first rule and the last two were tightened after reading, to remove false alarms such as subtotal rows and slicers behind a button. For the first rule, three of the five real reports held back come from one project. These are small numbers and one reader's judgement.

Dropped, because they were wrong too often or could not be proven: a goal calculated from its own results, an axis labelled as an amount that shows a rate, a line sorted by size, one label for two measures, running totals, hidden filters that keep only some values in a single chart, and more. An AI with the sheet found the first three in our test.

## Checked

- `check` and the sheet ran on 241 public reports in seconds without a crash. 9 reports were incomplete and were refused.
- Microsoft's eight `.pbix` samples, light and dark, pass `vqs gate --style-only`. Two of the results, one of them made by the web page, were opened in Power BI Desktop with their data.
- The web page was used in Chrome and Edge, also with a 700 MB file (about a minute).

## Limits

- VQS reads how a report is set up, not its numbers. Silence is not proof that a report is clear.
- A `.pbix` must have been saved by a current Power BI Desktop. Its formulas can be read only when someone left a model script (TMDL view) in it, and those may be out of date. Microsoft does not document changing a `.pbix` outside Power BI: keep the original.
- Microsoft's validator does not run in the browser. The command line runs it.
- An AI answer can be wrong. It is a list to check, not a verdict.
- Only the author reviewed this version, and the owner accepted that. No independent person has verified it.
