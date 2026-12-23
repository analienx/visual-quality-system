# VQS v0.9.1: large reports, and docs that show how to use it

Published 22 December 2026.

VQS makes the same edits every time and covers every page, so large reports are where it should help most. We measured that with v0.9.0 and found that its answers grew with the report. This release fixes that and rewrites the documentation around what you want to do.

## What changed

- **Short answers for large reports.** `vqs xray --brief` prints one line per page above 15 pages; `--pages NAME,NAME` (MCP: `pages`) shows the details of single pages. `vqs set` groups more than 40 edits by kind. `vqs restyle` shortens its list of kept meanings.
- **Fixed: `vqs set` reported exit 1 when the report already had validator warnings.** Only problems that the edit adds count now. Older ones are still shown, and a missing or failed validation is still not a pass.
- **Fixed: `vqs restyle` called a copy validated when Microsoft's schema server was unreachable.** It now says "not validated", which is not a pass. `vqs set` follows the same rule.
- **Agent skill:** how to work with large reports and which pages to look at. Run `vqs agents-md FOLDER` again to update it.
- **Documentation:** new [user guide](USER_GUIDE.md) and [AI agent setup](AI_AGENT_QUICKSTART.md) with ready-made prompts. The repair and evidence workflows moved to [advanced workflows](https://github.com/analienx/visual-quality-system/blob/v0.10.0/docs/ADVANCED_WORKFLOWS.md).

## Measured

Overview, restyle, fix and gate on copies of the Contoso example's pages, on one laptop:

| Report | v0.9.0 output | v0.9.1 output | Time in v0.9.1 |
|---|---|---|---|
| 50 pages, 540 visuals | about 27,000 tokens | about 2,800 tokens | about 1.5 minutes |
| 150 pages, 1,620 visuals | about 78,000 tokens | about 4,300 tokens | about 2.5 minutes |

## With and without VQS

One trial, one run each: Claude Sonnet put the 50-page test report in dark mode with two brand colours and made its pages consistent, once with the VQS skill and once with only short editing notes.

| | With VQS | Without VQS |
|---|---|---|
| Time | 73 seconds | 199 seconds |
| Cost at API prices | $0.07 | $0.61 |
| Original untouched, file valid | yes | yes |
| Meaning kept | yes | no: on 10 map pages the title says "darker = higher", but the highest country became the lightest |
| Look | good; some padding and table differences between pages were left | good, and more uniform |

`vqs gate` found all 10 map faults; the agent without VQS did not report them. Neither agent was allowed to render pages; we rendered one page of each layout afterwards. Some of the other agent's commands were refused by the test's permission rules, which cost it extra steps. On small reports, earlier trials showed little or no saving.

## Limits

- The large test reports repeat the same five page layouts. No real report of that size has been tested.
- `vqs look` still needs about 25 seconds per page, so on a large report somebody has to choose which pages to look at.
- `vqs fix` still stops on matrices with a drill-down hierarchy ([#226](https://github.com/analienx/visual-quality-system/issues/226)).
- The owner accepted the author's own review for this release. No independent verifier has reviewed it, and it is no report-level G2, G4 or G6 acceptance.

## Install

Download the wheel and `SHA256SUMS`, compare the checksum, then:

```bash
python -m pip install ./visual_quality_system-0.9.1-py3-none-any.whl
npm install --global @microsoft/powerbi-report-authoring-cli@0.5.0
```
