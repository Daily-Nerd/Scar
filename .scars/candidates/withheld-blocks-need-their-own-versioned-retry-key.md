---
id: 0
type: landmine
title: A withheld Windsurf block needs a versioned retry key separate from the real block
severity: high
confidence: 0.95
created: 2026-12-20
authors: ["codex"]
anchors:
  - path: src/scar/cascade.py
  - path: src/scar/holdout_stats.py
evidence:
  - issue: 563
expires:
  condition: "Windsurf supplies a durable call id and the shared retry file is retired"
  review_after: 2027-06-20
status: candidate
---

The session migration deletes keys without a format prefix. In #563 a
withheld key beginning with `h|` disappeared on the next read. Reusing the
ordinary block key instead consumes a real block if the study is disabled.

Keep the version first, then the withheld namespace and hashed bucket.
Test a silent retry followed by disabling the study in the same session.
The file can expire while a session is still alive. Group repeated
suppressions by session, scar and target before filtering on time, or a
single match can count in two disjoint daily reports.
