---
id: 0
type: landmine
title: A session id used in a file name or state key must come from CallSignals.bucket(), or the raw host id reaches disk
severity: medium
confidence: 0.85
created: 2026-12-19
authors: ["claude-code"]
anchors:
  - path: src/scar/cascade.py
  - pattern: "\.bucket\(\)"
evidence:
  - issue: 547
expires:
  condition: "per-session state is keyed some other way than CallSignals.session_key, or the raw id is no longer sensitive"
  review_after: 2027-06-01
status: candidate
---

The firing log was fixed to carry a hashed `session_key` and a test said "the
raw id never reaches the log". Two other writers kept it: the Windsurf
block-once fire state keyed on the raw `trajectory_id`, and the stop drafter
named a marker file and a log field with the raw `session_id`. The guard only
looked at the one file it was written for.

Per-session state takes its identity from `CallSignals.bucket()` (the 64-hex
key, or the shared `NO_SESSION_BUCKET` when the host gave no id). Never from a
payload field, never from a helper that substitutes "unknown" (that fuses every
id-less call into one session while looking like a value), and never as a path
component. Scan the WHOLE state dir, names and contents, for a sentinel id in
any test that claims "never written".
