# Microsoft's report skill

Microsoft publishes instructions for AI agents that build Power BI reports. VQS carries a reviewed, unchanged copy, and checks it before it uses Microsoft's validator.

| | |
| --- | --- |
| Source | [microsoft/skills-for-fabric](https://github.com/microsoft/skills-for-fabric), `skills/powerbi-report-cli` |
| Two equal copies | `.agents/skills/powerbi-report-cli/` for agents in this repository, `vqs/approved_skill/` inside the package |
| Commit, version and fingerprint | `powerbi-report-cli-upstream.json` next to each copy, and compiled into `vqs/powerbi/author/skill_attest.py` |
| Microsoft's validator | `@microsoft/powerbi-report-authoring-cli` 0.5.0 (`powerbi-report-author`), a public preview |

## Check it

    python scripts/report_skill.py --check-cli

This works offline and changes nothing. It is blocked when a file of the skill or the version of the validator differs. For an installed package, `vqs doctor` says the same.

## Take over a newer version

Every Monday a job compares the copy with Microsoft's and turns red when they differ. It changes nothing.

1. Clone Microsoft's repository at the commit you want and read every changed line: it becomes instructions for agents.
2. Run `python scripts/report_skill.py --sync-from CLONE/skills/powerbi-report-cli --commit FULL_COMMIT_ID`. It updates both copies and refuses files that are not exactly those of that commit.
3. Put the new commit, fingerprint and number of files into `vqs/powerbi/author/skill_attest.py` and `NOTICE`. The tests fail until you do.
4. Open a pull request. The checks there also run Microsoft's validator.

## Limits

- The skill describes `powerbi-report-author custom-visual`, which version 0.5.0 does not have. It tells agents to look first and to say so.
- Microsoft's validator reads files. It does not see the page: use `vqs look`.
- The fingerprint ignores only the difference between Windows and Unix line ends.
