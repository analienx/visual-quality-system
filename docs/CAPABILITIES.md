# What VQS can and cannot do

| You get | How far it goes |
|---|---|
| **A new look for a whole report** (`restyle`, `fleet`) | Brand colours, 18 palettes, dark mode, or the look of another report. Always a copy. Text stays readable on its background, and red, amber, green and colour scales keep their meaning. |
| **A check of any change** (`gate`) | Finds new problems, unreadable text, lost warning colours, reversed or flattened colour scales, and changed fields, filters or visuals. It does not matter who made the change. |
| **Pictures before and after** (`look`) | Windows with Power BI Desktop only. VQS does not judge the pictures. |
| **Overview and exact edits** (`xray`, `set`) | Differences between pages in one short text; edits with proof and undo. On well-made reports there is little to fix automatically. |

## Tested on

Microsoft's eight public 2026 sample reports, light and dark, every visible page next to the original in Power BI Desktop. 13 more Microsoft reports and 11 public ones in the files only.

## Limits

- **VQS reads files.** It does not see how Power BI draws them, and it knows nothing about your data. Look at the pages before you use a copy.
- Colours that a measure returns cannot be adapted. When light becomes dark or the reverse, those visuals are listed.
- Labels inside bars, columns and treemaps are not judged. Azure Maps, drillthrough pages and tooltip pages were not rendered in the tests.
- "Darker" and "lighter" in the page text are understood in English only.
- VQS does not judge taste, does not move visuals, does not touch the model and does not approve reports.
- Only Power BI projects with PBIR report files. A `.pbix` must be saved as a project first.
