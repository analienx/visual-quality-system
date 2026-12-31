# Your company colours in every Power BI report, checked

**New brand, and fifty reports to change? One command makes a checked copy of each one**, light or dark, and names the few you should look at. It works on ordinary `.pbix` files and Power BI projects (PBIP), on your own computer. The original stays as it is.

**[Try it in your browser](https://analienx.github.io/visual-quality-system/)**: nothing to install, nothing is uploaded.

```bash
pip install visual-quality-system
npm install --global @microsoft/powerbi-report-authoring-cli@0.5.0

vqs restyle "Sales.pbix" --brand "#0B5FFF,#FF7A00" --out "new.pbix"   # one report
vqs fleet "REPORTS" --brand "#0B5FFF,#FF7A00"                         # a whole folder
vqs gate "new.pbix" --baseline "Sales.pbix" --style-only              # did anything but the look change?
vqs check "Sales.pbix"                                                # what readers may misunderstand
```

You need Python 3.11+ and Node.js. Pictures of the pages (`vqs look`) also need Windows and Power BI Desktop.

**With an AI agent:** run `vqs agents-md FOLDER` once in the report's folder, or connect the MCP server `vqs-mcp`. Then ask in plain words: *"Put this report in our brand colours. Only styling may change."*

- [Release notes and review trail](https://github.com/analienx/visual-quality-system/blob/main/docs/RELEASES.md) · [Changelog](https://github.com/analienx/visual-quality-system/blob/main/CHANGELOG.md)
- [Test results on 260 public reports, also where VQS does not help](https://github.com/analienx/visual-quality-system/blob/main/docs/TEST_RESULTS.md)
- [Give all your reports the new company colours, step by step](https://github.com/analienx/visual-quality-system/blob/main/docs/USER_GUIDE.md#5-give-all-your-reports-the-new-company-colours)
- [Setup for AI agents](https://github.com/analienx/visual-quality-system/blob/main/docs/AI_AGENT_QUICKSTART.md)
- [What VQS can and cannot do](https://github.com/analienx/visual-quality-system/blob/main/docs/CAPABILITIES.md)
- [Source code and pictures](https://github.com/analienx/visual-quality-system)

Not a Microsoft product. Apache 2.0.
