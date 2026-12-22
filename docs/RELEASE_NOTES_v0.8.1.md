# VQS v0.8.1: restyled copies keep their meaning

**Published 22 December 2026.** A correction to `vqs restyle` from [v0.8.0](RELEASE_NOTES_v0.8.0.md).

## Fixed

- **A map could say the opposite of its colours.** Dark mode reversed the colour scale, so on the fictional Contoso report the map titled "darker = higher" showed the best country lightest. If a page says darker or lighter, the scale now keeps its direction, with the top value still visible on the background. Any other reversed scale is reported as `CHECK in Desktop`.
- **Subtitles lost their hierarchy.** Muted grey text got the title colour. It now stays muted.
- **Red, amber or green target lines turned grey.** They keep their hue in a readable shade.

**If you made a dark copy with v0.8.0 or earlier and it has a map or a chart coloured by value, check it or restyle the original again.**

## Also changed

- The notes that `vqs agents-md` writes now tell agents to compare screenshots of the original and the copy.
- The output line `Status colour kept:` is now `Meaning kept:`.

## How it was found

Two Claude Sonnet agents (medium effort, one run each) checked a faulty restyled copy of the Contoso report against the original. One had only the files, the other also had Power BI Desktop screenshots.

| | Files only | Files and screenshots |
|---|---|---|
| Lost or unreadable status colours, target line, subtitles | fixed | fixed |
| Map title that no longer matched its colours | seen, judged fine | fixed |
| Tokens | 79,975 | 128,231 |
| Time | 75 s | 123 s |

One run each does not prove that the screenshots made the difference.

## Checked

- Contoso, dark mode with two brand colours, was rendered again in Power BI Desktop; all five pages were inspected by the author.
- On the same 14 public PBIR reports, the 12 that could be themed still can, with no new Microsoft validation errors where validation ran (one is "not validated"). They were not opened in Desktop. None of them has a map with this fault; subtitles changed on 5.

## Limits

- "Darker" and "lighter" are recognised in English only. In other languages a reversed scale is reported, not corrected.
- Gradient rules in tables are still left as they were.
- **Review:** the owner accepted the author's own review (Claude) for this release. **No independent verifier has reviewed it**, and there is no report-level G2/G4/G6 acceptance.
- [#226](https://github.com/analienx/visual-quality-system/issues/226) is still open.

## Install

```bash
python -m pip install ./visual_quality_system-0.8.1-py3-none-any.whl
npm install --global @microsoft/powerbi-report-authoring-cli@0.5.0
vqs --version
```
