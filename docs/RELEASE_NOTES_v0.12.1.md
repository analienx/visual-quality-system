# VQS v0.12.1: who checks what in a report

The skill that teaches AI agents to use VQS now says who answers which question. The commands, the rules and the web page work exactly as in [v0.12.0](https://github.com/analienx/visual-quality-system/releases/tag/v0.12.0).

## What is new

| Question | Who answers it |
|---|---|
| Is something hidden, cut off or added up wrongly? | `vqs check`, no AI |
| Do titles and labels say what the charts show? | A small model with `vqs check --ask`, one to five reports per session |
| Are the calculations right? | A stronger model that can read the formulas |
| Is that filter deliberate? | The person |

Agents are now also told to find the line that proves each finding, to finish one report before they open the next, and not to open Power BI Desktop for this question.

**To get it:** install this version, then run `vqs agents-md PROJECT` again. It refreshes the skill in your project.

## Tried with real agents

Claude agents got only the skill and an ordinary question about Microsoft's public sample reports. Effort high, API prices, one or two runs each.

| Task | Haiku | Sonnet | Opus |
|---|---|---|---|
| One report, 4 known problems | 4, $0.01 | 4, $0.07 to $0.18 | 4, $0.17 |
| Three reports, 9 known problems | 8, $0.01 | 9 and 8, $0.20 to $0.25 | 9 twice, $0.30 |
| Five reports, three with many formulas | $0.03 to $0.07 | $0.51 | $1.53 |
| One report behind a budget decision | $0.01, without using VQS | $0.44 | $0.72 |

Seven of the nine known problems were planted by the author. On titles and labels the models are close. In formulas the stronger ones go further. When Haiku read 21 reports in one session, it put one report's findings under another; with five per session that did not happen in two runs.

## Limits

- Few runs, Claude models only. The main findings were compared with the report files, the rest were not, and false alarms were not counted.
- An AI answer is a list to check, not a verdict.
- Only the author reviewed this version, and the owner accepted that. No independent person has verified it.
