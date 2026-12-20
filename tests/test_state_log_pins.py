"""Characterization of how every state-log reader treats a VALID log.

Written before the readers were unified under one byte-level owner
(firing_log.read_state_lines). Every expectation here held on the code before
that change and must keep holding after it: the change widens what is read on
a log that has a bad byte, it does not move a result on a good one.
"""

import json

import pytest

from scar import gc, hooks
from scar.firing_log import read_candidate_activity, read_firing_log_records
from scar.store import ScarStore, init_scars


def _rows(*ns):
    return [{"n": n} for n in ns]


LOG_LINES = [
    json.dumps({"n": 0}),
    "",
    "   ",
    "null",
    "[]",
    "not json",
    json.dumps({"n": 1, "kind": "candidate"}),
    json.dumps({"n": 2}),
    '{"truncated": ',
    json.dumps({"n": 3, "s": "\u00e9\u65e5"}),
    json.dumps({"n": 4}),
]


@pytest.fixture
def log(tmp_path):
    return tmp_path / "firing-log.jsonl"


@pytest.mark.parametrize("terminator", ["\n", "\r\n", ""])
def test_firing_log_full_read_on_a_valid_log(log, terminator):
    sep = "\r\n" if terminator == "\r\n" else "\n"
    log.write_bytes((sep.join(LOG_LINES) + terminator).encode("utf-8"))
    assert read_firing_log_records(log) == [
        {"n": 0}, {"n": 2}, {"n": 3, "s": "\u00e9\u65e5"}, {"n": 4}]


@pytest.mark.parametrize("tail,expected", [
    (0, []),
    (1, [{"n": 4}]),
    (2, [{"n": 3, "s": "\u00e9\u65e5"}, {"n": 4}]),
    (3, [{"n": 3, "s": "\u00e9\u65e5"}, {"n": 4}]),  # the truncated line takes a slot
    (4, [{"n": 2}, {"n": 3, "s": "\u00e9\u65e5"}, {"n": 4}]),
    (7, [{"n": 2}, {"n": 3, "s": "\u00e9\u65e5"}, {"n": 4}]),  # n=1 is a candidate row
    (500, [{"n": 0}, {"n": 2}, {"n": 3, "s": "\u00e9\u65e5"}, {"n": 4}]),
])
@pytest.mark.parametrize("terminator", ["\n", ""])
def test_firing_log_tail_on_a_valid_log(log, tail, expected, terminator):
    log.write_bytes(("\n".join(LOG_LINES) + terminator).encode("utf-8"))
    assert read_firing_log_records(log, tail=tail) == expected


def test_candidate_activity_on_a_valid_log(tmp_path):
    path = tmp_path / "candidate-activity.jsonl"
    path.write_text("\n".join([
        json.dumps({"kind": "candidate", "n": 1}), "", "garbage", "[1]",
        json.dumps({"n": 2}),  # no kind: never a candidate row
        json.dumps({"kind": "candidate", "n": 3}),
    ]) + "\n", encoding="utf-8")
    assert read_candidate_activity(path) == [
        {"kind": "candidate", "n": 1}, {"kind": "candidate", "n": 3}]


def test_candidate_activity_missing_or_a_directory_is_empty(tmp_path):
    assert read_candidate_activity(tmp_path / "absent.jsonl") == []
    (tmp_path / "d.jsonl").mkdir()
    assert read_candidate_activity(tmp_path / "d.jsonl") == []


# ---- gc ---------------------------------------------------------------------

def test_truncation_keeps_the_last_lines_byte_for_byte(log):
    lines = [f'{{"n": {i}}}' for i in range(10)]
    log.write_bytes(("\n".join(lines) + "\n").encode())
    assert gc.truncate_firing_log(log, 3) == 7
    assert log.read_bytes() == b'{"n": 7}\n{"n": 8}\n{"n": 9}\n'


def test_truncation_counts_blank_and_malformed_lines_and_adds_the_final_newline(log):
    log.write_bytes(b'{"n": 1}\n\nnot json\n{"n": 4}')
    assert gc.truncate_firing_log(log, 2) == 2
    assert log.read_bytes() == b'not json\n{"n": 4}\n'


def test_truncation_to_zero_empties_the_file(log):
    log.write_bytes(b'{"n": 1}\n{"n": 2}\n')
    assert gc.truncate_firing_log(log, 0) == 2
    assert log.read_bytes() == b""


def test_truncation_at_or_under_the_cap_writes_nothing(log):
    log.write_bytes(b'{"n": 1}\n{"n": 2}')
    before = log.stat().st_mtime_ns
    assert gc.truncate_firing_log(log, 2) == 0
    assert gc.truncate_firing_log(log, 99) == 0
    assert log.read_bytes() == b'{"n": 1}\n{"n": 2}'
    assert log.stat().st_mtime_ns == before


def test_truncation_dry_run_reports_and_writes_nothing(log):
    log.write_bytes(b"a\nb\nc\n")
    assert gc.truncate_firing_log(log, 1, dry_run=True) == 2
    assert log.read_bytes() == b"a\nb\nc\n"


def test_truncation_of_an_absent_log_is_zero(tmp_path):
    assert gc.truncate_firing_log(tmp_path / "absent.jsonl", 5) == 0


def test_truncation_of_a_crlf_log_writes_lf_lines(log):
    log.write_bytes(b"a\r\nb\r\nc\r\n")
    assert gc.truncate_firing_log(log, 2) == 1
    assert log.read_bytes() == b"b\nc\n"


def test_fp_log_report_counts_lines(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    init_scars(root)
    store = ScarStore.discover(root)
    path = tmp_path / "fp-log.txt"
    path.write_text("a\n\nb\nc", encoding="utf-8")
    assert gc.fp_log_report(store, path)["lines"] == 4


# ---- hook-failure and malformed-payload logs ---------------------------------

def test_hook_log_rows_on_a_valid_log(tmp_path):
    path = tmp_path / "hook-failures.jsonl"
    path.write_text("\n".join([
        json.dumps({"hook": "a"}), "", "garbage", "[1]", "null",
        json.dumps({"hook": "b", "m": "\u00e9"}),
    ]), encoding="utf-8")
    assert hooks._read_log_rows(path) == [{"hook": "a"}, {"hook": "b", "m": "\u00e9"}]
    assert hooks._read_log_rows(tmp_path / "absent.jsonl") == []


def test_hook_log_halves_when_over_the_cap(tmp_path, monkeypatch):
    path = tmp_path / "hook-failures.jsonl"
    monkeypatch.setattr(hooks, "HOOK_FAILURE_LOG_MAX_BYTES", 200)
    for i in range(30):
        hooks._append_capped_row(path, {"i": i, "pad": "x" * 10})
    rows = hooks._read_log_rows(path)
    assert rows and rows[-1] == {"i": 29, "pad": "x" * 10}
    assert [r["i"] for r in rows] == list(range(rows[0]["i"], 30))
    assert path.stat().st_size <= 200 + len(json.dumps({"i": 29, "pad": "x" * 10})) + 1
    assert path.read_bytes().endswith(b"\n")
