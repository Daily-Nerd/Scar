---
id: 0
type: deadend
title: Do not change how the frontmatter reader interprets existing files inside a feature PR
severity: high
confidence: 0.8
created: 2026-12-17
authors: ["claude-code"]
anchors:
  - path: src/scar/model.py
evidence:
  - issue: 528
expires:
  condition: "a fuzz parity suite against the released reader runs in CI"
  review_after: 2027-06-01
status: candidate
---

Tried: fixing the empty-key-swallows-next-line bug in model.py as part of the
amendment feature (#528), proved by identical parse over this repo's own .scars.
Four independent review rounds each found new regressions in forms no local
file used: continuation values silently emptied, NBSP stripping changed
record_hash, an empty status fired as vetted, challenge laundered a refused
value back into firing. The reader change was split out of #528.
Instead: change the reader in its own PR, pin released behavior first with a
fuzz parity suite against the last release, and treat every difference as a
consumer-visible change that needs an upgrade note.
