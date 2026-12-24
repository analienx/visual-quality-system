# Architecture

VQS is a Python package without dependencies. It reads and writes Power BI project files; it never opens a data connection.

```text
report files -> theme / restyle -> copy -> Microsoft validator
                                    |
original ---------------------> gate <- pipeline (measure, rules), xray, meaning
                                    |
                               look (Power BI Desktop) -> pictures for a person or an agent
```

| Part | Modules |
|---|---|
| New look | `restyle`, `restyle_gallery`, `theme`, `colours`, `learn`, `fleet`, `palettes/` |
| Did a change do harm | `gate`, `meaning`, `pipeline`, `design_rules`, `powerbi/measure`, `powerbi/insights`, `repair/` (names a finding and its owner options; edits nothing) |
| Overview and edits | `xray`, `visual/`, `agent_edit` |
| Pictures | `look`, `reader`, `evidence` (reads PNG), `repair/runtime` (drives the Desktop Bridge) |
| Agents and command line | `cli`, `mcp/`, `agent_skill/`, `doctor` |
| Microsoft's tools | `powerbi/author/` (validator), `approved_skill/` (pinned copy of Microsoft's skill) |

## Rules the code keeps

- The original is never written, except by `vqs set` on the report you name, which can be undone.
- Anything unreadable, missing or of the wrong shape blocks. It never passes and never crashes.
- The same input gives the same output.
- A green result is a statement about files, not an approval of the report.
