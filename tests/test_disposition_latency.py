"""Latency of the two push hooks around the disposition refactor (#545).
Reported, not a CI gate.

Run with `uv run pytest tests/test_disposition_latency.py -s` on `main` and on
the branch to see the medians. This file imports nothing from the refactor, so
the same file runs unchanged on both. It asserts only that the work really
happened (every run produced output), never a time: wall clocks on shared CI
runners would make a bound flaky, and the numbers go in the PR body.
"""
import io
import json
import statistics
import time

from scar.cli import main
from scar.store import init_scars

FENCE = """\
---
id: {i}
type: fence
title: Sleep is 7s {i}
severity: critical
confidence: 0.9
created: 2026-06-09
authors: [mara]
anchors:
  - path: payments/
  - pattern: "lower.{{0,10}}sleep"
evidence:
  - commit: aaa1111
status: active
---

Do not lower the sleep.
"""

PATH_ONLY = FENCE.replace('  - pattern: "lower.{0,10}sleep"\n', "")

COMMAND = """\
---
id: 9
type: deadend
title: Bare uv sync strips extras
severity: high
confidence: 0.9
created: 2026-07-30
authors: ["kib"]
anchors:
  - command: "uv sync(?!.* --all-extras)"
evidence:
  - issue: 175
status: active
---

Always run uv sync --all-extras.
"""

RUNS = 30


def _median_ms(monkeypatch, capsys, tmp_path, argv, payload):
    times = []
    for i in range(RUNS):
        # a fresh state dir per run: no cooldown, every run takes the same path
        monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / f"state{i}"))
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        t0 = time.perf_counter()
        assert main(argv) == 0
        times.append((time.perf_counter() - t0) * 1000)
        assert capsys.readouterr().out.strip()
    return statistics.median(times)


def test_report_hook_latency(tmp_path, monkeypatch, capsys):
    (tmp_path / ".git").mkdir()
    init_scars(tmp_path)
    for i in range(1, 4):
        (tmp_path / ".scars" / f"000{i}-s.fence.md").write_text(FENCE.format(i=i))
    (tmp_path / ".scars" / "0004-p.fence.md").write_text(PATH_ONLY.format(i=4))
    (tmp_path / ".scars" / "0009-u.deadend.md").write_text(COMMAND)
    (tmp_path / "payments").mkdir()
    monkeypatch.chdir(tmp_path)
    edit = {"tool_input": {"file_path": str(tmp_path / "payments" / "x.py"),
                           "new_string": "lower the sleep to 3"}}
    command = {"tool_input": {"command": "uv sync"}, "cwd": str(tmp_path)}
    pre = _median_ms(monkeypatch, capsys, tmp_path, ["hook", "precheck"], edit)
    cmd = _median_ms(monkeypatch, capsys, tmp_path, ["hook", "precheck-command"], command)
    with capsys.disabled():
        print(f"\nhook precheck (4 matches), median of {RUNS} runs: {pre:.2f} ms; "
              f"hook precheck-command (1 match): {cmd:.2f} ms")
