"""The proposed text can repeat a violation that was already there (#561)."""
import pytest

from scar import match


@pytest.mark.parametrize(("written", "prior", "expected"), [
    ("sleep(3)", "", "introduced"),
    ("sleep(3)  # new comment", "sleep(3)  # old comment", "inherited"),
    ("sleep(3)\nsleep(2)", "sleep(3)", "introduced"),
    ("sleep(2)\nsleep(3)", "sleep(3)\nsleep(2)", "inherited"),
    ("sleep(3)\nsleep(3)", "sleep(3)", "inherited"),
    ("SLEEP(3)", "sleep(3)", "introduced"),  # case-insensitive match, exact text
    ("sleep(3)", None, "unknown"),
])
def test_origin_compares_every_distinct_full_match(written, prior, expected):
    # Comparing only the capture group would hide changes outside the digits.
    assert match.classify_origin(r"sleep\(([0-6])\)", written, prior) == expected


def test_origin_bounds_both_texts_before_matching():
    padding = "." * match.MAX_ANCHOR_SCAN
    assert match.classify_origin("[ab]", "a" + padding + "b", "a") == "inherited"
    assert match.classify_origin("a", "a", padding + "a") == "introduced"
    assert match.classify_origin("a", "a", padding[1:] + "a") == "inherited"


def test_origin_accepts_surrogate_text_and_does_not_raise_for_a_bad_pattern():
    assert match.classify_origin(".", "\ud800", "\ud800") == "inherited"
    assert match.classify_origin("[", "a", "a") == "unknown"
