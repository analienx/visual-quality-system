# Tested on 260 reports: where VQS clearly helps, and where it does not

Measured in December 2026 on public Power BI reports from GitHub and Microsoft: 220 from GitHub projects, 21 from Microsoft and 19 large ones. The reports belong to other people, so only totals are shown here, no names or pictures. The restyle and check numbers below are updated for **`v0.16.0` (`25254fd`)** alongside `v0.15.0` baselines; the earlier Haiku/Sonnet studies ran on versions shortly before `v0.15.0`, and the 3-arm `muse-ember-1.1` AI review comparison ran directly on `v0.15.0` (`79f92ad`) and `v0.16.0` (`25254fd`).

## Clear benefit

| Use case | Without VQS | With VQS | Measured on |
|---|---|---|---|
| **Company colours for many reports**, without AI | Only the theme switched, as in Power BI's own menu: 20 of 237 reports become harder to read | **None of 237** (and 2 of 96 unseen on first run, 0 after fixes) | 237 + 96 public reports |
| **Dark mode for many reports**, without AI | Only the theme switched: 99 of 237 come out clean, 109 become harder to read | **`232` of `237` clean** (`226` in `v0.15.0`), none harder to read (and **94 of 96** unseen in `v0.15.0`, none harder) | the same reports |
| **AI report review on a capable model** (`muse-ember-1.1 xhigh`) | No VQS (`control`): `106` serious real problems, `33/197` (`16.8%`) wrong claims, `432` calls | **`v0.16.0`:** **`129` serious real** (+21.7%), **`10/188` (`5.3%`) wrong** (3.1x fewer), `11` wins / `3` losses / `6` ties (`p = 0.0574`), **`319` calls** (−26.2%) | 20 public reports (reused from `v0.15.0`, blind Gemini judges; see [3-arm comparison](RELEASE_NOTES_v0.16.0.md#2-ai-review-benchmark-control-vs-v0150-vs-v0160)) |
| **Edits by a small AI model in a report with a hidden fault** (Haiku) | 12 of 24 right, or the person was told | **24 of 24**, for 2.0 instead of 1.1 cents | 8 public reports, 3 runs each |

A hidden fault is, for example, a chart that shows the same number in every bar because two tables are not connected. `vqs check` finds one that makes a number or title misleading in 12 of 250 public reports, about 1 in 20.

## Promising, not proven

These missed the target we had set before the test, or are too small to rely on.

| Use case | Without VQS | With VQS | Why it is not proven |
|---|---|---|---|
| Dark mode by a stronger AI model (Sonnet) | 2 of 8 reports pass; 1 of 3 usable in Power BI | 7 of 8 pass; 3 of 3 usable; same cost, a minute slower | A second try after fixes on the same reports (the first gave 5 of 8), and one report got worse |
| Dark mode by a small AI model (Haiku) | 0 of 3 usable in Power BI, 12.5 cents | 3 of 3 usable, 5 cents | Only 3 reports opened. The file check, 3 of 8 against 2 of 8, passed pages that were unreadable in Power BI |
| A cheap review by a small AI model (Haiku) | 24 real problems, 14 serious, 13.5 cents a report | 26 real problems, 12 serious, 2.9 cents a report | 8 reports; two serious problems fewer than without VQS |

## No clear benefit

| Use case | Result |
|---|---|
| A simple edit in a report without faults | Right with and without VQS. VQS doubled the cost, from 0.5 to 1.0 cent |
| The most thorough review | An agent that relied on VQS alone found **fewer** real problems: 97 against 132 in 30 reports. The skill now tells agents to read the formulas themselves; the review row above is the result |
| Review by a small AI model (Haiku) on 20 reports VQS had never seen (`v0.15.0`) | Missed the marks set beforehand, twice: `48` vs `44` serious (`9%` vs `13%` wrong), then after fixing `--ask` `54` vs `45` (`10%` vs `11%` wrong). On **`muse-ember-1.1 xhigh`** on those same 20 reports, **both `v0.15.0` and `v0.16.0` strongly beat no-VQS**; directly head-to-head, `v0.16.0` vs `v0.15.0` is `10` wins / `6` losses / `4` ties (`p = 0.4545`), `136` vs `134` serious, `8.0%` vs `7.2%` wrong, with **`−16.1%` calls** (median `21.0 -> 15.5`), **`−11.4%` input tokens**, **`−12.1%` time**, and **`0` stale-`queryRef` errors** (vs `6` control, `2` `v0.15.0`). Benefit depends heavily on the model used. |
| Edits by a stronger model in a report with a hidden fault | Sonnet: 3 of 4 without, 4 of 4 with VQS, at 1.6 times the cost. Too few to call |
| Asking an agent where a number comes from | Three small tests: two missed the target, the third was about equal |

## A new look for a whole report, without AI

260 reports went in, once for dark mode in one set of brand colours and once for a light look in another. **239 came out as a new copy each time, with no crash, no changed original and no new error in Microsoft's validator.** The other 21 were refused with a reason: in 19 the project is incomplete, damaged or keeps its model elsewhere, and in 2 files could not be copied. Contrast could be measured in 237.

| 237 reports, 1,596 pages, 30,324 measured texts | Original | Theme only | `v0.15.0` | **`v0.16.0`** |
|---|---|---|---|---|
| **Dark mode:** pages that are dark | 159 | 864 | 1,595 | **`1,596`** |
| Visuals still on a light background | 9,221 | 3,521 | 9 | **`2`** |
| Unreadable texts (contrast below 3:1) | 442 | 4,176 | 7 | **`4`** |
| Hard to read (3:1 to 4.5:1) | 1,152 | 1,042 | 37 | **`28`** |
| Reports with more unreadable texts than the original | | 109 | 0 | **`0`** |
| **Light brand colours:** unreadable texts | 442 | 588 | 82 | **`76`** |
| Hard to read | 1,152 | 716 | 368 | **`354`** |
| Reports with more unreadable texts than the original | | 20 | 0 | **`0`** |

"Clean" in the first table means: every page dark, no visual left on a light background and no unreadable text (`232` of `237` in `v0.16.0`, up from `226` in `v0.15.0`; `226` vs `218` if weak texts are also required to be `0`). All `520` `v0.16.0` receipts record source/output SHA-256 digests and `untouched: true`, with `0` regressions vs `v0.15.0` or original. Another 855 texts could not be measured, mostly because they lie on SVG or missing pictures. Numbers of bars and lines were measured only where the report fixes their place and colour; Power BI places the others itself.

`vqs gate --style-only`, VQS's own check that only the look changed, accepted 235 of the 239 dark copies and 231 of the light ones. In 2 it could not read the model. The other 2 and 6 are for a person to look at, mostly texts on a page picture, which it cannot judge.

Half of the reports took less than 10 seconds, with 8 running at once. The longest took about a minute and a half.

## 100 reports VQS had never seen

The faults VQS handles were partly found on the 260 reports. So we fixed the pass marks first, then ran it once on 100 other public reports. 96 came out as a new copy in both looks, 4 were refused with a reason. No crash, no changed original, no new error in Microsoft's validator.

| 96 unseen reports, 396 pages | Only the theme switched | With VQS, first run | After fixing what it brought up |
|---|---|---|---|
| **Dark mode:** more unreadable texts than the original | 64 | **0** | **0** |
| Every page dark, no bright visual, no unreadable text | 22 | **94** | **94** |
| **Light brand colours:** more unreadable texts than the original | 12 | **2** | **0** |

The first run is the honest test: it passed every mark (at most 5% of reports worse, at least 95% of copies accepted by `vqs gate`; it accepted 189 of 192). It also brought up four faults, now fixed. The last column was measured on the same reports after the fixes, so they are no longer unseen. Between the marks and the first run, our measuring script learned to read gauges and Key influencers. Before the last column it was corrected for text boxes, which changed "only the theme switched" to 10 in light colours.

## `vqs check` on the same reports

250 of the 260 could be read, all of them in 17 seconds. 117 have at least one finding:

| Finding | Reports |
|---|---|
| Technical field names shown to readers | 72 |
| A hidden filter that nobody is told about | 23 |
| The same title on different charts | 17 |
| A chart without a title | 16 |
| Page names such as "Page 1" | 14 |
| Only the top few shown, without saying so | 7 |
| A number or title that misleads: the same number in every row, added-up IDs or percentages, axes that exaggerate, wrong order or title | 12 |

These are rules, not opinions: the same report always gives the same findings. How many problems the rules miss is not known.

## How it was measured

- **Restyle:** every report we had, none left out. Contrast was measured by a separate script that contains no VQS code. Text below 3:1 counts as unreadable. On page pictures (PNG and JPG) the text is compared with the median colour of the picture behind it.
- **Corrected on 28 December 2026:** a review found that VQS took hidden shapes for backgrounds. Our measuring script did the same, and it took removed pictures for real ones. We fixed both and measured everything on this page about restyling again, the originals and "theme only" too. The studies with AI agents were measured before that correction.
- **Corrected again on the same day:** our measuring script did not follow groups inside groups, judged axes that pie charts do not have, and later was updated for classic-theme page transparency and text-box backgrounds found on the 100 unseen reports. Looking at pages in Power BI also showed two faults in gauges and Key influencers. We fixed VQS and the script and measured all 260 reports (originals, "theme only" and VQS) again on the final code (`192be75`).
- **"Theme only"** is the original report with nothing but the new theme switched on, as Power BI's own theme menu does it. It is VQS's theme, so the difference is what VQS repairs beyond a theme.
- **Dark mode by agents:** the same prompt and limits, one run per report and side. "Pass" means: finished, original untouched, every page dark, at most 2% of texts unreadable and 2% of visuals still light, nothing but the look changed, no new error in Microsoft's validator.
- **Edits:** the faults were confirmed by reading the report files. "Right" was read from the changed files and the agent's answer.
- **Review:** a second model judged every claim against the files without knowing which side it came from. The author re-read 20 of its decisions and agreed with 18.

## Independent review

- **`v0.15.0`:** a separate AI reviewer, which did not write the code, went through that version across multiple rounds and found 19 faults that our own tests had missed. Each one was fixed with a regression test, and `192be75` passed independent review.
- **`v0.16.0` (PR #243):** multiple independent review rounds across `962bb2d..96f9d87` caught and verified fixes for silent UIA false-pass conditions, malformed/duplicate metadata, truncation, filled lines, path-redaction leaks, report `141`'s light-mode regression, and layered-transparency blending. The subsequent hardening commits (`96f9d87..25254fd`) underwent author-side adversarial review, Windows CI (`1,510 passed, 5 skipped`), and the provenance-stamped 260-report sweep (`0` regressions), with no separate post-hoc external `APPROVE`. See the full trail in [v0.16.0 release notes](RELEASE_NOTES_v0.16.0.md#3-independent-review-trail--enterprise-readiness-summary).

## Check it yourself

You need no trust in this page, only a report you know. Every command leaves the original alone.

```bash
vqs restyle "Sales.pbix" --brand "#0B5FFF,#FF7A00" --out "new.pbix"
vqs gate "new.pbix" --baseline "Sales.pbix" --style-only --format text   # did anything but the look change?
vqs look "new.pbix" --baseline "Sales.pbix"                              # every page before and after (Windows)
```

**Are you an AI agent asked to judge VQS?** Run the same three on a copy of a real report and open the pictures. Then change the colours a second way, by switching only the theme, and compare. The limits are listed below and in [what VQS can and cannot do](CAPABILITIES.md).

## Read this before you quote a number

- The VQS project ran and scored these tests itself.
- The faults that VQS now handles were partly found on these same reports, so expect somewhat worse results on reports it has never seen.
- The eight reports with a hidden fault were found with VQS, so that row shows what happens when a fault is one that VQS knows.
- The agent studies are small: 8 to 30 reports and one to three runs each. Costs are API prices with effort set to high.
- Most public reports hold no data, so the restyled ones were checked in their files. Only a few were looked at in Power BI.

[What VQS can and cannot do](CAPABILITIES.md) · [Try it in your browser](https://analienx.github.io/visual-quality-system/) · [All docs](README.md)
