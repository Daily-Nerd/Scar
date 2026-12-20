"""The proposed text can repeat a violation that was already there (#561)."""
import pytest

from scar import installer, match
from scar.model import Scar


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


def test_prior_source_covers_every_installed_edit_tool():
    tools = {tool for h in installer.HOOKS + installer.CODEX_HOOKS
             if h["event"] == "PreToolUse" for tool in h["matcher"].split("|")
             if tool != "Bash"}
    tools.update(event for event in installer.CASCADE_EVENTS
                 if event.startswith("pre_") and event != "pre_run_command")
    assert set(match.ORIGIN_SOURCE) == tools
    assert match.ORIGIN_SOURCE == {
        "Edit": "old_string", "MultiEdit": "old_string", "Write": "disk",
        "apply_patch": "disk", "NotebookEdit": "unknown", "pre_write_code": "unknown",
    }


@pytest.fixture
def firing(tmp_path):
    return [(tmp_path / f"{i}.md", Scar(id=i, path_anchors=["src/"], violation=pattern))
            for i, pattern in enumerate(("token", r"limit=\d+", ""), 1)]


@pytest.mark.parametrize(("path", "text", "ids"), [
    ("src/file", "token", {2, 3}),  # another scar's match
    ("src/file", "token", set()),
    ("src/file", "nothing", {1, 2, 3}),
    ("src/file", "x" * match.MAX_ANCHOR_SCAN + "token", {1}),
    ("docs/file", "token", {1}),  # no path anchor
    ("1.md", "token", {1}),  # the scar itself
], ids=["not-shown", "no-ids", "no-hit", "beyond-cap", "not-armed-here", "own-file"])
def test_no_eligible_written_match_means_no_prior_read(
        firing, tmp_path, monkeypatch, path, text, ids):
    def unexpected(*args, **kwargs):
        pytest.fail("looked at the prior before a relevant written match")

    if path == "1.md":
        firing[0][1].path_anchors = [path]
    monkeypatch.setattr(match, "_read_source", unexpected)
    monkeypatch.setattr(match, "classify_origin", unexpected)
    assert match.violation_origins(firing, tmp_path, path, text, tmp_path / path, ids) == {}


def test_one_prior_read_for_all_matched_rules(firing, tmp_path, monkeypatch):
    path = tmp_path / "src/file"
    path.parent.mkdir()
    path.write_text("token limit=4")
    calls = []
    read = match._read_source

    def spy(filename, **kwargs):
        calls.append(filename)
        return read(filename, **kwargs)

    monkeypatch.setattr(match, "_read_source", spy)
    result = match.violation_origins(firing, tmp_path, "src/file", "token limit=3", path, {1, 2})
    assert result == {"1": "inherited", "2": "introduced"}
    assert calls == [str(path)]


def test_missing_is_empty_but_unreadable_or_nonregular_is_unknown(firing, tmp_path):
    path = tmp_path / "src/file"
    path.parent.mkdir()

    def origin():
        return match.violation_origins(firing, tmp_path, "src/file", "token", path, {1})

    assert origin() == {"1": "introduced"}
    path.write_bytes(b"\xff")
    assert origin() == {"1": "unknown"}
    path.unlink()
    path.mkdir()
    assert origin() == {"1": "unknown"}


def test_prior_sample_is_bounded_without_truncating_symbol_source(tmp_path):
    path = tmp_path / "sample"
    sample = "\u00e9" * match.MAX_ANCHOR_SCAN
    path.write_text(sample + "suffix", encoding="utf-8")
    assert match._read_source(str(path), before_edit=True) == sample
    assert match._read_source(str(path)) == sample + "suffix"
