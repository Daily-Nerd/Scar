r"""`_strip_inline_comment` is linear and returns what the old regex returned (#532).

`re.sub(r"\s+#.*$", ...)` retries from every whitespace character of a long
run, so a value of 60,000 spaces cost seconds. The scan that replaced it must
agree with that regex on every input; the regex stays here as the oracle.
"""
import random
import re
import sys
import time
from pathlib import Path

import pytest

from scar.model import Scar, _strip_inline_comment, parse_scar_text

sys.path.insert(0, str(Path(__file__).resolve().parent))
from parity import snapshot  # noqa: E402

corpus = snapshot.sibling("corpus")


def old(value: str) -> str:
    if '"' not in value and "'" not in value:
        value = re.sub(r"\s+#.*$", "", value).rstrip()
    return value


ALPHABET = ["a", "b", " ", " ", "\t", "#", "#", "\n", "\r", "\x0b", "\x0c", "\x1c", "\x85",
            "\xa0", "\u2003", "\u3000", '"', "'", ":", "\u200b"]


def test_agrees_with_the_regex_over_random_strings():
    rng = random.Random(532)
    for _ in range(60000):
        value = "".join(rng.choice(ALPHABET) for _ in range(rng.randint(0, 14)))
        assert _strip_inline_comment(value) == old(value), repr(value)


def test_agrees_with_the_regex_over_every_value_in_the_corpus():
    seen = 0
    for case in corpus.build_cases():
        for line in case.text.split("\n"):
            for value in {line, line.partition(":")[2], line.partition(": ")[2],
                          line.strip().lstrip("-").strip()}:
                assert _strip_inline_comment(value) == old(value), repr(value)
                seen += 1
    assert seen > 3000


@pytest.mark.parametrize("value", ["", " ", "#", " #", "a #", "a  # b", "a #b # c", "a#b", "a\n# b",
                                   "a #b\n", "a #b\nc", "a #b\n\n", "a\t#x", "a\u00a0#x", "a #\n"])
def test_the_edges(value):
    assert _strip_inline_comment(value) == old(value)


def test_a_long_run_of_blanks_is_linear():
    n = 60000
    for text in (" " * n + "x", "a" + " " * n + "b", "a" + " " * n, " #" * (n // 2), "a" + " \t" * n + "#c"):
        t = time.perf_counter()
        _strip_inline_comment(text)
        assert time.perf_counter() - t < 0.2, repr(text[:6])


def test_a_value_of_60000_spaces_parses_and_writes_in_well_under_a_second():
    n = 60000
    front = ("id: 7\ntype: deadend\ntitle: T\nseverity: a" + " " * n + "b\ncreated: 2026-01-01\n"
             "anchors:\n  - path: src/a.py\nevidence:\n  - note: a" + " " * n + "b\nstatus: active\n")
    t = time.perf_counter()
    scar = parse_scar_text(f"---\n{front}---\n\nBody.\n")
    parsed = time.perf_counter() - t
    t = time.perf_counter()
    text = scar.to_text()
    written = time.perf_counter() - t
    assert isinstance(scar, Scar) and parse_scar_text(text).severity == scar.severity
    assert parsed < 1.0 and written < 1.0, (parsed, written)
