---
id: 0
type: fence
title: The gc rollup lives inside firing-log.jsonl so one atomic replace covers rows and counts
severity: high
confidence: 0.8
created: 2026-12-29
authors: ["claude-code"]
anchors:
  - path: src/scar/tally.py
  - pattern: "compact_firing_log"
evidence:
  - issue: 544
expires:
  condition: "the firing log moves to a store with transactions"
  review_after: 2027-12-29
status: candidate
---

`scar gc` keeps the counts of trimmed rows as `kind: rollup` rows at the head of
`firing-log.jsonl`. A separate rollup file looks cleaner and is wrong: two files
need two replaces, so a crash between them counts a firing twice or loses it,
and two gc runs can leave one file from each. Readers must also take rows and
rollup from ONE read, or a gc between two reads counts a row in both.

Stats and gc count through the same `tally.Tally`. A second counter would drift
and change numbers when gc runs. The property test in tests/test_gc_rollup.py
states it: gc changes no unwindowed count.
