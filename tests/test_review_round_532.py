"""Review round of #532: shapes the first reader got wrong against 0.40.0.

Each test states what the RELEASE did and pins that the reader still does it.
Where a behaviour changes on purpose, the test says so and the upgrade note
lists it.
"""
import subprocess
import time

import pytest

from scar.cli import main
from scar.lint import lint_text
from scar.model import UnreadableValue, anchor_block_kinds, parse_scar_text
from scar.renames import anchor_rewrite_text
from scar.signedpromote import with_act
from scar.store import ScarStore, init_scars

HEAD = ["id: 7", "type: landmine", "title: Do not touch the cache", "severity: high",
        "confidence: 0.8", "created: 2026-01-01", 'authors: ["claude-code"]']
TAIL = ["status: active"]


def doc(*mid: str, head=HEAD, tail=TAIL) -> str:
    return "---\n" + "\n".join([*head, *mid, *tail]) + "\n---\n\nBody.\n"


ANCHORS = ["anchors:", "  - path: src/cache.py"]
LISTS = {
    "path": ("path_anchors", "src/cache.py"),
    "pattern": ("pattern_anchors", "cache_x"),
    "symbol": ("symbol_anchors", "Cache.get"),
    "command": ("command_anchors", "rm -rf build"),
}
EVIDENCE = {"commit": "abc1234", "pr": "12", "issue": "42", "incident": "INC-7",
            "note": "something happened", "url": "https://x.com/a"}


# --- B1: a dash on its own line, the key on a deeper line (YAML 1.2 8.2.1) ---

@pytest.mark.parametrize("kind", sorted(LISTS))
@pytest.mark.parametrize("gap", [[], [""]], ids=["tight", "blank_line"])
def test_dash_on_its_own_line_is_the_same_item_for_every_anchor_kind(kind, gap):
    field, value = LISTS[kind]
    s = parse_scar_text(doc("anchors:", "  -", *gap, f"    {kind}: {value}"))
    assert getattr(s, field) == [value]
    assert s.unreadable_fields == []
    # and the same item as the one-line form, for lint and for a rewrite
    one = parse_scar_text(doc("anchors:", f"  - {kind}: {value}"))
    assert getattr(one, field) == [value]
    assert s.to_text() == one.to_text()


@pytest.mark.parametrize("kind", sorted(EVIDENCE))
def test_dash_on_its_own_line_is_the_same_item_for_evidence(kind):
    s = parse_scar_text(doc(*ANCHORS, "evidence:", "  -", f"    {kind}: {EVIDENCE[kind]}"))
    assert s.evidence == [f"{kind}: {EVIDENCE[kind]}"]
    assert s.unreadable_fields == []
    assert f"{kind}: {EVIDENCE[kind]}" in s.to_text()


def test_two_dash_only_items_keep_both_values():
    s = parse_scar_text(doc("anchors:", "  -", "    path: a.py", "  -", "    path: b.py"))
    assert s.path_anchors == ["a.py", "b.py"]


def test_a_dash_alone_with_no_key_after_it_is_not_an_item():
    s = parse_scar_text(doc(*ANCHORS, "  -"))
    assert s.path_anchors == ["src/cache.py"]
    assert s.unreadable_fields == []


def test_a_dash_on_its_own_line_before_a_shallower_key_is_not_its_item():
    # `-` then a key at the dash's own column: YAML does not nest it, and the
    # key is the next key, not a list item of the block above.
    s = parse_scar_text(doc("anchors:", "  -", "  path: elsewhere.py"))
    assert s.path_anchors == []


def test_lint_sees_the_kind_of_a_dash_only_item():
    text = doc("anchors:", "  -", "    regexp: x", "  - path: a.py")
    assert anchor_block_kinds(text) == ["regexp", "path"]
    assert any("unsupported anchor type 'regexp:'" in f.message for f in lint_text(text))


def test_renames_follow_a_dash_only_item():
    text = doc("anchors:", "  -", "    path: src/old.py")
    assert "src/new.py" in anchor_rewrite_text(text, "path", {"src/old.py": "src/new.py"})


# --- I4: a value that starts with # in a list item or evidence is data ---

@pytest.mark.parametrize("kind,value", [("issue", "#42"), ("pr", "#12"), ("incident", "#9"),
                                        ("note", "#42 was the cause"), ("note", "# spaced"),
                                        ("url", "#frag"), ("commit", "#abc")])
def test_evidence_value_starting_with_hash_is_data(kind, value):
    s = parse_scar_text(doc(*ANCHORS, "evidence:", f"  - {kind}: {value}"))
    assert s.evidence == [f"{kind}: {value}"]
    assert s.unreadable_fields == []
    assert parse_scar_text(s.to_text()).evidence == [f"{kind}: {value}"]  # round trip


@pytest.mark.parametrize("kind,field", [("path", "path_anchors"), ("symbol", "symbol_anchors"),
                                        ("pattern", "pattern_anchors"),
                                        ("command", "command_anchors")])
@pytest.mark.parametrize("value", ["#weird", "# spaced"])
def test_anchor_value_starting_with_hash_is_data(kind, field, value):
    s = parse_scar_text(doc("anchors:", f"  - {kind}: {value}"))
    assert getattr(s, field) == [value]
    assert s.unreadable_fields == []


def test_scalar_key_with_only_a_comment_is_still_empty():
    # the owner ruling for scalars that strip a note (title, pattern, command keep it)
    assert "severity" in parse_scar_text(doc().replace("severity: high", "severity: # x")
                                         ).unreadable_fields
    assert parse_scar_text(doc().replace("title: Do not touch the cache", "title: # x")
                           ).title == "# x"


# --- I6: promotion_act is the text of its own line, as released ---

@pytest.mark.parametrize("line,want", [
    ("promotion_act:\u00a0AAAA", "\u00a0AAAA"),
    ("promotion_act:\x0cAAAA", "\x0cAAAA"),
    ("promotion_act: \u00a0AAAA", "\u00a0AAAA"),
    ("promotion_act: AAAA\u00a0", "AAAA"),
    ("promotion_act: AAAA\x0c", "AAAA"),  # the release rstripped it with the comment strip
    ("promotion_act:   AAAA  ", "AAAA"),
    ("promotion_act: AAAA # c", "AAAA"),
])
def test_promotion_act_keeps_what_the_release_kept(line, want):
    assert parse_scar_text(doc(line)).promotion_act == want


@pytest.mark.parametrize("cont", [["  AAAA"], ["\tAAAA"], ["", "    AAAA"]])
def test_promotion_act_never_reads_a_continuation_line(cont):
    s = parse_scar_text(doc("promotion_act:", *cont))
    assert s.promotion_act == ""  # as released: the act is its own line
    assert "promotion_act" in s.unreadable_fields  # an empty key, like any other
    s = parse_scar_text(doc("promotion_receipt:", *cont))
    assert s.promotion_receipt == ""


def test_with_act_replaces_exactly_what_the_reader_reads():
    text = doc("promotion_act:\u00a0AAAA")
    assert parse_scar_text(text).promotion_act == "\u00a0AAAA"
    out = with_act(text, "BBBB", "CCCC")
    assert parse_scar_text(out).promotion_act == "BBBB"
    assert out.count("promotion_act:") == 1


# --- I6: the last block of the frontmatter is scanned like every other ---

def test_unsupported_anchor_kind_on_the_last_line_is_warned():
    """0.40.0 dropped the last line of an anchors block that ended the
    frontmatter (its regex needed a newline there), so an unsupported kind on it
    was not warned. The reader scans every line of the block; listed in the
    upgrade note."""
    text = doc(head=HEAD + ["status: active"], tail=["anchors:", "  - path: a.py",
                                                      "  - regexp: x"])
    assert anchor_block_kinds(text) == ["path", "regexp"]
    assert any("unsupported anchor type 'regexp:'" in f.message for f in lint_text(text))


# --- I3: the reader is linear ---

def test_many_empty_keys_parse_in_linear_time():
    n = 100000
    body = "\n".join(f"k{i}:" for i in range(n))
    text = f"---\ntype: landmine\ntitle: T\nseverity: high\n{body}\nstatus: active\n---\n\nB\n"
    start = time.perf_counter()
    scar = parse_scar_text(text)
    took = time.perf_counter() - start
    assert scar.status == "active"
    # linear parses 100000 keys in well under a second; a per-key copy of the
    # remaining lines is quadratic and takes about ten seconds
    assert took < 3.0, f"{took:.2f}s for {n} empty keys"


def test_many_blank_lines_after_one_empty_key_are_scanned_once():
    text = "---\ntype: landmine\ntitle:\n" + "\n" * 200000 + "status: active\n---\n\nB\n"
    start = time.perf_counter()
    parse_scar_text(text)
    assert time.perf_counter() - start < 3.0


# --- M1: a whitespace-only value is unreadable where the writer cannot quote it ---

@pytest.mark.parametrize("line,field", [
    ('title: " "', "title"), ("title: ' '", "title"), ('severity: " "', "severity"),
    ('created: " "', "created"), ('promoted_by: " "', "promoted_by"),
])
def test_whitespace_only_quoted_value_is_unreadable_when_written_bare(line, field):
    key = line.split(":")[0]
    s = parse_scar_text(doc(line, head=[h for h in HEAD if not h.startswith(key + ":")]))
    assert field in s.unreadable_fields
    assert getattr(s, field) == ""
    with pytest.raises(UnreadableValue, match=field):
        s.to_text()


def test_whitespace_only_value_written_quoted_round_trips():
    for key in ("violation", "revives_if", "condition"):
        line = {"condition": '  condition: " "'}.get(key, f'{key}: " "')
        mid = ["expires:", line] if key == "condition" else [line]
        s = parse_scar_text(doc(*ANCHORS, *mid))
        assert s.unreadable_fields == []
        field = "expires_condition" if key == "condition" else key
        assert getattr(s, field) == " "
        assert getattr(parse_scar_text(s.to_text()), field) == " "


def test_writer_refuses_a_whitespace_only_value_it_would_write_bare():
    s = parse_scar_text(doc(*ANCHORS))
    s.title = "   "
    with pytest.raises(UnreadableValue, match="title"):
        s.to_text()
    s = parse_scar_text(doc(*ANCHORS))
    s.created = " "
    with pytest.raises(UnreadableValue, match="created"):
        s.to_text()


# --- M3: one name once ---

def test_refusal_names_a_field_once_when_it_is_unreadable_and_missing():
    s = parse_scar_text(doc(*ANCHORS).replace("title: Do not touch the cache", "title:"))
    with pytest.raises(UnreadableValue) as err:
        s.to_text()
    assert "title present but unreadable" in str(err.value)
    assert "title missing" not in str(err.value)


def test_refusal_still_names_a_field_that_is_only_missing():
    s = parse_scar_text(doc(*ANCHORS).replace("title: Do not touch the cache\n", ""))
    with pytest.raises(UnreadableValue, match="title missing"):
        s.to_text()


# --- the tree under test, for commands ---

@pytest.fixture
def repo(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    init_scars(tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "cache.py").write_text("x = 1\n")
    return tmp_path


def put(repo, name, text):
    p = repo / ".scars" / name
    p.write_text(text)
    return p


# --- M2: an empty `status:` is named, never a blank lifecycle transition ---

@pytest.mark.parametrize("argv", [
    ["challenge", "7", "--reason", "r", "--reviewer", "rv"],
    ["archive", "7", "--reason", "r", "--reviewer", "rv"],
    ["reactivate", "7", "--reason", "r", "--reviewer", "rv"],
])
def test_empty_status_refusal_names_the_field(repo, capsys, argv):
    f = put(repo, "0007-landmine-cache.md",
            doc(*ANCHORS, tail=["status:"]))
    before = f.read_text()
    assert main(argv) == 1
    out = capsys.readouterr()
    text = out.out + out.err
    assert "status" in text and "unreadable" in text, text
    assert "transition  ->" not in text and "transition ->" not in text, text
    assert "Traceback" not in text
    assert f.read_text() == before


# --- I1: amend then promote must not launder an unreadable field ---

@pytest.mark.parametrize("edit,field", [
    (("confidence: 0.8", "confidence: abc"), "confidence"),
    (("status: active", 'violation: ""\nstatus: active'), "violation"),
    (("status: active", "expires:\n  review_after_firings: abc\nstatus: active"),
     "review_after_firings"),
])
def test_amend_refuses_to_draft_over_an_unreadable_field(repo, capsys, edit, field):
    put(repo, "0007-landmine-cache.md", doc(*ANCHORS).replace(*edit))
    assert main(["amend", "7"]) == 1
    out = capsys.readouterr()
    assert field in out.out + out.err, out
    assert "Nothing was written" in out.out + out.err
    assert not list((repo / ".scars" / "candidates").glob("*.md"))  # nothing drafted


def test_amend_draft_never_carries_a_default_for_an_unreadable_field(repo):
    put(repo, "0007-landmine-cache.md",
        doc(*ANCHORS).replace("confidence: 0.8", "confidence: abc"))
    store = ScarStore(root=repo, scars_dir=repo / ".scars")
    with pytest.raises(ValueError, match="confidence"):
        store.write_amendment_candidate(7, "2026-12-17")
    assert not list((repo / ".scars" / "candidates").glob("*.md"))
