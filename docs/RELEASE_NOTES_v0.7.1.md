# VQS v0.7.1: works on more real-world reports

**Published 20 December 2026.**

v0.7.1 is a robustness release. We ran v0.7.0 on 14 public PBIR reports from 13 GitHub repositories (copies only, nothing from them is in this repository). Five could not be read at all, `xray --brief` showed some blocked reports as clean, and `vqs set` crashed on two. This release fixes what broke and cuts the two noisiest false findings. Everything in [v0.7.0](RELEASE_NOTES_v0.7.0.md) is unchanged.

## Fixed

- **`xray --brief` never reads a blocked report as clean.** It printed "0 review + 0 advisory findings" with exit 0 when the full xray was blocked. It now prints `blocked: ...` and exits 2, so an agent cannot mistake it for a pass.
- **Microsoft's bookmark index.** `definition/bookmarks/bookmarks.json` in Microsoft's documented `items` shape (group children are bookmark names) is read. The legacy `groups` shape still is, and wrong-shaped indexes still block. Before, any report with bookmarks was rejected.
- **Folders with several semantic models.** VQS uses the model the report itself names in `definition.pbir` (`datasetReference.byPath`). It still refuses when the report names none of the folder's models.
- **Blocked reasons name the cause:** for example `page_metadata_incomplete (page1, width/height)` or `unsupported_report_version (definition/report.json, .../report/1.1.0/schema.json)` instead of only "report unreadable or missing valid pages".
- **`vqs set` and `vqs set --undo`** block with a message (exit 2) instead of a Python traceback when the project cannot be resolved. `--apply all` with nothing AUTO-fixable says "nothing to change" (exit 0) and names any OPTIONAL fixes; an unknown `--apply` name lists what is available.

## Fewer false findings

- **Background panels are not overlaps.** A visual with no data fields (a text box or panel) placed behind another visual that it fully contains is a background. This is the rule `vqs gate` already used for `layout.no_visual_overlap`; `vqs xray` now agrees with it. A partial overlap, a field-less box on top, or a data visual behind another are still reported. On the 12 reports VQS can now read, overlap findings fell from 16 to 1; the one left is two tables that really overlap.
- **Section breaks are not gutters.** Gaps wider than 64 px (rule `max_gutter`) are layout, not gutters, so `gutter_inconsistency` no longer compares a 12 px gutter with a 266 px section break.
- **This loosens `vqs gate`:** gutter findings are gated, so a change that makes gaps wider than 64 px uneven no longer fails it. Stored baselines keep working. To keep the old behaviour, set the `max_gutter` spacing rule to a very large value.
- **Not separately approved:** both rule changes were made inside the release goal after hand-labelling the public reports, without a separate owner OK. Revert path: the overlap `background` check in `vqs/xray.py` and `max_gutter` in `vqs/visual/spacing_audit.py`.

## Results on the 14 public reports

| | v0.7.0 | v0.7.1 |
|---|---|---|
| Reports VQS could not read | 5 | 2 |
| `vqs set --apply all` exits with an error | 13 of 14 (2 Python tracebacks) | 2 of 14 (the unreadable ones, with the reason) |
| Overlap findings (on the 12 now readable) | 16 | 1 |
| Total findings | 207 (9 readable) | 287 (12 readable; more because 3 more reports can be read) |

The two still blocked are a report on the old 1.1.0 report schema and a page with no width and height. Microsoft's `powerbi-report-author validate` reports errors on both.

## What this release does not change

- **`vqs set --apply all` still fixes little on real reports:** it found an AUTO fix on 1 of the 14. Their most common findings, small misalignments, uneven gutters and mismatched borders or shadows, have no automatic fix yet.
- Most public PBIR reports in this sample look AI-generated, so it says little about hand-built reports.

## Install

```bash
python -m pip install ./visual_quality_system-0.7.1-py3-none-any.whl
npm install --global @microsoft/powerbi-report-authoring-cli@0.5.0
vqs --version
vqs xray "path/to/Sales.pbip" --brief
```

## Verification and limits

- **Tests:** regression tests use small synthetic fixtures (no third-party report files), with negative controls: wrong-shaped bookmark indexes block, a folder whose report names none of its models blocks, real partial overlaps and on-top boxes stay flagged, and real gutter drift is still compared.
- **Reviews:** author-side only (Claude, posted as a COMMENT review). **No independent verifier has reviewed this release**, and there is no report-level G2/G4/G6 acceptance.
- **Known limits:** [#226](https://github.com/analienx/visual-quality-system/issues/226) (`vqs fix` blocks on matrices with a drill-down row hierarchy, including both bundled Contoso examples) is still open. The other v0.7.0 limits still apply.
