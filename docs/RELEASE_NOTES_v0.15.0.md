# VQS v0.15.0: dark mode that stays readable, tested on 260 public reports

There is no new command. The ones you have do their job better on real reports.

## Dark mode and new colours

| The same 237 public reports in dark mode | Only the theme switched | With VQS |
|---|---|---|
| Come out clean: every page dark, no bright visual, no unreadable text | 79 | **222** |
| Have more unreadable texts than before | 132 | **0** |
| Unreadable texts | 5,316 | **6** |

Fixed on the way, also wrong in v0.14.0:

- **Page pictures** kept their light colours under light text. They become 85% see-through when a report turns dark, and VQS says so. A picture made for dark mode looks better.
- **Panels, buttons, new-style cards, tooltips, slicers and tables** could stay bright in dark mode, also when only the theme coloured them.
- **Small buttons** under a visual were taken for its background, so dark text could land on a dark page.
- **Black panels** a designer chose on purpose turned near-white. They stay black.
- **White text taken from the theme**, such as numbers inside bars, could turn into the dark page colour. It stays light.
- **Hidden visuals** counted as the background of visible text, so the wrong text colour could be chosen.
- **Text without a colour of its own** could become hard to read on a coloured page.

## Changes that mislead readers

- **`vqs gate` fails when a change adds something readers would misunderstand**, such as a chart that shows the same number in every bar, and names the chart and the fix.
- **`vqs gate` fails when a page turned dark but kept its picture.**
- **`vqs gate` notices a new problem also when another one was fixed** in the same change, and refuses wrongly shaped formatting instead of passing it on.
- **`vqs check` finds charts that repeat one number** because no relationship connects it with what it is split by.

## For AI agents

- The texts agents read now say when to use VQS: after every change.
- They tell agents that `vqs check` is a start and that they must read the formulas themselves.
- With a hidden fault in the report, Claude Haiku got 24 of 24 edits right with VQS and 12 of 24 without.

The [changelog](../CHANGELOG.md) lists every fix, and the [test results](TEST_RESULTS.md) also show where VQS does not help.

## Limits

- VQS cannot recolour pictures. Text on SVG pictures and numbers inside or next to bars and lines were not measured.
- In new light colours, 5 of the 237 reports have more unreadable texts than before.
- `vqs gate` cannot judge text on a picture or on a page coloured by a rule. It then asks a person to look, also when the text is fine.
- Most public reports hold no data, so they were checked in their files. Look at your pages before you use a copy.
