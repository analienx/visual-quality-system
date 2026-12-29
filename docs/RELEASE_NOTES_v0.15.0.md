# VQS v0.15.0: company colours and dark mode that stay readable, tested on 260 public reports

There is no new command. The ones you have do their job better on real reports. New brand and many reports to change? Follow the [step-by-step guide](USER_GUIDE.md#5-give-all-your-reports-the-new-company-colours).

## New colours and dark mode

| The same 237 public reports | Only the theme switched | With VQS |
|---|---|---|
| New brand colours: reports with more unreadable texts than before | 20 | **0** |
| Dark mode: reports with more unreadable texts than before | 109 | **0** |
| Dark mode: every page dark, no bright visual, no unreadable text | 99 | **226** |
| Dark mode: unreadable texts | 4,176 | **7** |

Tested once on **100 other reports VQS had never seen** (96 measurable): the first run passed every pre-set mark (**0** reports harder to read in dark mode with **94** clean, `2` in light brand colours, `189` of `192` copies accepted by `vqs gate`). After fixing the four faults it brought up, **0** of the 96 became harder to read in either mode.

Fixed on the way, also wrong in v0.14.0:

- **Page pictures** kept their light colours under light text. They become 85% see-through when a report turns dark, and VQS says so. A picture made for dark mode looks better.
- **Panels, buttons, new-style cards, tooltips, slicers and tables** could stay bright in dark mode, also when only the theme coloured them.
- **Small buttons** under a visual were taken for its background, so dark text could land on a dark page.
- **Black panels** a designer chose on purpose turned near-white. They stay black.
- **White text taken from the theme**, such as numbers inside bars, could turn into the dark page colour. It stays light.
- **Hidden visuals** counted as the background of visible text, so the wrong text colour could be chosen.
- **Text without a colour of its own** (slicer headings, cards, axes, titles) could become hard to read on a coloured page or panel.
- **Numbers in and beside bars** are kept readable where the report fixes their place.
- **Groups inside groups** could make VQS take the wrong panel for the background of a text.

## Changes that mislead readers

- **`vqs gate` fails when a change adds something readers would misunderstand**, such as a chart that shows the same number in every bar, and names the chart and the fix.
- **`vqs gate` fails when a page turned dark but kept its picture.**
- **`vqs gate` notices a new problem also when another one was fixed** in the same change, and refuses wrongly shaped formatting instead of passing it on.
- **`vqs check` finds charts that repeat one number** because no relationship connects it with what it is split by.

## Reports in any language, and safer failures

- **Names in other alphabets stopped VQS on Windows** when an AI agent or a file received the answer (`ř`, `年`, `→`). Fixed.
- **A restyle that cannot finish leaves no half-made copy** of a project behind.
- **`vqs look` names charts that went empty:** they showed data before and show almost nothing now.

## For AI agents

- The texts agents read now say when to use VQS: after every change.
- They tell agents that `vqs check` is a start and that they must read the formulas themselves.
- `vqs check --ask` first says what lies behind the pages: rows the data queries leave out, relationships that are switched off, security roles.
- `vqs gate --format text` answers in a few lines, and for a small edit that one call is enough.
- For a `.pbix`, VQS says how to include its formulas: export a Power BI template.
- With a hidden fault in the report, Claude Haiku got 24 of 24 edits right with VQS and 12 of 24 without.

The [changelog](../CHANGELOG.md) lists every fix, and the [test results](TEST_RESULTS.md) also show where VQS does not help.

## Limits

- VQS cannot recolour pictures, so replace an old logo by hand. Text on SVG pictures was not measured, nor were numbers of bars and lines that Power BI places itself.
- `vqs gate` cannot judge text on a picture or on a page coloured by a rule. It then asks a person to look, also when the text is fine.
- Most public reports hold no data, so they were checked in their files. Look at your pages before you use a copy.
