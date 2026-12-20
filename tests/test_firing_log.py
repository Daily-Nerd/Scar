"""The one shared firing-log reader (landmine #12).

The log is appended best-effort from a fail-open hook, so ANY JSON shape can
land on a line. Every reader used to carry its own copy of the guarding; these
tests pin the single implementation both readers now call.
"""

import json
import random
from pathlib import Path

import pytest

from scar import firing_log
from scar.firing_log import CANDIDATE_KIND, _parse_lines, read_firing_log_records


def _write(path, lines):
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_keeps_only_dict_records(tmp_path):
    """null, arrays and numbers all parse as valid JSON, then crash at
    rec.get(). They must be dropped, not merely survived by a try block."""
    log = tmp_path / "firing-log.jsonl"
    _write(log, [
        json.dumps({"repo": "a", "scar_ids": [1]}),
        "null",
        "[]",
        "42",
        '"a bare string"',
        json.dumps({"repo": "b", "scar_ids": [2]}),
    ])

    records = read_firing_log_records(log)

    assert records == [{"repo": "a", "scar_ids": [1]},
                       {"repo": "b", "scar_ids": [2]}]


def test_skips_malformed_json(tmp_path):
    log = tmp_path / "firing-log.jsonl"
    _write(log, [
        json.dumps({"repo": "a"}),
        '{"repo": "truncated"',
        "not json at all",
        json.dumps({"repo": "b"}),
    ])

    assert read_firing_log_records(log) == [{"repo": "a"}, {"repo": "b"}]


def test_skips_blank_lines(tmp_path):
    log = tmp_path / "firing-log.jsonl"
    _write(log, [json.dumps({"repo": "a"}), "", "   ", json.dumps({"repo": "b"})])

    assert read_firing_log_records(log) == [{"repo": "a"}, {"repo": "b"}]


def test_missing_file_returns_empty(tmp_path):
    assert read_firing_log_records(tmp_path / "absent.jsonl") == []


def test_tail_keeps_only_the_newest_lines(tmp_path):
    """The tail cap is line-count based and applied BEFORE parsing, so a
    malformed line still consumes one of the N slots (it counts toward the
    total, exactly as gc truncation counts it)."""
    log = tmp_path / "firing-log.jsonl"
    _write(log, [json.dumps({"n": i}) for i in range(10)])

    records = read_firing_log_records(log, tail=3)

    assert records == [{"n": 7}, {"n": 8}, {"n": 9}]


def test_tail_larger_than_the_log_returns_everything(tmp_path):
    log = tmp_path / "firing-log.jsonl"
    _write(log, [json.dumps({"n": 0}), json.dumps({"n": 1})])

    assert read_firing_log_records(log, tail=500) == [{"n": 0}, {"n": 1}]


def test_tail_of_zero_returns_nothing(tmp_path):
    """Guard the slice-math trap the scar names: lines[-0:] is the WHOLE list,
    so a zero tail must be special-cased rather than sliced."""
    log = tmp_path / "firing-log.jsonl"
    _write(log, [json.dumps({"n": 0}), json.dumps({"n": 1})])

    assert read_firing_log_records(log, tail=0) == []


def test_unreadable_log_returns_empty_and_never_raises(tmp_path):
    """The reader is called from a fail-open hook. An unreadable log must
    degrade to 'no records', never escape into the caller."""
    log = tmp_path / "firing-log.jsonl"
    log.mkdir()  # a directory where a file is expected: read_text raises

    assert read_firing_log_records(log) == []


def test_undecodable_bytes_return_empty(tmp_path):
    log = tmp_path / "firing-log.jsonl"
    log.write_bytes(b"\xff\xfe not utf-8\n")

    assert read_firing_log_records(log) == []


@pytest.mark.parametrize("tail", [-1, -50])
def test_negative_tail_is_refused(tmp_path, tail):
    """A negative tail would slice from the front and silently return the
    OLDEST rows, which is the opposite of what every caller wants."""
    log = tmp_path / "firing-log.jsonl"
    _write(log, [json.dumps({"n": 0}), json.dumps({"n": 1})])

    with pytest.raises(ValueError):
        read_firing_log_records(log, tail=tail)


# ---------------------------------------------------------------------------
# tail=N reads from the end of the file (slice 1c) and returns what the old
# read-everything-then-slice algorithm returned, for every input.
# ---------------------------------------------------------------------------

def _oracle(path: Path, tail: int | None) -> list[dict]:
    """The algorithm read_firing_log_records had before the seek-from-end
    read, kept verbatim as the oracle. Do not 'simplify' it."""
    if tail is not None and tail < 0:
        raise ValueError(f"tail must be non-negative, got {tail}")
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return []
    lines = text.splitlines()
    if tail is not None:
        lines = lines[-tail:] if tail > 0 else []
    return [rec for rec in _parse_lines(lines) if rec.get("kind") != CANDIDATE_KIND]


# Every separator str.splitlines() honours, plus the multi-byte ones whose
# bytes are not ASCII (\x85 is c2 85, U+2028 is e2 80 a8).
_SEPARATORS = ["\n", "\r\n", "\r", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e",
               "\x85", "\u2028", "\u2029"]
_FILLER = ["", " ", "   ", "\t", "null", "[]", "42", '"s"', "not json",
           '{"truncated": ', "\u00e9", "\u65e5\u672c", "\U0001f600",
           "x" * 40]


def _row(rng: random.Random) -> str:
    kind = rng.random()
    if kind < 0.1:
        return json.dumps({"kind": CANDIDATE_KIND, "n": rng.randrange(99)})
    # ensure_ascii=False puts raw non-ASCII, and raw U+2028, inside values.
    payload = {"n": rng.randrange(1000),
               "s": rng.choice(["", "a", "\u00e9\u65e5", "\u2028", "\x85",
                                "\U0001f600", "q" * rng.randrange(0, 30)])}
    return json.dumps(payload, ensure_ascii=rng.random() < 0.5)


def _random_log(rng: random.Random) -> bytes:
    parts: list[str] = []
    for _ in range(rng.randrange(0, 14)):
        parts.append(_row(rng) if rng.random() < 0.6 else rng.choice(_FILLER))
        parts.append(rng.choice(_SEPARATORS) if rng.random() < 0.85
                     else rng.choice(_FILLER))
    if rng.random() < 0.5 and parts:
        parts.pop()  # often no trailing separator
    return "".join(parts).encode("utf-8")


TAILS = [None, 0, 1, 2, 3, 4, 7, 50]


@pytest.mark.parametrize("block", [1, 3, 8, 64 * 1024])
def test_tail_read_matches_the_old_algorithm(tmp_path, monkeypatch, block):
    """Property test, 400 generated logs per block size x every tail value.

    Input space: 0 to 13 segments, each a JSON row (some of kind candidate,
    some with raw U+2028 / U+0085 / emoji inside strings) or filler (blank,
    whitespace, null, arrays, truncated JSON, non-ASCII), each followed by
    any one of the 11 separators str.splitlines() honours or no separator;
    the trailing separator is dropped half the time; CRLF pairs and lone CR
    occur, so a pair can straddle a block edge; block sizes 1, 3 and 8
    force every boundary case, 64 KiB is the shipped size. Tails: None, 0,
    1, 2, 3, 4, 7 and 50 (larger than any log here).
    """
    monkeypatch.setattr(firing_log, "_TAIL_BLOCK", block)
    rng = random.Random(550)
    log = tmp_path / "firing-log.jsonl"
    for _ in range(400):
        log.write_bytes(_random_log(rng))
        for tail in TAILS:
            assert read_firing_log_records(log, tail=tail) == _oracle(log, tail), (
                log.read_bytes(), tail, block)


def test_tail_read_matches_when_one_line_is_longer_than_the_block(tmp_path):
    log = tmp_path / "firing-log.jsonl"
    big = json.dumps({"n": 1, "pad": "z" * 300_000})
    _write(log, [json.dumps({"n": 0}), big, json.dumps({"n": 2}), big,
                 json.dumps({"n": 3})])
    for tail in TAILS:
        assert read_firing_log_records(log, tail=tail) == _oracle(log, tail)


def test_tail_read_does_not_read_the_whole_file(tmp_path, monkeypatch):
    """The point of the change: the bytes read are bounded by the tail, not
    by the size of the log. 20,000 rows is about a megabyte."""
    log = tmp_path / "firing-log.jsonl"
    _write(log, [json.dumps({"n": i, "pad": "p" * 40}) for i in range(20_000)])
    size = log.stat().st_size
    assert size > 1_000_000

    consumed = []
    real_open = Path.open

    def counting_open(self, *args, **kwargs):
        f = real_open(self, *args, **kwargs)
        if self != log:
            return f
        real_read = f.read

        def counted_read(n=-1):
            data = real_read(n)
            consumed.append(len(data))
            return data

        class Spy:
            def __getattr__(self, name):
                return getattr(f, name)

            def __enter__(self):
                f.__enter__()
                return self

            def __exit__(self, *exc):
                return f.__exit__(*exc)

            read = staticmethod(counted_read)

        return Spy()

    monkeypatch.setattr(Path, "open", counting_open)

    records = read_firing_log_records(log, tail=3)

    assert [r["n"] for r in records] == [19_997, 19_998, 19_999]
    assert sum(consumed) <= 128 * 1024, (sum(consumed), size)


def test_tail_zero_reads_no_bytes_and_negative_tail_is_still_refused(tmp_path):
    log = tmp_path / "absent.jsonl"
    assert read_firing_log_records(log, tail=0) == []
    with pytest.raises(ValueError):
        read_firing_log_records(log, tail=-1)


def test_a_tail_window_that_is_not_utf8_reads_as_no_records(tmp_path):
    log = tmp_path / "firing-log.jsonl"
    log.write_bytes(b'{"n": 1}\n\xff\xfe not utf-8\n')
    assert read_firing_log_records(log, tail=2) == []
    assert read_firing_log_records(log, tail=2) == _oracle(log, 2)


def test_undecodable_bytes_before_the_window_do_not_hide_the_tail(tmp_path):
    """The one documented difference from the read-everything algorithm: it
    returned no records for a log with a bad byte ANYWHERE, so a single
    corrupt old line blinded every tail reader. A bounded read cannot see
    bytes it does not read, and the rows inside the window are well formed."""
    log = tmp_path / "firing-log.jsonl"
    log.write_bytes(b'\xff\xfe corrupt\n{"n": 1}\n{"n": 2}\n')
    assert read_firing_log_records(log, tail=2) == [{"n": 1}, {"n": 2}]
    assert read_firing_log_records(log) == []  # no tail: unchanged
