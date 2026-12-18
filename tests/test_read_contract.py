"""The frontmatter read contract (#532).

An absent key reads as its default. A key that is present but has no readable
value is recorded in `unreadable_fields` and never reads as a default or as the
next line. Each finding of #532 is a test here that fails on 0.40.0.
"""
import ast
import dataclasses
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from parity import snapshot  # noqa: E402

from scar.lint import lint_text  # noqa: E402
from scar.model import Scar, parse_scar_text  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "src" / "scar"

BASE_LINES = [
    "id: 7",
    "type: landmine",
    "title: Do not touch the cache",
    "severity: high",
    "confidence: 0.8",
    "created: 2026-01-01",
    'authors: ["claude-code"]',
    "promoted_by: Alice",
    "anchors:",
    "  - path: src/cache.py",
    '  - pattern: "cache_\\w+"',
    "evidence:",
    "  - commit: abc1234",
    "  - note: something happened",
    "expires:",
    '  condition: "when cache goes"',
    "  review_after: 2027-01-01",
    'violation: "cache_bad"',
    "status: active",
]


def scar_text(*replace: tuple[str, list[str]], lines=None, body="Body.\n") -> str:
    """BASE_LINES with each line that starts with a key replaced by new lines."""
    out = []
    for line in (lines or BASE_LINES):
        for key, new in replace:
            if line.lstrip().lstrip("- ").startswith(key + ":"):
                out += new
                break
        else:
            out.append(line)
    return "---\n" + "\n".join(out) + "\n---\n\n" + body


def read(*replace, **kw) -> Scar:
    return parse_scar_text(scar_text(*replace, **kw))


def test_snapshot_generator_asserts_provenance():
    ok = Path("/x/site-packages/scar/model.py")
    snapshot.assert_provenance(ok, "0.40.0", REPO)  # the released wheel passes
    with pytest.raises(SystemExit):
        snapshot.assert_provenance(REPO / "src" / "scar" / "model.py", "0.40.0", REPO)
    with pytest.raises(SystemExit):
        snapshot.assert_provenance(ok, "0.41.0", REPO)


# --- finding 1: an empty status is not the default ---------------------------

def test_empty_last_status_is_unreadable_not_active():
    s = read(("status", ["status:"]))
    assert "status" in s.unreadable_fields
    assert s.status == ""
    findings = lint_text(scar_text(("status", ["status:"])))
    assert any("status" in f.message and f.level == "error" for f in findings)


def test_absent_status_keeps_default():
    s = read(("status", []))
    assert s.status == "active"
    assert s.unreadable_fields == []


# --- finding 2: an empty key never reads the next line -----------------------

EMPTY_ROWS = [
    ("title", "title:", "title", "title", ""),
    ("severity", "severity:", "severity", "severity", ""),
    ("type", "type:", "type", "type", ""),
    ("violation", "violation:", "violation", "violation", ""),
    ("condition", "  condition:", "condition", "expires_condition", ""),
    ("promoted_by", "promoted_by:", "promoted_by", "promoted_by", ""),
]


@pytest.mark.parametrize("key,line,_k,field,empty", EMPTY_ROWS)
def test_empty_key_does_not_swallow_next_line(key, line, _k, field, empty):
    s = read((key, [line]))
    assert field in s.unreadable_fields
    assert getattr(s, field) == empty
    # the next line is read as its own key, not as this one's value
    assert s.status == "active"


def test_empty_key_leaves_the_next_key_readable():
    s = read(("title", ["title:"]))  # next line is `severity: high`
    assert s.severity == "high"
    assert s.title == ""


def test_empty_evidence_item_is_dropped_and_recorded():
    s = read(("commit", ["  - commit:", "  - pr: 12"]))
    assert s.evidence == ["pr: 12", "note: something happened"]
    assert "evidence" in s.unreadable_fields


def test_empty_list_item_dropped_and_recorded():
    s = read(("path", ["  - path:", "  - path: src/b.py"]))
    assert s.path_anchors == ["src/b.py"]
    assert "path_anchors" in s.unreadable_fields


# --- finding 3: a quoted-empty value is empty --------------------------------

def test_quoted_empty_path_does_not_match_every_file():
    s = read(("path", ['  - path: ""', "  - path: src/a.py"]))
    assert s.path_anchors == ["src/a.py"]
    assert "path_anchors" in s.unreadable_fields


@pytest.mark.parametrize("item", ['  - commit: ""', "  - commit: ''"])
def test_quoted_empty_evidence_item(item):
    s = read(("commit", [item]))
    assert not any(e.startswith("commit: ") for e in s.evidence)
    assert "evidence" in s.unreadable_fields


# --- finding 5: a deeper line is a continuation (preserved) ------------------

def test_deeper_continuation_is_value():
    assert read(("title", ["title:", "", "    Deep"])).title == "Deep"
    s = read(("path", ["  - path:", "    src/x.py"]))
    assert s.path_anchors == ["src/x.py"]
    assert s.unreadable_fields == []


def test_continuation_first_line_only():
    assert read(("title", ["title:", "  Multi", "  line"])).title == "Multi"


def test_tab_same_indent_is_unreadable():
    s = read(("path", ["\t- path:", "\tCONT"]))
    assert s.path_anchors == []
    assert "path_anchors" in s.unreadable_fields


# --- finding 6: a malformed number is unreadable -----------------------------

@pytest.mark.parametrize("raw", ["abc", '""', "''", "# x"])
def test_bad_confidence_is_unreadable(raw):
    s = read(("confidence", [f"confidence: {raw}"]))
    assert "confidence" in s.unreadable_fields
    assert s.confidence == 0.5


def test_bad_numbers_unreadable():
    assert "id" in read(("id", ["id: abc"])).unreadable_fields
    s = read(("review_after", ["  review_after_firings: -1"]))
    assert "review_after_firings" in s.unreadable_fields
    assert s.review_after_firings is None
    assert read(("review_after", ["  review_after_firings: 0"])).review_after_firings == 0


def test_comment_only_value_is_unreadable():
    s = read(("review_after", ["  review_after: # opt"]))
    assert "review_after" in s.unreadable_fields
    assert s.review_after == ""


# --- finding 7: the gap around the colon keeps the released class ------------

@pytest.mark.parametrize("line,field,want", [
    ("title:\u00a0T", "title", "T"),
    ("title:\u2003T", "title", "T"),
    ("title:\tT", "title", "T"),
    ("\u00a0title: T", "title", "T"),
    ("severity: high\u00a0", "severity", "high"),
])
def test_unicode_gap_matches_release(line, field, want):
    s = read(("title", [line]) if field == "title" else ("severity", [line]))
    assert getattr(s, field) == want
    assert s.unreadable_fields == []


def test_spaced_colon_is_not_a_key():
    """`title : T` was never a title in 0.40.0 (the colon must follow the name),
    so it is absent, not unreadable."""
    s = read(("title", ["title : T"]))
    assert s.title == ""
    assert s.unreadable_fields == []


def test_tab_indented_list_item_reads():
    assert read(("path", ["\t- path: src/a.py"])).path_anchors == ["src/a.py"]


# --- lint and the boundary ---------------------------------------------------

@pytest.mark.parametrize("closing", ["---x", "----"])
def test_frontmatter_boundary_matches_parser(closing):
    """Lint no longer splits the file on its own: the block it inspects is the
    one the parser read, so a key line placed after a `---x` line is body to both."""
    text = scar_text().replace("\n---\n\nBody.", f"\n{closing}\nstatus: archived\n\nBody.")
    assert parse_scar_text(text).status == "active"
    findings = [f.message for f in lint_text(text)]
    assert not any("status" in m for m in findings)


def test_scar_draft_empty_title_is_refused(tmp_path):
    from scar.mcp import _handle
    from scar.store import init_scars

    init_scars(tmp_path)
    with pytest.raises(ValueError, match="title missing"):
        _handle("tools/call", {"name": "scar_draft", "arguments": {
            "repo": str(tmp_path), "type": "deadend", "title": "", "authors": ["claude-code"],
            "anchors": [{"pattern": "redis"}], "body": "b"}})
    assert not list((tmp_path / ".scars" / "candidates").glob("*.md"))


def test_body_anchor_lookalike_untouched():
    from scar.renames import anchor_rewrite_text

    text = scar_text(("path", ["  - path: src/old.py"]),
                     body="- path: src/old.py\n")
    new = anchor_rewrite_text(text, "path", {"src/old.py": "src/new.py"})
    assert new.count("src/new.py") == 1
    assert new.endswith("- path: src/old.py\n")


# --- one reader --------------------------------------------------------------

# Files whose regexes read something that is not a scar's frontmatter:
# harvest diffs a config file, installer reads TOML, draftcheck reads a reflog.
_NOT_FRONTMATTER = {"harvest.py", "installer.py", "draftcheck.py"}
_KEYS = sorted({f.name for f in dataclasses.fields(Scar)} | {
    "condition", "anchors", "path", "pattern", "symbol", "command", "commit", "pr",
    "issue", "incident", "note", "url", "expires"}, key=len, reverse=True)
_KEY_COLON = re.compile(r"\b(?:" + "|".join(_KEYS) + r")\)?:")
_RE_CALLS = {"compile", "search", "match", "fullmatch", "findall", "finditer", "sub", "subn", "split"}


def _regex_literals(path: Path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in _RE_CALLS and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "re" and node.args):
            for sub in ast.walk(node.args[0]):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                    yield node.lineno, sub.value


def test_no_frontmatter_regex_outside_reader():
    found = [f"{p.name}:{line}: {lit!r}"
             for p in sorted(SRC.glob("*.py"))
             if p.name != "model.py" and p.name not in _NOT_FRONTMATTER
             for line, lit in _regex_literals(p) if _KEY_COLON.search(lit)]
    assert found == []
    # teeth: the scan does see the old shapes
    assert _KEY_COLON.search(r"^\s*-\s*path:\s*(.+?)\s*$")
    assert _KEY_COLON.search(r"^anchors:")
    assert _KEY_COLON.search(r"^\s*status:")


def test_tokenizer_act_rule_equals_act_line_re():
    """signedpromote.with_act removes act lines through ACT_LINE_RE; the reader
    reads them through the tokenizer. They must pick the same lines."""
    from scar.model import ACT_LINE_RE, frontmatter_tokens

    front = ("promotion_act: a\n  promotion_act: b\npromotion_receipt: c\n"
             "- promotion_act: d\npromotion_acts: e\npromotion_act:\n")
    text = f"---\n{front}---\n\nB\n"
    by_regex = {i for i, line in enumerate(front.split("\n")) if ACT_LINE_RE.match(line)}
    by_token = {t.line_no for t in frontmatter_tokens(text)
                if t.at_col0 and t.key in ("promotion_act", "promotion_receipt")}
    assert by_regex == by_token == {0, 2, 5}


# --- the writer is the boundary (nothing launders an unreadable value) -------

def test_to_text_refuses_unreadable():
    from scar.model import UnreadableValue

    for lines in (["  - commit: abc1234", "  - note: ''"], ["  - commit:", "  - pr: 12"]):
        s = read(("commit", lines))
        with pytest.raises(UnreadableValue, match=r"evidence.*Nothing was written"):
            s.to_text()
    with pytest.raises(UnreadableValue, match="path_anchors"):
        read(("path", ['  - path: ""'])).to_text()


def test_to_text_refuses_a_missing_required_field():
    from scar.model import UnreadableValue

    with pytest.raises(UnreadableValue, match="title missing"):
        read(("title", [])).to_text()  # absent title, not unreadable


def test_to_text_round_trips_a_readable_scar_and_raw_amends():
    s = read()
    assert parse_scar_text(s.to_text()).unreadable_fields == []
    amend = parse_scar_text(scar_text(("status", ["amends: abc", "status: archived"])))
    assert "amends" in amend.unreadable_fields
    assert "amends: abc" in amend.to_text()  # #528: raw writeback, not a refusal
