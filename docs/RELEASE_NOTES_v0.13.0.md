# VQS v0.13.0: templates, and the formulas behind the words

We ran every command on 22 large, recent public reports (up to 28 pages and 1,200 visuals), fixed what went wrong and added what helped most.

## What is new

- **Templates (`.pbit`)** work like `.pbix` files in all commands except `look`, and in the [browser](https://analienx.github.io/visual-quality-system/). A template holds no data, but its formulas are readable. If you have a `.pbix`, use File > Export > Power BI template to let VQS and an AI read the formulas. A template keeps its queries and server names, so treat it as confidential; VQS never prints those.
- **`vqs check --ask` says where words and colours come from.** It names the formulas that write titles, texts and small card figures or colour the data, and shows them. A long formula shows its end, where its result is. Formulas of projects with an older `model.bim` are readable now too.
- **`vqs restyle` names formulas with fixed colours**, once each, with their pages. That includes pictures drawn by formulas (SVG, HTML), which kept their old colours without a word before.

## Fixed

- `vqs check` no longer calls a hidden setting, such as a target of 95%, "part of the data". `--ask` still shows it. A subtitle such as "Top 10 states" now counts as telling the reader.
- When a page says "darker = higher", shaded table cells keep that direction in dark mode, and the highest value stays visible.
- Bars that shared one colour still share one after a restyle.

| Measured on public reports | v0.12.1 | v0.13.0 |
|---|---|---|
| Restyles that `vqs gate` accepts | 40 of 44 | 43 of 44 |
| Longest `restyle` output | 36,619 characters | 2,727 |
| Reports whose formulas VQS cannot read (of 263) | 52 | 27 |

## Limits

- The text for an AI grew by 28% in total. The browser and the MCP tool cut it at 60,000 characters, which now happens for 17 of 263 reports instead of 9. `vqs check REPORT --ask` always prints all of it.
- No savings are claimed: reviews by a small model cost less for one report, more for another and the same for a third, with one run each.
- On a dark page, "darker = higher" makes the lowest values the brightest. "Lighter = higher" would suit a dark page better.
- The 22 reports were not opened in Power BI Desktop. One page of our made-up example was.
- Only the author reviewed this version, and the owner accepted that. No independent person has verified it.
