# Use VQS with an AI agent: 5-minute setup

You describe the result in plain words. The agent runs VQS, and VQS makes the exact edits, checks them and reports back in a few lines. The original report stays as it is.

**Why not just let the agent edit the files?** On a small report it can. On a large one it has to read or script its way through hundreds of files. VQS handles all pages in one call, does it the same way every time, and checks the result independently of the agent.

**On this page:** [Set up](#1-set-up-once) · [What to ask](#2-what-to-ask) · [What the agent does](#3-what-the-agent-does) · [Large reports](#4-large-reports) · [What to check yourself](#5-what-to-check-yourself) · [What it costs](#6-what-it-costs)

<a id="1-install-the-local-vqs-engine-once"></a>

## 1. Set up once

[Install VQS and Microsoft's validator](USER_GUIDE.md#start-with-the-published-release). Then choose **one** way to connect. If your agent has a terminal, take the skill: it teaches more and costs nothing until it is needed.

### A. Skill (Claude Code, Codex and other agents with a terminal)

```bash
vqs agents-md "C:/Reports/Sales"      # the folder with your .pbip; run it again after a VQS update
```

This writes three files: `.claude/skills/vqs/SKILL.md` (Claude Code), `.agents/skills/vqs/SKILL.md` (Codex) and a short section in `AGENTS.md` (most other agents). Your own notes and skills are kept. Commit the files, so the whole team's agents have them. To have the skill in every project, copy the `vqs` folder to `~/.claude/skills/`.

### B. MCP server (agents without a terminal, or if you prefer tools)

```bash
claude mcp add vqs -- python -m vqs.mcp     # Claude Code
codex mcp add vqs -- python -m vqs.mcp      # Codex
```

Claude Desktop and other clients with an `mcpServers` setting:

```json
{
  "mcpServers": {
    "vqs": {
      "command": "python",
      "args": ["-m", "vqs.mcp"]
    }
  }
}
```

VS Code (`.vscode/mcp.json`):

```json
{
  "servers": {
    "vqs": {
      "type": "stdio",
      "command": "python",
      "args": ["-m", "vqs.mcp"]
    }
  }
}
```

Use the full path to `python` if VQS is installed in a virtual environment, then restart the client. The agent sees seven tools: `vqs_check`, `vqs_xray`, `vqs_set`, `vqs_restyle`, `vqs_fleet`, `vqs_gate` and `vqs_look`. The server runs on your computer; a cloud chat cannot reach it.

## 2. What to ask

Name the report, the result you want and where to put it. You do not have to mention VQS.

| You want | Say, for example |
|---|---|
| Brand colours | "Put `Sales.pbix` in our brand colours #0B5FFF and #FF7A00. Save the result as `Sales-brand.pbix`." |
| A clear report | "What would people who read `Sales.pbix` misunderstand?" |
| Dark mode | "Make a dark version of `Sales.pbip`. Warning colours must stay recognisable." |
| One look for all | "Make every report in this folder look like `Best.pbip`. Show me only the ones that need my attention." |
| A choice first | "Show me `Sales.pbip` in all palettes and wait for my choice." |
| Consistent pages | "The pages in `Sales.pbip` look different from each other. Make them consistent on a copy, styling only." |
| A second opinion | "Compare `Sales-new.pbip` with `Sales.pbip`. Did the change harm anything?" |
| A pull request | "Check the report changes on this branch against `main` with `vqs gate`." |

Three sentences that improve every request:

- "Only styling may change; numbers, filters and the message stay the same."
- "Open the picture of every changed page before you finish."
- "Tell me what you could not check."

Ordinary `.pbix` files work for a new look, `vqs check`, comparisons and pictures. For exact edits (consistent pages, titles, measures) save the report as a Power BI project first: File > Save as > `.pbip`.

For work beyond styling (new measures, other charts, a new layout) the agent edits the report itself. Ask it to run `vqs gate` and `vqs look` afterwards.

## 3. What the agent does

1. **`vqs restyle`** or a working copy: the original is safe.
2. **`vqs xray --brief`**: every visual, its formatting and what differs, in one short text.
3. **`vqs set --apply all --dry-run`**, then without `--dry-run`: the exact fixes for all pages in one call, with proof and an undo command.
4. **`vqs gate`** against the original: new problems, lost warning colours, changed data.
5. **`vqs look`** (Windows, Power BI Desktop): pictures of the pages, before and after, which the agent opens.
6. A short report to you. Replacing the original is your decision.

If your agent skips a step, name it: "Run `vqs gate` against the original and show me the result."

### Which model for "what could readers misunderstand?"

The skill teaches the agent this split. You choose the model.

| Question | Who answers it |
|---|---|
| Is something hidden, cut off or added up wrongly? | VQS alone (`vqs check`), free |
| Do titles and labels say what the charts show? | A small model such as Haiku with `vqs check --ask`, one to five reports per session |
| Are the calculations right? Do big decisions depend on it? | A stronger model such as Sonnet, or Opus for one report behind a big decision, with a project (`.pbip`) and `vqs check --about "NAME"`, which prints the filters and complete formulas behind a number |
| Is that filter deliberate? | You |

Tried with the skill on Microsoft's public sample reports, one or two runs each, effort high, at API prices:

| Task | Haiku | Sonnet | Opus |
|---|---|---|---|
| One report | $0.01, half a minute | $0.07 to $0.18, up to a minute | $0.17, half a minute |
| Eight small samples | $0.02, 2 minutes | $0.25, 1.5 minutes | not tried |
| Five reports, three of them large with many formulas | $0.03 to $0.07, 2 minutes | $0.51, 2 minutes | $1.53, 2.5 minutes |
| 21 reports in one session | $0.17, but it put one report's findings under another | about $1.10, 3 minutes | not tried |
| One report behind a budget decision | $0.01, without using VQS | $0.44, 1.5 minutes | $0.72, 1.5 minutes |

On titles and labels Opus found little that Sonnet missed. In the formulas it went further: it noticed that a hidden "open entries only" filter makes a back-dated aging page wrong.

We compared the most serious findings with the report files; the rest is unchecked. Treat every answer as a list to check. In all of these runs the agents read the set-up and formulas, never the stored data.

## 4. Large reports

This is where VQS helps an agent most. On a 150-page report the page files are about 2.9 million tokens; the whole VQS job returns about 4,300 ([measurements](USER_GUIDE.md#large-reports)).

- Ask for the whole report at once, not page by page.
- Rendering takes about 25 seconds per page. Tell the agent which pages matter: "Check the pictures of Overview, Sales and Margin, and one page of every other layout."
- For many reports, ask for `vqs fleet`; the agent then reads only the exceptions.

## 5. What to check yourself

- Open the copy in Power BI Desktop and click through it. Neither VQS nor the agent is an approval.
- Read every `CHECK` line. It marks a place where colours and text may disagree.
- Exit code `2` or `blocked` means "could not be checked", never "fine".
- A gate finding is excused only by the report's owner, not by the agent. See [accept a deliberate change](OWNER_DECISIONS_AND_PR_GATE.md#owner-decisions).

**Privacy:** VQS works locally, but your agent sends what it reads, including page pictures, to its provider. Allow that only for data you may share.

## 6. What it costs

One trial, one run each: Claude Sonnet put the 50-page test report in dark mode with two brand colours and made its pages consistent, once with the VQS skill and once with only short editing notes.

| | With VQS | Without VQS |
|---|---|---|
| Time | 73 seconds | 199 seconds |
| Cost at API prices | $0.07 | $0.61 |
| Original untouched, file valid | yes | yes |
| Meaning kept | yes | no: on 10 map pages the title says "darker = higher", but the highest country became the lightest |
| Look | good; some padding and table differences between pages were left | good, and more uniform |

`vqs gate` found all 10 map faults; the agent without VQS did not report them. Neither agent was allowed to render pages; we rendered one page of each layout afterwards. Some of the other agent's commands were refused by the test's permission rules, which cost it extra steps. On small reports, earlier trials showed little or no saving.

[Every command](CLI.md) · [What VQS can and cannot do](CAPABILITIES.md) · [User guide](USER_GUIDE.md)
