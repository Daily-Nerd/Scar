---
id: 0
type: landmine
title: A Bash check can see its own firing in the log and count it as a prior reminder
severity: high
confidence: 0.95
created: 2026-12-19
authors: ["codex"]
anchors:
  - path: src/scar/near_miss.py
  - path: src/scar/hooks.py
evidence:
  - issue: 550
expires:
  condition: "Bash observations use a snapshot that cannot include the current call or a second delivery of it"
  review_after: 2027-06-19
status: candidate
---

The command hook writes its firing before it checks the log for prior
reminders (#550). A search can itself match a command anchor. Counting
its fresh row as an earlier reminder fabricates a response to advice
the agent had not seen when it chose the command.

Exclude the current call id, including delivery through a second hook.
Without an id, exclude the row just written. A second delivery with no id
cannot be identified. Dropping all zero-second ages loses genuine
checks after a separate edit in the same second. Dropping the last line
blindly loses unrelated firings when the write failed or another hook
appended. Test both paths in tests/test_near_miss.py.
