---
id: 0
type: landmine
title: A command with machine_when must refuse through _refuse, an inline output.say is a ChannelError traceback under --json
severity: high
confidence: 0.85
created: 2026-12-03
authors: ["claude-code"]
anchors:
  - path: src/scar/cli.py
evidence:
  - issue: 494
expires:
  condition: "output.say degrades on the machine channel, or _refuse is replaced by a typed result the dispatcher renders"
  review_after: 2027-06-03
status: candidate
---

0.37.2 (#482) bound every command to a declared output channel and made
`output.say` raise `ChannelError` on the machine channel. A command that is
machine only through a flag (`machine_when`: `--json`, `--review-queue`) runs on
the human channel until the flag flips it, so any message a handler writes
inline with `output.say`, or a refusal printed to stderr, crashes with a
traceback exactly when a program asked for JSON (`scar check --json` with no
path, `scar sweep --json` outside a git repository, `scar stats --json --since
bad`). 0.37.1 printed the message; no test ran those paths.

Every error of such a command goes through `_refuse(args, message)`, which reads
the bound channel (`{"error": ...}`, plain for `--review-queue`). Pass
`stderr=True` to keep a message a person has always read on stderr. Do not make
`say` fall back quietly on the machine channel: that hides the bug instead of
fixing it. tests/test_output_channels.py walks every `machine_when` handler for
inline refusals and tests/test_channel_no_store.py runs each command's error
paths with the flag set (#494).
