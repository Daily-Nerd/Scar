"""What a Bash call checked after a firing (#550)."""
from pathlib import Path

import pytest

from scar.near_miss import classify_command


@pytest.mark.parametrize(("command", "kind"), [
    ("rg -n needle .scars/", "search"),
    ("rg --files .scars", "search"),
    ("grep -r -e needle -- .scars/a.md", "search"),
    ("git grep needle -- .scars/a.md", "search"),
    ("find .scars -name '*.md'", "search"),
    ("fd -e md needle .scars", "search"),
    ("cat './.scars/a b.md'", "read"),
    ("head -n 10 .scars/a.md", "read"),
    ("tail -20 .scars/a.md", "read"),
    ("sed -n '1,4p' .scars/a.md", "read"),
    ("less .scars/a.md", "read"),
    ("scar check --overlap .scars/", "scar"),
    ("scar inject --path=.scars/a.md", "scar"),
    ("scar inject --path .scars/a.md", "scar"),
    ("scar lint .scars", "scar"),
])
def test_area_check_requires_a_path_operand(command, kind):
    check = classify_command(command, [".scars/"])
    assert (check.command_class, check.grade, check.path_overlap_count) == (kind, "area_check", 1)


@pytest.mark.parametrize("command", [
    "rg .scars", "rg .scars unrelated", "git grep .scars -- docs",
    "rg -g .scars needle docs", "grep -e .scars docs", "rg --glob=.scars needle",
    "fd .scars docs", "find docs -name .scars", "sed -n .scars docs",
    "sed -i 's/a/b/' .scars/a.md", "scar inject --content .scars --path docs",
    "scar lint", "scar why .scars", "git add .scars", "cat unrelated > .scars/a.md",
    "cat unrelated && echo .scars", "cat unrelated\nprintf .scars", "cat unrelated # .scars",
    "echo 'rg needle .scars'", "ls .scars", "bat .scars", "cat ''", "cat ../.scars",
])
def test_neither_a_search_term_nor_arbitrary_text_is_a_checked_path(command):
    check = classify_command(command, [".scars/"])
    assert check.grade is None and check.path_overlap_count == 0


def test_overlap_counts_paths_not_matching_anchors_and_accepts_directory_queries():
    check = classify_command("cat src src/a.py docs | head", ["src/a.py", "src/b.py"])
    assert check.grade == "area_check" and check.path_overlap_count == 2
    assert classify_command("cat src", ["srcx/file"]).grade is None


def test_paths_are_relative_to_the_command_cwd_and_must_be_inside_the_repo():
    root = Path("/repo")
    check = classify_command("cat a.py ../src/b.py /repo/src/c.py /other/src/d.py",
                             ["src/"], root=root, cwd=root / "src")
    assert check.path_overlap_count == 3
    assert classify_command("cat src/a.py", ["src/"], root=root, cwd=root / "docs").grade is None


def test_an_echo_is_a_literal_source_even_in_another_command_and_beats_area_check():
    sources = (r"token\s*=", "bad-flag", "")
    check = classify_command("printf bad-flag", [], *sources)
    assert (check.command_class, check.grade, check.path_overlap_count) == ("other", "echo", 0)
    both = classify_command(r"rg 'token\s*=' src", ["src/"], *sources)
    assert (both.command_class, both.grade, both.path_overlap_count) == ("search", "echo", 1)
    assert classify_command("printf 'token ='", [], *sources).grade is None


@pytest.mark.parametrize("command", ["rg 'missing-quote .scars", "cat .scars \\", "", "   "])
def test_unparsed_text_never_gets_a_grade(command):
    check = classify_command(command, [".scars/"], ".scars")
    assert (check.command_class, check.grade, check.path_overlap_count) == ("unparsed", None, 0)
