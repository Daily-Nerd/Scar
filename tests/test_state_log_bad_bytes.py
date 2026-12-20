"""One undecodable byte in a state log must not hide or break any other line.

Every line of a state log stands alone (scar 12, applied to decoding): the
readers decode each line on its own, so a bad line is dropped like a line that
is not JSON, wherever it is and however the log is read.
"""

import json

import pytest

from scar.firing_log import (read_candidate_activity, read_firing_log_records,
                             read_state_lines)

BAD = b'{"n": 99, "s": "\xff\xfe"}'
GOOD = [json.dumps({"n": i}).encode() for i in range(6)]


def _log(path, bad_at):
    lines = list(GOOD)
    if bad_at is not None:
        lines.insert(bad_at, BAD)
    path.write_bytes(b"\n".join(lines) + b"\n")


@pytest.fixture
def log(tmp_path):
    return tmp_path / "firing-log.jsonl"


@pytest.mark.parametrize("bad_at", [0, 3, 6], ids=["start", "middle", "end"])
def test_a_bad_line_hides_no_other_row_on_a_full_read(log, bad_at):
    _log(log, bad_at)
    assert read_firing_log_records(log) == [{"n": i} for i in range(6)]


@pytest.mark.parametrize("bad_at,tail,expected", [
    (0, 3, [3, 4, 5]),     # bad line before the window
    (3, 3, [3, 4, 5]),     # bad line before the window, in the middle
    (6, 3, [4, 5]),        # bad line is the newest line: it takes a slot
    (5, 3, [4, 5]),        # bad line inside the window: it takes a slot
    (3, 100, [0, 1, 2, 3, 4, 5]),
], ids=["before", "middle-before", "newest", "inside", "window-larger-than-log"])
def test_a_bad_line_hides_no_other_row_on_a_tail_read(log, bad_at, tail, expected):
    _log(log, bad_at)
    assert read_firing_log_records(log, tail=tail) == [{"n": i} for i in expected]


def test_candidate_activity_keeps_its_valid_rows(tmp_path):
    path = tmp_path / "candidate-activity.jsonl"
    path.write_bytes(b'{"kind": "candidate", "n": 1}\n' + BAD + b'\n{"kind": "candidate", "n": 2}\n')
    assert read_candidate_activity(path) == [
        {"kind": "candidate", "n": 1}, {"kind": "candidate", "n": 2}]


def test_a_missing_file_and_a_directory_still_read_as_no_records(tmp_path):
    assert read_firing_log_records(tmp_path / "absent.jsonl") == []
    assert read_firing_log_records(tmp_path / "absent.jsonl", tail=3) == []
    (tmp_path / "d").mkdir()
    assert read_firing_log_records(tmp_path / "d") == []
    assert read_firing_log_records(tmp_path / "d", tail=3) == []


def test_a_raw_line_separator_inside_a_row_does_not_split_it(log):
    """Scar writes json.dumps defaults, so U+2028 and U+0085 only appear raw
    from a foreign writer. They are not row boundaries in JSONL."""
    rows = [{"n": 1, "s": "a\u2028b"}, {"n": 2, "s": "x\x85y"}]
    log.write_bytes("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode())
    assert read_firing_log_records(log) == rows
    assert read_firing_log_records(log, tail=1) == rows[1:]
    assert len(read_state_lines(log)) == 2


def test_the_owner_returns_byte_lines_split_on_newline_only(log):
    log.write_bytes(b"a\r\nb\rc\n\n\xffd")
    assert read_state_lines(log) == [b"a", b"b\rc", b"", b"\xffd"]
    assert read_state_lines(log, tail=2) == [b"", b"\xffd"]
    assert read_state_lines(log, tail=0) == []


def test_the_owner_raises_only_for_an_unreadable_file(tmp_path):
    with pytest.raises(OSError):
        read_state_lines(tmp_path / "absent.jsonl")
