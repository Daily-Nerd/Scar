---
id: 33
type: landmine
title: Cascade's execution_id is one agent turn, and using it as edit_id makes the log reader merge real edits
severity: high
confidence: 0.8
created: 2026-12-01
authors: ["claude-code"]
promoted_by: Kibukx
promoted_by_source: git-config-interactive
promoted_from: candidates/cascade-execution-id-is-not-an-edit-id.md
anchors:
  - path: src/scar/cascade.py
evidence:
  - issue: 310
  - issue: 250
expires:
  condition: "Cascade hook payloads gain a documented per-tool-call identifier"
  review_after: 2027-06-01
violation: "get\(.execution_id"
status: active
---

Windsurf rows carry no `edit_id` (#310). The obvious fill is the Cascade
payload's `execution_id`, and it is wrong. Per the Cascade hook docs it
identifies one agent turn, and a single turn can make several writes or
commands. `trajectory_id` is wider still: the whole conversation.

The coupling is with `cli._dedup_key` (#250). It merges firing-log rows that
share an `edit_id`, repo, target and id lists, because Codex can write the same
call twice through two hook channels. Two real Cascade edits to one file in one
turn that fire the same scar would carry the same `execution_id` and be
collapsed into one row on read, silently deleting a firing.

Leave `edit_id` absent on windsurf rows and let `absent_keys` say so
(`cascade.CALL_SIGNALS`). Only a documented per-call id may fill it.
