# VQS v0.14.0: where does this number come from, and what did my change do?

Two new abilities for commands you already have. There is no new command.

## What is new

- **`vqs check REPORT --about "NAME"`** shows where a number comes from: every page and visual that shows it, also inside another formula, the filters and slicers there and which slicers cannot change it, the complete formulas, tables, relationships and the security roles that reach it. In the MCP tool `vqs_check`, pass `about`.
- **`vqs gate` names the formulas that changed**, before and after, and where readers see them. It also notes changed words, and `--style-only` fails on them.
- **`vqs look --baseline` takes fewer pictures:** after a formula change only of the pages that can show it, and it names the visuals that look different. If VQS cannot follow a change, it takes every page and says why.

## Fixed, also wrong in v0.13.0

- Three quotation marks in a row (`"""`) in a formula hid the formulas after it: 161 formulas in 9 of 214 public reports.
- A text over several lines that looked like a comment or a setting was cut short.
- Settings of a column or measure were read as part of its formula.
- `vqs gate --style-only` passed a copy with a changed formula kept in the report itself (`reportExtensions.json`).
- A formula that writes a name in other upper or lower case than the model was not followed.
- The order of pages missing from `pages.json` changed from run to run.

The [changelog](../CHANGELOG.md) lists every fix.

## Measured on public reports, without AI

| Check | Result |
|---|---|
| `--about`, 965 numbers drawn by chance: incomplete answers of the first, unreleased version | 132 |
| This version, two draws of 964 numbers: visuals or formulas missing | 0 |
| The same draws: rules of security roles missing | 0 |
| The 13 rules of `vqs check` on 263 reports | same rules and counts as v0.13.0 |

The second and third rows compare with a simple search of the files written by the same author. It does not count a KPI's goal and status as part of its measure.

## Limits

- It shows how a number is made, not whether the figure is right.
- A `.pbix` keeps its formulas closed, so there only filters and fields appear. A `.pbit` or a project shows everything.
- Names are matched in the text of formulas, so an answer can list too much.
- Data sources are named by kind only. Formulas are printed as written, and so are the row filters of security roles and queries, except texts that look like an address, a path or an e-mail. What is printed may still contain private values.
- `vqs gate` shows a measure's format string and KPI after its formula.
- No savings are claimed: the tests with an AI agent were few and small.
- The author (Claude) wrote and tested this version. Independent reviews supplied by the owner found 12 and then 4 problems in earlier drafts. All were fixed, and a further review of the final code (commit `d3d68dd`) reports them fixed. The version and notes change made after it was not reviewed.
