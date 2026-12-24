# VQS v0.12.0: what will readers misunderstand?

A Power BI report can be correct and still mislead: a page shows only 2014 and nobody is told, or a title says "by Region" and the bars are age groups. This version finds such things, in ordinary `.pbix` files, and helps any AI find the rest.

## What is new

- **`vqs check REPORT`** lists what readers may misunderstand, worst first, with the places and the fix. Nine rules, no AI. (The old `check`, removed in v0.11.0, did something else.)
- **`vqs check REPORT --ask`** prints a question for any AI assistant with a short sheet of the report: what every page shows, how each visual is made, what is filtered out of sight, choices already made in slicers, labels that hide another field, and the formulas of a project. Agents get the same through the MCP tool `vqs_check`.
- **VQS in the browser:** choose a `.pbix`, read the findings, copy the question for your AI assistant, pick a look and download a new `.pbix`. Nothing to install, nothing is uploaded.
- **`.pbix` files** work in `restyle`, `fleet`, `learn`, `check`, `gate`, `look` and `xray`. A new `.pbix` is written, with the data model copied byte for byte. `set` and `theme` still need a project.
- `vqs look` says so when Power BI Desktop waits at its sign-in window.

## Is a simple prompt not enough?

Often it is, so we measured it. "What would the people who read this report misunderstand?", asked with the whole `.pbix` and tools, against the same question with only the VQS sheet. Claude Sonnet and Claude Haiku, effort high, Microsoft's public samples. Two samples held nine known problems, eight of them named before the runs.

| | Known problems found | Cost per report | Time |
|---|---|---|---|
| VQS rules only | 4 of 9 (3 before this test improved them) | nothing | 1 to 2 s |
| Prompt with the whole file, Sonnet | 9 and 8 of 9 | $0.41 to $1.34 | 1.5 to 6 min |
| Prompt with the VQS sheet, Sonnet | 9 of 9, twice | $0.05 to $0.18 | 0.5 to 1 min |
| Prompt with the VQS sheet, Haiku | 9 of 9, twice | under $0.01 | about 1 min |

**What this does not show.** The sheet was written by the person who planted the problems, so 9 of 9 flatters it. On samples that were not prepared, the sheet led to sharp findings too, but the model with the whole file went deeper: it installed a reader for the data model, recalculated the numbers and saw, for example, that a "monthly" variance was a running total. If a report matters that much, let an agent do that as well, or save the report as a project so that the sheet includes the formulas.

## Checked

- `check` and the sheet ran on 241 public reports in 11 seconds without a crash. 9 reports were incomplete and were refused.
- Microsoft's eight `.pbix` samples, light and dark, pass `vqs gate --style-only`. Two of the results, one of them made by the web page, were opened in Power BI Desktop with their data.
- The web page was used in Chrome and Edge, also with a 700 MB file (about a minute).

## Limits

- VQS reads how a report is set up, not its numbers. Silence is not proof that a report is clear.
- A `.pbix` must have been saved by a current Power BI Desktop. Its formulas cannot be read. Microsoft does not document changing a `.pbix` outside Power BI: keep the original.
- Microsoft's validator does not run in the browser. The command line runs it.
- An AI answer can be wrong. It is a list to check, not a verdict.
- Only the author reviewed this version, and the owner accepted that. No independent person has verified it.
