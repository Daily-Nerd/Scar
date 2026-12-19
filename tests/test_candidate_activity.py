"""Candidate activity (#536): the writer/reader split in firing_log.py.

Rows about a pending candidate go to their own file, through the one append
primitive the firing log also uses, and no firing-log reader ever sees them.
"""
import json

import pytest

from scar import firing_log
from scar.firing_log import (CANDIDATE_KIND, append_candidate_activity, append_record,
                             candidate_activity_path, read_candidate_activity,
                             read_firing_log_records)
from scar.hooks import hook_failures_path


def _row(**extra):
    return {"ts": "2026-12-18T10:00:00", "repo": "/r", "target": "/r/a.py", **extra}


def test_append_record_writes_one_json_line_and_creates_the_parent(tmp_path):
    path = tmp_path / "deep" / "log.jsonl"
    append_record(path, {"a": 1})
    append_record(path, {"b": 2})
    assert path.read_text().splitlines() == ['{"a": 1}', '{"b": 2}']


def test_candidate_activity_path_is_state_dir_plus_the_file_name(tmp_path, monkeypatch):
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "X"))
    assert candidate_activity_path() == tmp_path / "X" / "candidate-activity.jsonl"


def test_append_candidate_activity_stamps_kind_and_lands_in_the_state_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "X"))
    assert append_candidate_activity(_row()) is True
    path = tmp_path / "X" / "candidate-activity.jsonl"
    (rec,) = [json.loads(x) for x in path.read_text().splitlines()]
    assert rec["kind"] == CANDIDATE_KIND == "candidate"
    assert rec["target"] == "/r/a.py"
    assert not (tmp_path / "X" / "firing-log.jsonl").exists()


def test_append_candidate_activity_follows_a_state_dir_that_moves(tmp_path, monkeypatch):
    for name in ("A", "B"):
        monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / name))
        append_candidate_activity(_row())
    assert (tmp_path / "A" / "candidate-activity.jsonl").exists()
    assert (tmp_path / "B" / "candidate-activity.jsonl").exists()


def test_append_candidate_activity_has_no_path_parameter():
    import inspect
    assert list(inspect.signature(append_candidate_activity).parameters) == ["record"]


def test_append_candidate_activity_raises_on_io_failure_like_the_firing_log_writers(
        tmp_path, monkeypatch):
    """The caller owns fail-open handling (append_record's contract); this
    module records nothing and imports nothing from hooks."""
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setenv("SCAR_STATE_DIR", str(blocker / "sub"))
    with pytest.raises(OSError):
        append_candidate_activity(_row())
    assert not hook_failures_path().exists()


def test_no_state_writes_and_creates_nothing(tmp_path, monkeypatch):
    from scar import state
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("SCAR_STATE_DIR", raising=False)
    monkeypatch.setattr(firing_log, "state_dir", lambda: state.NO_STATE)
    assert candidate_activity_path() == state.NO_STATE / "candidate-activity.jsonl"
    assert append_candidate_activity(_row()) is False
    assert list(home.iterdir()) == []
    assert not (home / ".claude").exists()
    assert not (home / ".scar").exists()


def test_read_candidate_activity_keeps_only_kind_candidate(tmp_path):
    path = tmp_path / "c.jsonl"
    lines = [json.dumps({"kind": "candidate", "n": 1}),
             json.dumps({"n": 2}),                      # missing kind: not a row
             json.dumps({"kind": "other", "n": 3}),
             "not json", "[]", "null", "",
             json.dumps({"kind": "candidate", "n": 4})]
    path.write_text("\n".join(lines) + "\n")
    assert [r["n"] for r in read_candidate_activity(path)] == [1, 4]


def test_read_candidate_activity_on_missing_file_is_empty(tmp_path):
    assert read_candidate_activity(tmp_path / "nope.jsonl") == []


def test_read_firing_log_records_drops_candidate_rows(tmp_path):
    path = tmp_path / "f.jsonl"
    path.write_text("\n".join([json.dumps({"scar_ids": [1]}),
                               json.dumps({"kind": "candidate", "x": 1}),
                               json.dumps({"scar_ids": [2]})]) + "\n")
    assert [r["scar_ids"] for r in read_firing_log_records(path)] == [[1], [2]]


def test_tail_still_counts_lines_not_kept_rows(tmp_path):
    path = tmp_path / "f.jsonl"
    path.write_text("\n".join([json.dumps({"scar_ids": [1]}),
                               json.dumps({"kind": "candidate"}),
                               json.dumps({"scar_ids": [3]})]) + "\n")
    assert [r["scar_ids"] for r in read_firing_log_records(path, tail=2)] == [[3]]


def test_module_exports():
    assert {"append_record", "append_candidate_activity", "read_candidate_activity",
            "candidate_activity_path", "CANDIDATE_KIND"} <= set(firing_log.__all__)


def test_firing_log_does_not_import_hooks():
    import ast
    from pathlib import Path
    tree = ast.parse(Path(firing_log.__file__).read_text(encoding="utf-8"))
    imported = [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    imported += [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    assert not [m for m in imported if "hooks" in m]
