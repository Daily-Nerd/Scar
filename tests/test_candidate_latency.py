"""Latency of the candidate recorder (#536 R12). Reported, not a CI gate.

Run with `uv run pytest tests/test_candidate_latency.py -s` to see the medians.
The test asserts only that the work really happened (one row per run), never a
time: wall clocks on shared CI runners would make a bound flaky, and the number
that matters goes in the PR body.
"""
import io
import json
import statistics
import time

import pytest

from scar.cli import main
from scar.firing_log import candidate_activity_path, read_candidate_activity
from scar.store import init_scars

ACTIVE = """\
---
id: 1
type: fence
title: Sleep is 7s
severity: critical
confidence: 0.9
created: 2026-06-09
authors: [mara]
anchors:
  - path: payments/
evidence:
  - commit: aaa1111
status: active
---

Do not lower the sleep.
"""

CANDIDATE = """\
---
type: fence
title: Candidate {i}
severity: low
confidence: 0.5
created: 2026-12-18
authors: ["claude-code"]
anchors:
  - path: payments/
  - pattern: 'retry{i}.{{0,5}}sleep'
status: candidate
---

Body.
"""

RUNS = 30


def _median_ms(repo, monkeypatch, capsys, n):
    cand = repo / ".scars" / "candidates"
    cand.mkdir(exist_ok=True)
    for old in cand.glob("*.md"):
        old.unlink()
    for i in range(n):
        (cand / f"c{i}.md").write_text(CANDIDATE.format(i=i))
    payload = {"tool_input": {"file_path": str(repo / "payments" / "x.py"),
                              "new_string": "time.sleep(3)"}}
    candidate_activity_path().unlink(missing_ok=True)
    times = []
    for _ in range(RUNS):
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        t0 = time.perf_counter()
        assert main(["hook", "precheck"]) == 0
        times.append((time.perf_counter() - t0) * 1000)
        capsys.readouterr()
    rows = read_candidate_activity(candidate_activity_path())
    assert len(rows) == (RUNS if n else 0)
    return statistics.median(times)


def test_report_recorder_latency(tmp_path, monkeypatch, capsys):
    (tmp_path / ".git").mkdir()
    init_scars(tmp_path)
    (tmp_path / ".scars" / "0001-s.fence.md").write_text(ACTIVE)
    (tmp_path / "payments").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    medians = {n: _median_ms(tmp_path, monkeypatch, capsys, n) for n in (0, 10, 50)}
    base = medians[0]
    with capsys.disabled():
        print("\ncandidate recorder, in-process hooks precheck, median of "
              f"{RUNS} runs (ms): "
              + ", ".join(f"{n} candidates {m:.2f}" for n, m in medians.items())
              + f"; added per candidate at 50: {(medians[50] - base) / 50:.3f}")
    assert set(medians) == {0, 10, 50}
