---
id: 0
type: landmine
title: A command with machine_when must refuse through _refuse, never inline say or a stderr print
severity: high
confidence: 0.85
created: 2026-12-03
authors: ["claude-code"]
anchors:
  - pattern: "def _refuse\(|machine_when="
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
the human channel until the flag flips it, so a refusal written inline breaks in
one of two ways under `--json`.

An inline `output.say` crashes with a `ChannelError` traceback and an empty
stdout (`scar check --json` with no path, `scar sweep --json` outside a git
repository; 0.37.1 printed the message). A refusal printed to stderr does not
crash, but leaves a JSON consumer an empty stdout and no `error` object
(`scar stats --json --since bad`).

Every error of such a command goes through `_refuse(args, message)`, which reads
the bound channel (`{"error": ...}`, plain for `--review-queue`). Pass
`stderr=True` to keep a message a person has always read on stderr. Do not make
`say` fall back quietly on the machine channel: that hides the bug instead of
fixing it. tests/test_output_channels.py walks every `machine_when` handler for
writes outside the render closures, and tests/test_channel_no_store.py runs the
error paths the parser lets through with the flag set (#494).
