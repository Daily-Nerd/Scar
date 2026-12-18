"""promoted_record: the one producer of the bytes a promotion signs (#382)."""
import dataclasses
import hashlib

import pytest

from scar import record
from scar.model import AMENDABLE, AMENDMENT_META, PRESERVED, Scar, parse_scar_text
from scar.record import (_block_lines, amendable_hash,
                         amendment_diff, apply_amendment, escape_display, promoted_record,
                         record_hash)

BASE = """---
id: 5
type: fence
title: Keep the odd retry loop
severity: high
confidence: 0.7
created: 2026-11-01
authors: ["kibukx"]
anchors:
  - path: src/x.py
  - pattern: foo\\s+bar
  - symbol: x.retry
  - command: git\\s+push
evidence:
  - note: first
promoted_by: kibukx
review_after: 2027-01-01
status: active
---

Line one.
Line two.
"""


def rec(text: str) -> bytes:
    return promoted_record(parse_scar_text(text))


def test_same_scar_twice_identical():
    s = parse_scar_text(BASE)
    assert promoted_record(s) == promoted_record(s)


def test_crlf_and_lf_identical():
    assert rec(BASE.replace("\n", "\r\n")) == rec(BASE)


@pytest.mark.parametrize("old,new", [
    ("status: active", "status: archived"),
    ("confidence: 0.7", "confidence: 0.1"),
    ("review_after: 2027-01-01", "review_after: 2030-05-05"),
    ("  - note: first", "  - note: second\n  - pr: 9"),
    ("promoted_by: kibukx", "promoted_by: someone"),
    ("status: active", "status: active\nviolation: foo"),
    ("created: 2026-11-01", "created: 2020-01-01"),
    ("status: active", "status: active\npromotion_act: a.b.c"),
    ("status: active", "status: active\npromotion_receipt: uEiAbc"),
])
def test_lifecycle_changes_keep_bytes(old, new):
    assert old in BASE
    assert rec(BASE.replace(old, new)) == rec(BASE)


@pytest.mark.parametrize("old,new", [
    ("id: 5", "id: 6"),
    ("type: fence", "type: landmine"),
    ("title: Keep the odd retry loop", "title: Other"),
    ("severity: high", "severity: low"),
    ("  - path: src/x.py", "  - path: src/y.py"),
    ("  - pattern: foo\\s+bar", "  - pattern: foo\\s+baz"),
    ("  - symbol: x.retry", "  - symbol: x.other"),
    ("  - command: git\\s+push", "  - command: git\\s+pull"),
    ("Line two.", "Line three."),
])
def test_decision_changes_alter_bytes(old, new):
    assert old in BASE
    assert rec(BASE.replace(old, new)) != rec(BASE)


def test_key_order_and_anchor_quote_style_do_not_matter():
    shuffled = """---
status: active
severity: 'high'
title: "Keep the odd retry loop"
type: "fence"
id: 5
anchors:
  - path: "src/x.py"
  - pattern: "foo\\s+bar"
  - symbol: x.retry
  - command: "git\\s+push"
---

Line one.
Line two.
"""
    assert rec(shuffled) == rec(BASE)


def test_mixed_anchor_kinds_are_grouped_in_fixed_order():
    text = """---
id: 1
type: deadend
title: t
severity: low
anchors:
  - command: c1
  - symbol: s1
  - pattern: p1
  - path: a1
  - command: c2
  - path: a2
---
b
"""
    assert rec(text) == (
        b"id: 1\ntype: deadend\ntitle: t\nseverity: low\nanchors:\n"
        b"  - path: a1\n  - path: a2\n  - pattern: p1\n  - symbol: s1\n"
        b"  - command: c1\n  - command: c2\n---\nb\n"
    )


def test_no_anchors_leaves_bare_anchors_line():
    text = "---\nid: 2\ntype: fence\ntitle: t\nseverity: low\n---\nb\n"
    assert rec(text) == b"id: 2\ntype: fence\ntitle: t\nseverity: low\nanchors:\n---\nb\n"


def test_golden_bytes():
    assert rec(BASE) == (
        b"id: 5\n"
        b"type: fence\n"
        b"title: Keep the odd retry loop\n"
        b"severity: high\n"
        b"anchors:\n"
        b"  - path: src/x.py\n"
        b"  - pattern: foo\\s+bar\n"
        b"  - symbol: x.retry\n"
        b"  - command: git\\s+push\n"
        b"---\n"
        b"Line one.\n"
        b"Line two.\n"
    )


def test_body_trailing_blank_lines_and_cr_normalized():
    text = BASE.replace("Line two.\n", "Line two.\r\n\r\n  \n\n")
    assert rec(text) == rec(BASE)


def test_unicode_is_utf8():
    text = BASE.replace("Line one.", "Línea ñ ✓")
    assert "Línea ñ ✓".encode("utf-8") in rec(text)


def test_id_none_raises():
    scar = parse_scar_text(BASE.replace("id: 5\n", ""))
    with pytest.raises(ValueError, match="id"):
        promoted_record(scar)


def test_promoted_from_is_in_the_record_only_when_present():
    """Signed bytes of scars promoted before the field existed must not move."""
    assert b"promoted_from" not in rec(BASE)
    with_from = rec(BASE.replace("promoted_by: kibukx",
                                 "promoted_by: kibukx\npromoted_from: candidates/x.md"))
    assert b"promoted_from: candidates/x.md\n" in with_from
    assert with_from != rec(BASE)


def test_record_hash_is_a_prefixed_multihash_of_the_record_bytes():
    import base64
    import hashlib
    digest = hashlib.sha256(promoted_record(parse_scar_text(BASE))).digest()
    expected = "u" + base64.urlsafe_b64encode(b"\x12\x20" + digest).decode().rstrip("=")
    assert record_hash(parse_scar_text(BASE)) == expected
    assert expected.startswith("uEi") and "=" not in expected


def test_record_hash_follows_the_record_and_ignores_lifecycle():
    scar = parse_scar_text(BASE)
    before = record_hash(scar)
    scar.status = "archived"
    scar.evidence.append("note: more")
    assert record_hash(scar) == before
    scar.title = "Another title"
    assert record_hash(scar) != before


def test_the_conformance_fixture_act_pins_scars_hash_to_the_signers():
    import json
    import conformance_support as cs
    from scar import presence
    fixture = json.loads(cs.FIXTURE_PATH.read_text())
    scar = parse_scar_text(cs.FIXTURE_SCAR)
    assert presence.act_inputs_hash(fixture["jws"]) == record_hash(scar)


# --- amendment classification and hash (#528) ---------------------------------

def test_every_scar_field_classified_once():
    names = {f.name for f in dataclasses.fields(Scar)}
    classified = [*AMENDABLE, *PRESERVED, *AMENDMENT_META]
    assert len(classified) == len(set(classified)), "a field is in two sets"
    assert names == set(classified), (
        f"unclassified: {sorted(names - set(classified))}, "
        f"unknown: {sorted(set(classified) - names)}")


def test_hash_merge_scaffold_iterate_amendable(monkeypatch):
    """A new amendable field is hashed and merged with no other edit."""
    monkeypatch.setattr(record, "AMENDABLE", (*AMENDABLE, "extra"))
    a = parse_scar_text(BASE)
    b = parse_scar_text(BASE)
    a.extra, b.extra = "one", "two"
    assert amendable_hash(a) != amendable_hash(b)
    merged = record.apply_amendment(a, b)
    assert merged.extra == "two"


GOLDEN_AMENDABLE_HASH = "uEiCIWVVtXnwYi2DkG-YeC5PyPuepBGhtXQLoLFqTlTUvwg"


def _expected_hash(scar):
    """The spec'd bytes, rebuilt here by hand so the test is not the code."""
    import base64
    import json
    values = {
        "title": scar.title, "severity": scar.severity, "confidence": scar.confidence,
        "path_anchors": scar.path_anchors, "pattern_anchors": scar.pattern_anchors,
        "symbol_anchors": scar.symbol_anchors, "command_anchors": scar.command_anchors,
        "expires_condition": scar.expires_condition, "review_after": scar.review_after,
        "review_after_firings": scar.review_after_firings, "violation": scar.violation,
        "revives_if": scar.revives_if, "body": scar.body.rstrip(),
    }
    raw = b"scar-amendable-v1\n" + json.dumps(
        values, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(raw).digest()
    return "u" + base64.urlsafe_b64encode(b"\x12\x20" + digest).decode("ascii").rstrip("=")


def test_amendable_hash_golden_vector():
    s = parse_scar_text(BASE)
    assert amendable_hash(s) == _expected_hash(s)
    assert amendable_hash(s) == GOLDEN_AMENDABLE_HASH
    assert amendable_hash(s).startswith("u") and len(amendable_hash(s)) == 47
    assert amendable_hash(s) != record_hash(s)


_CHANGES = {
    "title": "other title", "severity": "low", "confidence": 0.1,
    "path_anchors": ["src/other.py"], "pattern_anchors": ["other"],
    "symbol_anchors": ["x.other"], "command_anchors": ["git\\s+pull"],
    "expires_condition": "when X", "review_after": "2030-01-01",
    "review_after_firings": 7, "violation": "boom", "revives_if": "if Y", "body": "new body",
}


def test_changes_table_covers_every_amendable_field():
    assert set(_CHANGES) == set(AMENDABLE)


@pytest.mark.parametrize("name", AMENDABLE)
def test_hash_one_case_per_amendable_field(name):
    s = parse_scar_text(BASE)
    before = amendable_hash(s)
    setattr(s, name, _CHANGES[name])
    assert amendable_hash(s) != before


@pytest.mark.parametrize("old,new", [
    ("  - note: first", "  - note: second\n  - pr: 9"),
    ("status: active", "status: challenged"),
    ("status: active", "status: orphaned"),
    ("promoted_by: kibukx", "promoted_by: someone"),
    ("created: 2026-11-01", "created: 2020-01-01"),
    ("id: 5", "id: 6"),
    ("type: fence", "type: landmine"),
    ("status: active", "status: active\npromotion_act: a.b.c"),
    ("status: active", "status: active\npromotion_receipt: uEiAbc"),
    ("status: active", "status: active\npromoted_from: candidates/x.md"),
    ("status: active", "status: active\namends: 3\namends_base: u" + "A" * 46),
])
def test_hash_ignores_preserved(old, new):
    assert old in BASE
    assert amendable_hash(parse_scar_text(BASE.replace(old, new))) == \
        amendable_hash(parse_scar_text(BASE))


def test_hash_crlf_and_quoting_equal():
    quoted = BASE.replace("title: Keep the odd retry loop", 'title: "Keep the odd retry loop"')
    quoted = quoted.replace("severity: high", "severity: 'high'")
    base = amendable_hash(parse_scar_text(BASE))
    assert amendable_hash(parse_scar_text(BASE.replace("\n", "\r\n"))) == base
    assert amendable_hash(parse_scar_text(quoted)) == base


def test_review_after_firings_none_vs_zero_differ():
    absent = parse_scar_text(BASE)
    zero = parse_scar_text(BASE.replace("review_after: 2027-01-01",
                                        "review_after: 2027-01-01\n  review_after_firings: 0"))
    assert absent.review_after_firings is None and zero.review_after_firings == 0
    assert amendable_hash(absent) != amendable_hash(zero)


def test_confidence_0_80_equals_0_8():
    a = parse_scar_text(BASE.replace("confidence: 0.7", "confidence: 0.80"))
    b = parse_scar_text(BASE.replace("confidence: 0.7", "confidence: 0.8"))
    assert amendable_hash(a) == amendable_hash(b)


# --- display escaping, merge and diff (#528) ----------------------------------

def test_escape_display_bytes():
    assert escape_display("\x1b[2K") == "\\x1b[2K"
    assert escape_display("a\rb") == "a\\x0db"
    assert escape_display("a\x7fb") == "a\\x7fb"
    assert escape_display("\u202e") == "\\xe2\\x80\\xae"
    printable = "".join(chr(c) for c in range(0x20, 0x7F))
    assert escape_display(printable) == printable


@pytest.mark.parametrize("text", ["café", "señor", "日本語のスカー", "Ünïcödé", "привет", "🙂"])
def test_escape_display_keeps_readable_text_readable(text):
    assert escape_display(text) == text


@pytest.mark.parametrize("ch, shown", [
    ("\u200b", "\\xe2\\x80\\x8b"),   # zero width space (Cf)
    ("\u200e", "\\xe2\\x80\\x8e"),   # left-to-right mark (Cf)
    ("\u202e", "\\xe2\\x80\\xae"),   # right-to-left override (Cf)
    ("\u2066", "\\xe2\\x81\\xa6"),   # isolate (Cf)
    ("\ufeff", "\\xef\\xbb\\xbf"),   # byte order mark (Cf)
    ("\u2028", "\\xe2\\x80\\xa8"),   # line separator (Zl)
    ("\u2029", "\\xe2\\x80\\xa9"),   # paragraph separator (Zp)
    ("\x85", "\\xc2\\x85"),           # NEL, a C1 control
    ("\x9b", "\\xc2\\x9b"),           # CSI, a C1 control
    ("\xa0", "\\xc2\\xa0"),           # no-break space: looks like a space
    ("\ue000", "\\xee\\x80\\x80"),   # private use: not printable
])
def test_escape_display_hides_nothing_that_can_hide_content(ch, shown):
    assert escape_display(f"a{ch}b") == f"a{shown}b"


def test_escape_display_ascii_rule_matches_block_lines():
    """For the characters both rules cover (ASCII and the escaped ones) the diff
    and the signer's block agree on what is one character and what is four. The
    signer still escapes every non-ASCII byte; the diff shows readable text."""
    text = "ok \x1b[2K \r \x7f \u202e"
    raw = text.encode("utf-8")
    assert len(escape_display(text)) == sum(1 if 0x20 <= b <= 0x7E else 4 for b in raw)
    assert _block_lines(raw) == 1
    assert _block_lines(escape_display(text).encode()) == 1


def _scar(**changes):
    s = parse_scar_text(BASE)
    for k, v in changes.items():
        setattr(s, k, v)
    return s


def test_apply_amendment_takes_amendable_from_candidate():
    target = _scar()
    cand = _scar(**_CHANGES)
    merged = apply_amendment(target, cand)
    for name in AMENDABLE:
        assert getattr(merged, name) == _CHANGES[name], name


def test_apply_amendment_keeps_preserved_from_target():
    target = _scar(promotion_act="a.b.c", promotion_receipt="uEiAx",
                   promoted_from="candidates/orig.md", promoted_by_source="explicit")
    cand = _scar(id=99, type="landmine", status="active", created="1999-01-01",
                 authors=["mallory"], promoted_by="mallory", promoted_by_source="git-config",
                 promotion_act="forged", promotion_receipt="forged", promoted_from="x",
                 title="new")
    merged = apply_amendment(target, cand)
    assert merged.title == "new"
    for name in PRESERVED:
        if name == "evidence":
            continue
        assert getattr(merged, name) == getattr(target, name), name


def test_apply_amendment_evidence_target_order_plus_new_non_notes():
    target = _scar(evidence=["note: first", "pr: 1", "commit: abc"])
    cand = _scar(evidence=["pr: 1", "issue: 9", "note: forged (by Eve, explicit)", "url: https://x.y"])
    merged = apply_amendment(target, cand)
    assert merged.evidence == ["note: first", "pr: 1", "commit: abc", "issue: 9", "url: https://x.y"]


def test_apply_amendment_clears_meta_and_is_pure():
    target = _scar()
    cand = _scar(amends=5, amends_base="u" + "A" * 46, title="new", unreadable_fields=["amends_duplicate"])
    before_t, before_c = target.to_text(), cand.to_text()
    merged = apply_amendment(target, cand)
    assert (merged.amends, merged.amends_base, merged.unreadable_fields) == (None, "", [])
    assert not merged.is_amendment
    assert target.to_text() == before_t and cand.to_text() == before_c
    assert merged is not target
    merged.evidence.append("note: x")
    merged.path_anchors.append("p")
    assert "note: x" not in target.evidence and "p" not in target.path_anchors


def test_apply_amendment_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    apply_amendment(_scar(), _scar(title="n"))
    assert list(tmp_path.iterdir()) == []


def test_amendment_diff_headers_and_escaping():
    old = "line one\nline two\n"
    new = "line one\nline \x1b[2K two\r\n"
    lines = amendment_diff(old, new, ".scars/0007-x.fence.md")
    assert lines[0] == "--- .scars/0007-x.fence.md (now)"
    assert lines[1] == "+++ .scars/0007-x.fence.md (amended)"
    joined = "\n".join(lines)
    assert "\\x1b[2K" in joined and "\\x0d" in joined
    assert not any(c in joined for c in "\x1b\r\x7f\u202e")
    assert all("\n" not in line for line in lines)


def test_amendment_diff_uses_reserialized_text():
    """Formatting-only churn is invisible once both sides are reserialized."""
    churn = BASE.replace("title: Keep the odd retry loop", 'title: "Keep the odd retry loop"')
    old = parse_scar_text(BASE).to_text()
    new = parse_scar_text(churn).to_text()
    assert amendment_diff(old, new, "x.md") == []
    changed = parse_scar_text(churn.replace("Line two.", "Line 2.")).to_text()
    diff = amendment_diff(old, changed, "x.md")
    assert any(line == "-Line two." for line in diff) and any(line == "+Line 2." for line in diff)
