---
id: 0
type: landmine
title: Plain renderers write through output.console, so a test that swaps the console for a terminal one hides their lines from capsys
severity: medium
confidence: 0.8
created: 2026-12-02
authors: ["claude-code"]
anchors:
  - path: src/scar/output.py
  - pattern: "def _plain_lines"
evidence:
  - issue: 481
expires:
  condition: "the plain renderers stop sharing the console with the terminal renderers"
  review_after: 2027-06-02
status: candidate
---

Since #481 every human command prints through output.say, including the plain
(non-tty) closures. say goes to output.console and soft-wraps, so a pipe still
gets one unwrapped line per call. The parity tests install a forced-terminal
console in a StringIO for the terminal branch; a plain closure called under
that fixture then writes into the StringIO and capsys sees nothing.

A test that wants what a pipe receives must run the closure on a fresh
Console() (file resolved lazily to sys.stdout), as _plain_lines in
tests/test_terminal_plain_parity.py does. Do not "fix" it by making say
bypass the console when stdout is not a tty: that is the bare print this
change removed. A command declares human or machine once at registration
(cli.Channel); output.bind makes say/show refuse a machine command.
