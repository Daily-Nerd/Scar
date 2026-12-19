"""Candidate activity (#536): the writer/reader split in firing_log.py.

Rows about a pending candidate go to their own file, through the one append
primitive the firing log also uses, and no firing-log reader ever sees them.
"""
import json

from scar import firing_log
from scar.firing_log import (CANDIDATE_KIND, append_candidate_activity, append_record,
                             read_candidate_activity, read_firing_log_records)
from scar.hooks import firing_log_path, hook_failures_path


def _row(**extra):
    return {"ts": "2026-12-18T10:00:00", "repo": "/r", "target": "/r/a.py", **extra}


def test_append_record_writes_one_json_line_and_creates_the_parent(tmp_path):
    path = tmp_path / "deep" / "log.jsonl"
    append_record(path, {"a": 1})
    append_record(path, {"b": 2})
    assert path.read_text().splitlines() == ['{"a": 1}', '{"b": 2}']


def test_append_candidate_activity_stamps_kind(tmp_path):
    path = tmp_path / "candidate-activity.jsonl"
    assert append_candidate_activity(path, _row()) is True
    (rec,) = [json.loads(x) for x in path.read_text().splitlines()]
    assert rec["kind"] == CANDIDATE_KIND == "candidate"
    assert rec["target"] == "/r/a.py"


def test_append_candidate_activity_refuses_the_firing_log_path(tmp_path):
    path = firing_log_path()
    assert append_candidate_activity(path, _row()) is False
    assert not path.exists()
    failures = [json.loads(x) for x in hook_failures_path().read_text().splitlines()]
    assert [f["hook"] for f in failures] == ["candidate-activity"]


def test_append_candidate_activity_records_a_failure_and_never_raises(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    # The parent is a regular file, so the append cannot succeed.
    assert append_candidate_activity(blocker / "c.jsonl", _row()) is False
    failures = [json.loads(x) for x in hook_failures_path().read_text().splitlines()]
    assert failures[-1]["hook"] == "candidate-activity"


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
            "CANDIDATE_KIND"} <= set(firing_log.__all__)
