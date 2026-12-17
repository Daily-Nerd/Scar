---
id: 0
type: landmine
title: Identical parse over this repo's own .scars corpus does not prove a parser change safe for consumer files
severity: high
confidence: 0.9
created: 2026-12-17
authors: ["claude-code"]
anchors:
  - path: src/scar/model.py
evidence:
  - note: "#528 review: the empty-key fix emptied YAML continuation values (violation, pattern, commit, title on the line after the key) that main parsed; none of those forms exist in this repo's own scars, tests or examples"
expires:
  condition: "the parser stops being line-wise, or a corpus of consumer-shaped fixtures is pinned in tests"
  review_after: 2027-06-17
status: candidate
---

Changing how model.py reads a key's value looks safe when every .md under
.scars/, tests/ and examples/ parses identically before and after. It is not
proof. This repo writes its own scars through the template, so the YAML
continuation forms a consumer's editor produces (the value on the line after
`violation:`, `- pattern:`, `- commit:` or `title:`) are absent here, and the
#528 fix for an empty key silently turned them into empty values.

Before changing `_raw_field`, `_list_items` or `_continuation`, add fixtures for
every continuation form and compare against main's parse of them. A value on
the next line belongs to its key only when that line is indented deeper than
the key's own line; a line at the same or lower indent is another key.
