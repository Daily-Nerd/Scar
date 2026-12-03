---
id: 36
type: landmine
title: A tool that rewrites a scar's anchors or status must put its evidence note in the same text it writes, or the write gate refuses it
severity: medium
confidence: 0.8
created: 2026-12-01
authors: ["claude-code"]
promoted_by: Kibukx
promoted_by_source: git-config-interactive
promoted_from: candidates/a-scar-rewrite-carries-its-own-note.md
anchors:
  - path: src/scar/store.py
  - path: src/scar/renames.py
  - pattern: "write_active_scar\("
evidence:
  - issue: 311
  - pr: 458
  - note: orphan --fix-renames moved anchors with no record while reanchor and transition each wrote one; each path decided for itself
expires:
  condition: "write_active_scar stops being the one in-place write of a numbered scar"
  review_after: 2027-06-01
status: active
---

Every tool rewrite of what a scar says (its signed record: anchors, title,
severity, type, body; or its status) must leave a dated evidence note. Before
#311 each path chose for itself, and `orphan --fix-renames` chose silence, so
a rename-followed scar read exactly like one authored at the new path.

`store.write_active_scar` now enforces it: a write that changes the record or
the status must keep every evidence entry, in order, and append at least one
that carries the actor stamp `(by <name>, <source>)` (#458). Otherwise it
raises `UnrecordedRewrite` and nothing is written. Two traps for
a new rewrite path:

- Do not write the anchor change and then append the note in a second write.
  The first write is refused. Build anchors and notes as one text
  (`renames.anchor_rewrites_text`, each rewrite tuple carries its note) and
  write once. Signed scars need this anyway: the note must be in the bytes
  written with the new act.
- Add the note through `store.with_evidence_note`, which keeps the file's line
  ending. Before #311 it returned mixed CRLF/LF for a CRLF scar, because the
  parsed body kept its `\r` while `to_text` wrote bare `\n`.

`UnrecordedRewrite` is a bug in Scar, not a user refusal: do not catch it and
report it as one.
