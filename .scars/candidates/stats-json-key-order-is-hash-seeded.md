---
id: 0
type: landmine
title: scar stats --json key order follows frozenset iteration, so byte-comparing it flakes by hash seed
severity: low
confidence: 0.85
created: 2026-12-19
authors: ["claude-code"]
anchors:
  - path: src/scar/cli.py
  - pattern: "STAGE_KEYS|HEALTH_KEYS"
evidence:
  - issue: 545
expires:
  condition: "the stats block keys are emitted in a fixed order (sorted or a tuple), not from a frozenset"
  review_after: 2027-06-01
status: candidate
---

The per-repo stats block is built by iterating `STAGE_KEYS` and `HEALTH_KEYS`
(`cli.py`, both `frozenset`s), so the key ORDER of `scar stats --json` changes
with `PYTHONHASHSEED`. Values are stable, text is not. A golden or snapshot
test that compares the raw stdout string passes under one seed and fails
under another, which looks like a flaky test and is not.

Found while capturing goldens for the disposition refactor (#545): the first
stats golden failed on a bare `uv run pytest` and passed with a fixed seed.
Compare the parsed object (`json.loads`) in any test that pins this output,
and do not promise key order to consumers until the keys are emitted in a
fixed order. `age_in_days` also reads the wall clock directly: freeze it
through `scar.clock`, never by dating the fixture.
