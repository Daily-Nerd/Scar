---
id: 0
type: landmine
title: cascade._trajectory returns the literal "unknown" for a payload without trajectory_id, so deriving a session key from it fuses every id-less call
severity: medium
confidence: 0.85
created: 2026-12-19
authors: ["claude-code"]
anchors:
  - path: src/scar/cascade.py
  - pattern: "_trajectory\("
evidence:
  - issue: 547
expires:
  condition: "_trajectory stops substituting a placeholder, or session_key is no longer derived per host from the raw payload field"
  review_after: 2027-06-01
status: candidate
---

`cascade._trajectory` exists for block-once fire-state, where a stable bucket
for a payload with no `trajectory_id` is the right answer. It returns the
string "unknown". Reusing it to build the row's `session_key` would hash that
placeholder and put every Windsurf call that lacks the field in ONE session,
which any per-session join would then treat as a real conversation.

`CallSignals.from_cascade` reads the raw `trajectory_id` instead and, when it
is not a non-empty string, omits `session_key` and lists it in `absent_keys`
(#310 convention). Keep the two apart: the fire-state helper may substitute,
the session key must declare absence. Same rule for any host id: an empty or
non-string value is absence, never the hash of "".
