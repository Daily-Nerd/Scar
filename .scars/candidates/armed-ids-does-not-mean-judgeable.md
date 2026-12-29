---
id: 0
type: landmine
title: armed_ids says a scar carried a tripwire, not that the firing can be judged; ask can_be_judged
severity: high
confidence: 0.85
created: 2026-12-29
authors: ["claude-code"]
anchors:
  - path: src/scar/tally.py
  - pattern: "get\(.armed_ids.\)"
evidence:
  - issue: 571
  - issue: 544
expires:
  condition: "tripwires are checked on every kind of firing, or the row stops recording tripwires on firings that cannot be judged"
  review_after: 2027-07-01
status: candidate
---

The writer fills `armed_ids` and `verdict_expected` from the scar, not from
what the hook can observe. Command firings carry both on rows already in the
log, and no tripwire is ever checked against a command. A reader that counts
`armed_ids` directly reports a clean verdict that could never have been
otherwise: it pads F, lowers the rate and leaves a verdict that never arrives.

Any reader that turns a row into "armed", "expected" or "unknown" must first
ask `firing_log.can_be_judged`. Do not strip `armed_ids` from command rows to
get the same effect: old rows keep it, and holdout reporting reads it. Holdout
counts are joined by session and intentionally left as they were.
