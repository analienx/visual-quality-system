# VQS v0.9.2: validation that cannot be fooled by long lists

A correction release. An independent review by a different AI model found these faults in v0.9.1 and reproduced them. **Update if you use `vqs set` or `vqs restyle` on large reports.**

## What was wrong

- **Problems beyond the first 50 were not compared.** Microsoft's validator can report hundreds of problems on a large report. `vqs set` and `vqs restyle` looked at the first 50 and the totals, so fixing one old error while adding a new one could pass. An unreachable schema server could be missed the same way. Every problem now counts.
- **`vqs restyle` ignored new validator warnings** and a report that became invalid without a listed error. Both are now reported.
- **`vqs_xray` with `brief` always answered `pass`** to agents connected through MCP, also for a report with faults. It now gives the real result.

## What behaves differently

| Command | Before | Now |
|---|---|---|
| `vqs restyle`: new validation problems | exit `2` | exit `1` |
| `vqs restyle`: validator gave no answer | exit `1` | exit `2` |
| `vqs set`: validator gives no answer before the edit | edited anyway, exit `1` | writes nothing, exit `2` |
| `--pages` with a blank or unknown name | accepted | refused |
| `vqs set --pages A` with an edit on page B | edited B | refused |

Scripts that read the exit code of `vqs restyle` need a look. `--no-validate` still edits without Microsoft's check.

Smaller fixes: `vqs xray --brief --out FILE` writes the file, ignored option combinations are refused, the overview lists pages without visuals, and `vqs agents-md` explains a missing folder instead of crashing.

## Limits

- `vqs restyle` compares the original and the copy per kind of problem. One fixed and one new problem of the same kind would cancel out. `vqs set` compares every message.
- The review covered v0.9.1. The fixes in this release were checked by their author only, a Claude model; no independent reviewer has approved them. The owner decides on the release.
- Everything else, including the measured times and the known limits, is unchanged from [v0.9.1](RELEASE_NOTES_v0.9.1.md).

## Install

```console
python -m pip install ./visual_quality_system-0.9.2-py3-none-any.whl
npm install --global @microsoft/powerbi-report-authoring-cli@0.5.0
```
