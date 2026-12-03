---
id: 35
type: fence
title: Lint judges a scar's act only for statuses a command can sign or move to signable; archived is skipped on purpose
severity: medium
confidence: 0.8
created: 2026-12-01
authors: ["claude-code"]
promoted_by: Kibukx
promoted_by_source: git-config-interactive
promoted_from: candidates/lint-judges-an-act-only-where-a-command-can-clear-it.md
anchors:
  - path: src/scar/model.py
  - path: src/scar/lint.py
  - pattern: "act_judged"
evidence:
  - issue: 442
  - note: "before #442 lint reported act-missing on archived scars; archived is terminal and nothing signs it, so CI stayed red with no command to clear it"
expires:
  condition: "archived stops being terminal, or a command can sign an archived scar"
  review_after: 2027-12-01
status: active
---

`downgrade_findings` skips the act checks (unreadable, stale, missing at or
after `signed_from`) for any status whose `act_judged` is false in the
`LIFECYCLE` table. Archived, candidate and template are skipped. This looks
like a hole in the downgrade guard. It is intentional.

An archived scar never fires and is terminal by owner ruling, so no command
can return it to active or sign it. An act error on it could never be cleared:
before #442 the only way to a green CI was to delete the file or edit the
config. A stale act on a scar that never injects protects nothing.

Do not turn `act_judged` on for a status without a path to a signable one.
`tests/test_lifecycle_policy.py` fails when lint judges a status no command
can clear, and when an edge in the table has no command. If archived ever
gains a way back, judge it again and give the error its remedy.

The table lives in `model.py`, not `store.py`, because the store imports lint
and lint reads the table; moving it into the store makes a circular import.
