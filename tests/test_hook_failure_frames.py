"""A recorded hook failure keeps where it came from (#503).

Hooks fail open on purpose, so the row in hook-failures.jsonl is the only
evidence a crash leaves. A row with type and message but no frame cannot be
traced. Rows written before the fields existed must keep reading, and an
exception that never travelled through a raise has no frame to record: the
key is absent then, never an empty value that looks like data.
"""
import json
import subprocess
from pathlib import Path

import pytest

from scar import hooks
from scar.agent import doctor
from scar.store import init_scars

SRC = Path(__file__).resolve().parent.parent / "src" / "scar"


def _failures():
    path = hooks.hook_failures_path()
    return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    init_scars(tmp_path)
    return tmp_path


def _raise_unhashable():
    return {["a"]: 1}  # the raising line


def _doctor_line(repo):
    (line,) = [ln for ln in doctor(repo) if "internal failure" in ln]
    return line


def test_recorded_failure_carries_the_frame_that_raised(repo):
    try:
        _raise_unhashable()
    except TypeError as exc:
        hooks.record_hook_failure("cascade-hook", exc)
    (row,) = _failures()
    inner = row["frames"][-1]
    assert inner["func"] == "_raise_unhashable"
    assert inner["file"].endswith("test_hook_failure_frames.py")
    assert not inner["file"].startswith("/")  # no absolute home paths
    assert isinstance(inner["line"], int)
    assert row["where"] == f"{inner['file']}:{inner['line']} in _raise_unhashable"
    assert row["scar_version"]


def test_frames_inside_the_package_are_package_relative():
    assert hooks._frame_path(str(SRC / "cascade.py")) == "scar/cascade.py"


def test_frames_are_trimmed_to_the_last_few(repo):
    def deep(n):
        if n == 0:
            raise KeyError("k")
        deep(n - 1)
    try:
        deep(30)
    except KeyError as exc:
        hooks.record_hook_failure("h", exc)
    (row,) = _failures()
    assert len(row["frames"]) == hooks.HOOK_FAILURE_FRAMES_MAX
    assert row["frames"][-1]["func"] == "deep"


def test_an_exception_that_was_never_raised_has_no_frame_keys(repo):
    hooks.record_hook_failure("h", RuntimeError("constructed, not raised"))
    (row,) = _failures()
    assert "where" not in row and "frames" not in row  # absent, not empty


def test_fail_open_row_points_at_the_raising_line(repo):
    def boom():
        raise RuntimeError("simulated internal failure")
    assert hooks.run_fail_open("precheck", boom) == 0
    (row,) = _failures()
    assert row["frames"][-1]["func"] == "boom"


def test_doctor_shows_the_innermost_frame_next_to_the_message(repo):
    hooks.hook_failures_path().write_text(json.dumps(
        {"ts": "2026-12-01T02:12:03", "hook": "cascade-hook", "exc_type": "TypeError",
         "message": "unhashable type: 'list'",
         "where": "scar/cascade.py:42 in _x"}) + "\n")
    line = _doctor_line(repo)
    assert "unhashable type: 'list'" in line
    assert "scar/cascade.py:42 in _x" in line


def test_rows_from_before_the_field_still_read_and_render(repo):
    hooks.hook_failures_path().write_text(json.dumps(
        {"ts": "2026-12-01T02:12:03", "hook": "cascade-hook", "exc_type": "TypeError",
         "message": "old row"}) + "\n")
    assert [r["hook"] for r in hooks._read_hook_failures()] == ["cascade-hook"]
    assert _doctor_line(repo).endswith("old row")


def test_a_malformed_where_does_not_break_doctor(repo):
    hooks.hook_failures_path().write_text(json.dumps(
        {"ts": "2026-12-01T02:12:03", "hook": "h", "exc_type": "E",
         "message": "m", "where": ["not", "a", "string"]}) + "\n")
    assert _doctor_line(repo).endswith("m")
