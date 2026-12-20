---
id: 0
type: landmine
title: A Codex patch can share one edit id across files with different violation origins
severity: high
confidence: 0.95
created: 2026-12-19
authors: ["codex"]
anchors:
  - path: src/scar/codex.py
  - path: src/scar/cli.py
evidence:
  - issue: 561
expires:
  condition: "Every file in a patch has a unique correlation key shared by its precheck and verdict"
  review_after: 2027-06-19
status: candidate
---

One Codex patch in #561 produced a precheck for a.py and verdicts for
both a.py and b.py. The precheck ranks a scar once across the patch.
Posttool checks every target. All three rows share the same `edit_id`.
The matched text was already in a.py. Copying that label to b.py would
hide a new match there.

Require the same repository, runtime, call id, exact target and scar
before using a precheck label. Leave a missing link unjoined. Keep the
existing compliance count independent. The two-file replay in
`tests/test_codex.py` exercises both outcomes in one patch.
