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
from scar.firing_log import CANDIDATE_KIND, NEAR_MISS_KIND, read_firing_log_records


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


@pytest.mark.parametrize("tail", [None, 500])
def test_non_string_kind_never_hides_the_rest_of_the_log(tmp_path, tail):
    log = tmp_path / "firing-log.jsonl"
    rows = [{"scar_ids": [1]}, {"kind": []}, {"kind": {}}, {"scar_ids": [2]}]
    _write(log, [json.dumps(row) for row in rows])
    assert read_firing_log_records(log, tail=tail) == rows


def test_missing_file_returns_empty(tmp_path):
    assert read_firing_log_records(tmp_path / "absent.jsonl") == []


@pytest.mark.parametrize("tail", [None, 500])
def test_strict_reader_distinguishes_an_absent_log_from_a_read_error(tmp_path, tail):
    log = tmp_path / "firing-log.jsonl"
    assert read_firing_log_records(log, tail=tail, strict=True) == []
    log.mkdir()
    with pytest.raises(OSError):
        read_firing_log_records(log, tail=tail, strict=True)
    assert read_firing_log_records(log, tail=tail) == []


def test_strict_reader_still_skips_malformed_lines(tmp_path):
    log = tmp_path / "firing-log.jsonl"
    log.write_bytes(b'{"n":1}\n\xff\ntruncated\n[]\n{"n":2}')
    assert read_firing_log_records(log, tail=500, strict=True) == [{"n": 1}, {"n": 2}]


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
    """The reader's rule, written the slow independent way. Lines split on
    "\\n" only (so a raw U+2028 or U+0085 inside a row is data), a trailing
    "\\r" is dropped, and every line is decoded on its own: a line that is not
    UTF-8 is dropped like one that is not JSON. This replaces the earlier
    oracle (read everything, str.splitlines(), any bad byte blinds the whole
    read); on logs without those separators and without bad bytes the two
    agree, and tests/test_state_log_pins.py pins that."""
    if tail is not None and tail < 0:
        raise ValueError(f"tail must be non-negative, got {tail}")
    try:
        data = path.read_bytes()
    except OSError:
        return []
    text = data.decode("utf-8", "surrogateescape")
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in lines]
    if tail is not None:
        lines = lines[-tail:] if tail > 0 else []
    rows = []
    for ln in lines:
        try:
            ln.encode("utf-8")  # a surrogate means the line had a bad byte
            rec = json.loads(ln.strip())
        except Exception:
            continue
        if isinstance(rec, dict) and rec.get("kind") not in (CANDIDATE_KIND, NEAR_MISS_KIND):
            rows.append(rec)
    return rows


# Every separator str.splitlines() honours (all but "\\n" are plain data
# now), including the multi-byte ones (\x85 is c2 85, U+2028 is e2 80 a8).
_SEPARATORS = ["\n", "\r\n", "\r", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e",
               "\x85", "\u2028", "\u2029"]
_FILLER = ["", " ", "   ", "\t", "null", "[]", "42", '"s"', "not json",
           '{"truncated": ', "\u00e9", "\u65e5\u672c", "\U0001f600",
           "x" * 40]


def _row(rng: random.Random) -> str:
    kind = rng.random()
    if kind < 0.1:
        tag = rng.choice([CANDIDATE_KIND, NEAR_MISS_KIND, [], {}])
        return json.dumps({"kind": tag, "n": rng.randrange(99)})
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
    data = "".join(parts).encode("utf-8")
    for _ in range(rng.choice([0, 0, 1, 2, 3])):  # bytes that are not UTF-8
        at = rng.randrange(0, len(data) + 1)
        data = data[:at] + rng.choice([b"\xff", b"\xc2", b"\xe2\x80", b"\x80"]) + data[at:]
    return data


TAILS = [None, 0, 1, 2, 3, 4, 7, 50]


@pytest.mark.parametrize("block", [1, 3, 8, 64 * 1024])
def test_tail_read_matches_the_old_algorithm(tmp_path, monkeypatch, block):
    """Property test, 400 generated logs per block size x every tail value.

    Input space: 0 to 13 segments, each a JSON row (some with mixed kinds,
    some with raw U+2028 / U+0085 / emoji inside strings) or filler (blank,
    whitespace, null, arrays, truncated JSON, non-ASCII), each followed by
    any one of the 11 separators str.splitlines() honours or no separator
    (only "\\n" ends a line now); the trailing separator is dropped half the
    time; CRLF pairs occur, so a pair can straddle a block edge; 0 to 3 bytes
    that are not UTF-8 (a lone 0xff, 0xc2, 0x80, a cut multi-byte sequence)
    are spliced in at random offsets, so they land at the start, middle and
    inside the tail window, and can cut a multi-byte character; block sizes
    1, 3 and 8 force every boundary case, 64 KiB is the shipped size. Tails: None, 0,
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


def _limit_log_reads(monkeypatch, log, byte_limit):
    """Fail as soon as the reader crosses the budget, even with one-byte blocks."""
    consumed = 0
    real_open = Path.open

    def counting_open(self, *args, **kwargs):
        f = real_open(self, *args, **kwargs)
        if self != log:
            return f
        real_read = f.read

        def counted_read(n=-1):
            nonlocal consumed
            data = real_read(n)
            consumed += len(data)
            assert consumed <= byte_limit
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


def test_tail_read_does_not_read_the_whole_file(tmp_path, monkeypatch):
    """The point of the change: the bytes read are bounded by the tail, not
    by the size of the log. 20,000 rows is about a megabyte."""
    log = tmp_path / "firing-log.jsonl"
    _write(log, [json.dumps({"n": i, "pad": "p" * 40}) for i in range(20_000)])
    assert log.stat().st_size > 1_000_000
    _limit_log_reads(monkeypatch, log, 128 * 1024)
    records = read_firing_log_records(log, tail=3)

    assert [r["n"] for r in records] == [19_997, 19_998, 19_999]


@pytest.mark.parametrize("ending", [b"", b"\n"])
@pytest.mark.parametrize("block", [1, 11, 64 * 1024])
def test_tail_stops_at_the_start_of_the_requested_rows(tmp_path, monkeypatch, ending, block):
    """An unterminated last row still counts toward the 500-line window."""
    monkeypatch.setattr(firing_log, "_TAIL_BLOCK", block)
    log = tmp_path / "firing-log.jsonl"
    rows = [{"n": i} for i in range(500)]
    suffix = b"\n".join(json.dumps(row).encode() for row in rows) + ending
    log.write_bytes(b'{"pad":"' + b"x" * 1_000_000 + b'"}\n' + suffix)
    # One extra byte for the preceding newline, plus at most block - 1 bytes
    # of the long row in the block that contains that newline.
    _limit_log_reads(monkeypatch, log, len(suffix) + block)
    assert read_firing_log_records(log, tail=500) == rows


def test_tail_zero_reads_no_bytes_and_negative_tail_is_still_refused(tmp_path):
    log = tmp_path / "absent.jsonl"
    assert read_firing_log_records(log, tail=0) == []
    with pytest.raises(ValueError):
        read_firing_log_records(log, tail=-1)
