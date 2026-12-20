"""Latency of push hooks (#545), near misses (#550), origins (#561) and holdout (#563).
Reported, not a CI gate.

Run with `uv run pytest tests/test_disposition_latency.py -s` to see the
medians. Assert the effects of each hook, never a time. Wall clocks on shared
CI runners would make a bound flaky, and the numbers go in the PR body.
"""
import io
import json
import statistics
import time

import pytest

from scar import firing_log, hooks
from scar.cli import main
from scar.store import init_scars
from test_holdout_config import experiment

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


@pytest.mark.parametrize(("label", "config", "session", "arm"), [
    ("no config", None, "example-2", None),
    ("config without experiments", {"candidate_review_after_matches": 5}, "example-2", None),
    ("disabled", {"experiments": {"holdout": [experiment(scars=[1], enabled=False)]}}, "example-2", None),
    ("held out", {"experiments": {"holdout": [experiment(scars=[1])]}}, "example-2", "held_out"),
    ("treated", {"experiments": {"holdout": [experiment(scars=[1])]}}, "example-7", "treated"),
])
def test_report_holdout_latency(tmp_path, monkeypatch, capsys, label, config, session, arm):
    (tmp_path / ".git").mkdir()
    scars = init_scars(tmp_path)
    for i in (1, 2):  # the second reminder is visible in every scenario
        (scars / f"000{i}-s.fence.md").write_text(FENCE.format(i=i))
    (tmp_path / "payments").mkdir()
    monkeypatch.chdir(tmp_path)
    if config is not None:
        (scars / "config.json").write_text(json.dumps(config))
    payload = {"session_id": session, "tool_input": {
        "file_path": str(tmp_path / "payments/x.py"), "new_string": "lower the sleep"}}
    median = _median_ms(monkeypatch, capsys, tmp_path, ["hook", "precheck"], payload)
    (row,) = firing_log.read_firing_log_records(hooks.firing_log_path())
    assert row["holdout"].get("1", {}).get("arm") == arm
    assert sorted(row["scar_ids"]) == ([2] if arm == "held_out" else [1, 2])
    assert not hooks.hook_failures_path().exists()
    with capsys.disabled():
        print(f"\nEdit ({label}, 2 matches), median of {RUNS} runs: {median:.2f} ms")


@pytest.mark.parametrize("matches", [False, True], ids=["clean", "match"])
def test_report_edit_origin_latency(tmp_path, monkeypatch, capsys, matches):
    (tmp_path / ".git").mkdir()
    scars = init_scars(tmp_path)
    armed = FENCE.format(i=1).replace("status: active", r"violation: 'sleep\([0-6]\)'" + "\nstatus: active")
    (scars / "0001-s.fence.md").write_text(armed)
    (tmp_path / "payments").mkdir()
    target = tmp_path / "payments/x.py"
    target.write_text("time.sleep(3)  # vendor")
    monkeypatch.chdir(tmp_path)
    value = 3 if matches else 8
    payload = {"tool_name": "Write", "tool_input": {
        "file_path": str(target), "content": f"time.sleep({value})  # note"}}
    median = _median_ms(monkeypatch, capsys, tmp_path, ["hook", "precheck"], payload)
    (row,) = firing_log.read_firing_log_records(hooks.firing_log_path())
    assert row["armed_ids"] == [1]
    assert row["violation_origin"] == ({"1": "inherited"} if matches else {})
    assert not hooks.hook_failures_path().exists()
    with capsys.disabled():
        print(f"\nWrite (armed rule, match={matches}), median of {RUNS} runs: {median:.2f} ms")


@pytest.mark.parametrize("label,config", [
    ("no config", None),
    ("config without near_miss", {"candidate_review_after_matches": 5}),
    ("near_miss", {"near_miss": {"scars": [1]}}),
])
def test_report_bash_near_miss_latency(tmp_path, monkeypatch, capsys, label, config):
    (tmp_path / ".git").mkdir()
    scars = init_scars(tmp_path)
    (scars / "0001-s.fence.md").write_text(FENCE.format(i=1))
    if config is not None:
        (scars / "config.json").write_text(json.dumps(config))
    (tmp_path / "payments").mkdir()
    monkeypatch.chdir(tmp_path)

    # Keep the same 10,000-line active log in every case. The latest row is
    # a real firing in this session. Everything before it is another session.
    edit = {"session_id": "s", "tool_input": {
        "file_path": str(tmp_path / "payments" / "x.py"), "new_string": "lower the sleep to 3"}}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(edit)))
    assert main(["hook", "precheck"]) == 0
    assert capsys.readouterr().out.strip()
    log = hooks.firing_log_path()
    (firing,) = firing_log.read_firing_log_records(log)
    other = {**firing, "session_key": "0" * 64}
    log.write_text((json.dumps(other) + "\n") * 9_999 + json.dumps(firing) + "\n",
                   encoding="utf-8")

    # This search matches no command anchor, so it emits no advice and the
    # firing log stays fixed. Only the opted-in path writes a near miss.
    payload = json.dumps({"session_id": "s", "cwd": str(tmp_path), "tool_name": "Bash",
                          "tool_input": {"command": "rg retry payments/"}})
    times = []
    for _ in range(RUNS):
        monkeypatch.setattr("sys.stdin", io.StringIO(payload))
        t0 = time.perf_counter()
        assert main(["hook", "precheck-command"]) == 0
        times.append((time.perf_counter() - t0) * 1000)
        assert capsys.readouterr() == ("", "")

    assert not hooks.hook_failures_path().exists()
    assert len(firing_log.read_state_lines(log)) == 10_000
    path = firing_log.near_miss_path()
    if config and "near_miss" in config:
        rows = firing_log.read_near_misses(path)
        assert [(row["scar_id"], row["grade"]) for row in rows] == [(1, "area_check")] * RUNS
    else:
        assert not path.exists()
    with capsys.disabled():
        print(f"\nBash ({label}, 10,000-line log), median of {RUNS} runs: "
              f"{statistics.median(times):.2f} ms")
