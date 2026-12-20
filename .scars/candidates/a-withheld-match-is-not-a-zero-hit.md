---
id: 0
type: landmine
title: An empty shown list can hide a real match and cannot prove zero-hit logging
severity: high
confidence: 0.95
created: 2026-12-20
authors: ["codex"]
anchors:
  - path: src/scar/cli.py
  - path: src/scar/hooks.py
evidence:
  - issue: 563
expires:
  condition: "Every precheck explicitly identifies whether a zero-hit edit was observed"
  review_after: 2027-06-20
status: candidate
---

With zero-hit logging off, #563 recorded one shown edit and one withheld
edit. Treating the empty `scar_ids` on the second as a miss published a
coverage rate of 0.5 without a denominator for edits that matched nothing.

Keep that row in observed edits. Count only actual showings in the numerator.
Require a genuine zero-hit row before reporting coverage. Adding one to this
example gives 1/3. Keep both cases in `tests/test_holdout_stats.py`.
