# Author pilot for VQS findings

WP-49 evaluates whether report authors can use VQS findings and whether they
retain suggested fixes. The pilot is planned. No sessions or results are
recorded here.

Run the pilot after WP-40, WP-42, WP-43, WP-45 and WP-46 have been
independently verified. Pin the tested candidate distribution and review this
protocol before showing either version's output to a participant.

## Reports and participants

Use the fictional [Contoso reference](../examples/contoso-retail-verified/README.md)
and [Branch & Channel Performance](https://github.com/analienx/visual-quality-system/issues/152).
For each report, record its source and model digests, the local report path in
the private session record, and any setup needed to reproduce the source-only
review. Pin the banking source to commit
`0ac3b9a7852018ade77594e6201ffcd8391cda4e`. The upstream report and
documentation have their own reuse terms. Keep its files outside the public
VQS repository and retain attribution.

Invite an author familiar with each report. Participation is voluntary. Assign
each session a random ID and keep the mapping to the participant separately.
Record consent before collecting notes or following up. Do not include names,
customer data, local paths, report contents or screenshots in public results.

## Session

1. Install the published v0.2.0 wheel and the candidate wheel in separate
   environments. Record their artifact hashes, versions, operating system,
   Python version and effective configuration. Use the same report revision
   and equivalent policy settings for both runs. Record any compatibility
   difference that prevents an equivalent comparison.
2. Present v0.2.0 first for Contoso and the candidate first for the banking
   report. Run `vqs triage` for the selected report and version. Start a
   monotonic timer immediately before the command. Ask the author to locate
   and explain the first finding they can act on. Stop the timer when they
   identify both the affected visual and an intended action. Record a timeout
   or missing observation separately from zero seconds.
3. Ask the author to review all findings and available proposed changes.
   For each, record the source-bound subject, version, classification
   (actionable, false alarm, needs evidence or undecided), and the author's
   reason. Record deferred design decisions and whether the author would keep
   each proposed change. Count a grouped design decision once.
4. Repeat the task with the other version on the same pinned report. Record
   that the author has already seen the report and one version's output.
   Avoid presenting the second timing as an independent first-use measure.
5. If the author chooses to make a candidate, use a disposable copy and
   record the candidate digest and selected changes locally. Adoption requires
   the owner's separate authorization.

Seven days later, with consent, ask the author to identify the saved candidate
or revision they retained. Compare its source digest and relevant properties
with the proposed changes. Record each as retained, changed again, removed,
unverifiable or no response. Do not infer retention from an intention to keep.

## Private record

Keep one local record per report and version with these fields:

| Field | Record |
| --- | --- |
| Session | Pseudonymous ID, date, consent and presentation order |
| Inputs | Report/model digests, VQS artifact hash, version, environment and policy |
| Timing | Start, stop and elapsed seconds, or timeout/missing |
| Findings | Subject, classification, reason and deferred decision |
| Changes | Group ID, proposed edit, would-keep decision and candidate digest |
| Follow-up | Date, retained/changed/removed/unverifiable/no response and observed revision digest |

Use explicit zero when a measured count is zero. Use missing when it was not
observed, and no eligible fix when VQS proposed none. Keep grouped operations
linked to their one design choice.

## Analysis and reporting

For each report and version, report elapsed time to the first actionable
finding, false alarms divided by reviewed findings, and proposed design
choices the author would keep divided by choices reviewed. At follow-up,
report retained choices divided by choices with an observable saved revision,
alongside no-response and unverifiable counts. Include the raw denominators
and avoid calculating a percentage for a zero denominator.

Report each report separately before aggregating. Note order and carryover
effects, any policy mismatch, missing observations, and the small sample.
Two fictional reports provide pilot observations, not a population estimate.
Publish only aggregated results with the owner's permission. Keep the
session records in an approved private location.
