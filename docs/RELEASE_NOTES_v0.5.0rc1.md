# VQS v0.5.0rc1 — agent-first design and repair preview

Release candidate based on reviewed PR #215 head `147c342e267bf884825907e70e6b7daf86dce190`. Package-only version changes; main and v0.4.1 remain unchanged.

- New compact `vqs design` and `vqs_design` MCP workflow for story and layout feedback, candidate-only source repairs and optional rendered evidence.
- Persistent disposable Desktop workspace, affected-page captures and verified subset continuation, bounded repair trials, and explicit unknown/held results.
- Source-safe geometry, padding and title repairs; generic preservation checks; improved text inspection, canvas calibration and decoded-image reuse.
- Table capacity findings are advisory; no claim that scrolling is necessarily a defect.

Verification of the code parent: all four hosted workflows passed, including CI (48256276714), cross-platform installed-wheel (48256276747), authoring probe (48256276701), and R6 oracle (48256276666). The release packaging is separately smoke-tested. Native validation of this exact revision on Desktop 2.160 is not established (pinned installer checksum mismatch); final independent sign-off is outstanding. No G2/G4/G6 report-level acceptance, adoption, or promotion is implied. Known limitations include bordered inner-edge contact and full-bundle table advisory coverage. Use disposable report copies and the pinned Microsoft tools. This is a pre-release, not a replacement for the stable v0.4.1.

Install the wheel with `python -m pip install visual_quality_system-0.5.0rc1-py3-none-any.whl`; verify the attached SHA256SUMS first.
