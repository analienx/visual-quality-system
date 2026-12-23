# VQS documentation

The **latest release (v0.10.0)** restyles, checks and guards Power BI reports of any size. [Release notes](RELEASE_NOTES_v0.10.0.md) · [Release history](RELEASES.md) · [Download](https://github.com/analienx/visual-quality-system/releases/tag/v0.10.0) · [SHA-256 checksums](https://github.com/analienx/visual-quality-system/releases/download/v0.10.0/SHA256SUMS)

<a id="start-here"></a>
<a id="the-everyday-loop"></a>

## Use VQS

| I want to | Read |
|---|---|
| Install it and do a first job | [User guide](USER_GUIDE.md) |
| Let my AI agent do it | [AI agent setup and prompts](AI_AGENT_QUICKSTART.md) |
| Work with a very large report or many reports | [Large reports](USER_GUIDE.md#large-reports) |
| Check pull requests | [Pull-request gate](OWNER_DECISIONS_AND_PR_GATE.md#pull-request-gate-vqs-gate) |
| Look up a command or option | [Command reference](CLI.md) |
| Choose a palette | [Theme gallery](REAL_THEME_SHOWCASE.md) |
| Know what it can and cannot do | [Capabilities and limits](CAPABILITIES.md) |
| Record owner decisions or adopt a candidate | [Owner decisions](OWNER_DECISIONS_AND_PR_GATE.md) |
| Use sealed repair, evidence or independent review | [Advanced workflows](ADVANCED_WORKFLOWS.md) |

Static checks do not certify how a report renders in Power BI Desktop or its live data. Missing evidence blocks; it never passes silently.

<a id="the-evidence-contract"></a>

## Build or review VQS

- [Author pilot protocol](USABILITY_PILOT_PROTOCOL.md) for measuring findings and retained fixes
- [v0.3 / acceptance-track plan and dependencies](../roadmap/README.md#v03-acceptance-track)
- [Contribute and run tests](../CONTRIBUTING.md)
- [Architecture](ARCHITECTURE.md) and [agent/repair workflow](AGENT_AUTOFIX_ARCHITECTURE.md)
- [Acceptance gates and profiles](ACCEPTANCE_MATRIX.md)
- [Native source attestation](DESKTOP_SOURCE_ATTESTATION.md) and [Desktop engineering evidence](V012_NATIVE_G_ACCEPTANCE.md)
- [Power BI integration](CONSUMER_INTEGRATION.md) and [theme guide](THEME_ENGINE.md)

## Examples and engineering history

- [Fictional Contoso reference report](VERIFIED_CONTOSO_SHOWCASE.md) and [its reproducible PBIP](../examples/contoso-retail-verified/README.md)
- [Theme gallery](REAL_THEME_SHOWCASE.md) and [palette library](APPROVED_THEME_LIBRARY.md)
- [Release and engineering history](RELEASES.md), [changelog](../CHANGELOG.md), and the [archived status snapshot](../roadmap/STATUS.md)
- [Browse the full documentation directory](https://github.com/analienx/visual-quality-system/tree/main/docs)
- [Historical two-PBIP acceptance record](POWER_BI_CORE_ACCEPTANCE_2026-10-28.md) and the separate [native report-acceptance gate #16](https://github.com/analienx/visual-quality-system/issues/16)

Historical records explain what was observed at a particular revision; they are not current acceptance by themselves. Preserve their provenance and consult the linked current issues before relying on a capability claim. Power BI is the primary product; Word/DOCX is separately scoped.
