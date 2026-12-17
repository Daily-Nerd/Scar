"""Scar model: parse, validate shape, serialize. One parser for the whole system."""

import re

import pytest

from scar.model import ParseError, Scar, parse_scar_text

VALID = """\
---
id: 7
type: deadend
title: Redis sessions failed
severity: high
confidence: 0.9
created: 2024-03-12
authors: ["claude-code", mara]
anchors:
  - path: services/auth/
  - pattern: "redis|aioredis"
evidence:
  - commit: a3f9c21
expires:
  condition: "sessions become re-derivable"
  review_after: 2027-03-12
status: active
---

Body prose here.
"""


def test_parses_valid_scar():
    s = parse_scar_text(VALID)
    assert s.id == 7
    assert s.type == "deadend"
    assert s.title == "Redis sessions failed"
    assert s.severity == "high"
    assert s.confidence == 0.9
    assert s.status == "active"
    assert s.path_anchors == ["services/auth/"]
    assert s.pattern_anchors == ["redis|aioredis"]
    assert s.body.startswith("Body prose")


def test_missing_frontmatter_raises():
    with pytest.raises(ParseError):
        parse_scar_text("# just markdown\n\nno frontmatter\n")


def test_status_defaults_to_active():
    text = VALID.replace("status: active\n", "")
    assert parse_scar_text(text).status == "active"


def test_confidence_defaults_when_malformed():
    text = VALID.replace("confidence: 0.9", "confidence: not-a-number")
    assert parse_scar_text(text).confidence == 0.5


def test_inline_comment_stripped_from_type():
    # The template ships `type: deadend  # ...`; a copied-but-uncleaned comment
    # must not become part of the value (else the type fails its enum check).
    text = VALID.replace("type: deadend", "type: deadend            # tried+failed")
    assert parse_scar_text(text).type == "deadend"


def test_inline_comment_stripped_from_confidence_keeps_value():
    # Silent-corruption case: a comment used to make float() fail -> reset to 0.5.
    text = VALID.replace("confidence: 0.9", "confidence: 0.9            # 0..1 how sure")
    assert parse_scar_text(text).confidence == 0.9


def test_inline_comment_stripped_from_severity():
    text = VALID.replace("severity: high", "severity: high            # low | medium | high | critical")
    assert parse_scar_text(text).severity == "high"


def test_quoted_hash_is_data_not_comment():
    # A '#' inside a quoted scalar is part of the value, not a comment.
    text = VALID.replace('condition: "sessions become re-derivable"',
                         'condition: "drop #legacy sessions"')
    assert parse_scar_text(text).expires_condition == "drop #legacy sessions"


def test_quoted_pattern_anchor_unwrapped():
    s = parse_scar_text(VALID)
    assert '"' not in s.pattern_anchors[0]


def test_roundtrip_preserves_fields():
    s = parse_scar_text(VALID)
    s2 = parse_scar_text(s.to_text())
    assert (s2.id, s2.type, s2.title, s2.status) == (7, "deadend", "Redis sessions failed", "active")
    assert s2.path_anchors == s.path_anchors
    assert s2.body == s.body
    assert s2.expires_condition == s.expires_condition
    assert s2.review_after == s.review_after
    assert s2.evidence == s.evidence


def test_promoted_by_parses_and_roundtrips():
    """#287: who vouched for a scar is its own field, not a third meaning in
    `authors:`. authors = who drafted; promoted_by = the human who promoted."""
    from scar.model import Scar, parse_scar_text
    s = Scar(title="t", path_anchors=["src/"], authors=["agent"], promoted_by="kibukx")
    text = s.to_text()
    assert "promoted_by: kibukx" in text
    s2 = parse_scar_text(text)
    assert s2.promoted_by == "kibukx"
    assert s2.authors == ["agent"]


def test_promoted_by_is_empty_on_a_scar_that_never_recorded_it():
    """Every scar promoted before the field existed has no promoted_by. Empty
    string, not a guess from authors: the reviewer was appended there without
    a marker, and reading position as role would be the exact collapse #287
    is about."""
    from scar.model import parse_scar_text
    s = parse_scar_text(VALID)
    assert s.promoted_by == ""


def test_promoted_by_source_parses_and_roundtrips():
    """#295: whether promoted_by was typed or read from git config is its own
    field, written right after promoted_by."""
    from scar.model import Scar, parse_scar_text
    s = Scar(title="t", path_anchors=["src/"], promoted_by="kibukx",
              promoted_by_source="git-config")
    text = s.to_text()
    assert "promoted_by_source: git-config" in text
    lines = text.splitlines()
    assert lines.index("promoted_by_source: git-config") == lines.index("promoted_by: kibukx") + 1
    s2 = parse_scar_text(text)
    assert s2.promoted_by_source == "git-config"


def test_promoted_by_source_is_none_when_absent():
    """A scar promoted before this field existed must not get a default
    value guessed for it; absent means None, the same missing-key-is-not-
    a-value contract as review_after_firings (#274)."""
    from scar.model import parse_scar_text
    s = parse_scar_text(VALID)
    assert s.promoted_by_source is None


def test_promoted_by_source_not_written_without_promoted_by():
    """The field only ever means something next to a promoted_by value; a
    Scar with a source but no reviewer name must not write it."""
    from scar.model import Scar
    s = Scar(title="t", path_anchors=["src/"], promoted_by_source="explicit")
    assert "promoted_by_source" not in s.to_text()


def test_symbol_anchor_parses_and_roundtrips():
    from scar.model import Scar, parse_scar_text
    s = Scar(title="t", path_anchors=["src/store.py"], symbol_anchors=["SessionStore", "src/store.py::SessionStore.save"])
    s2 = parse_scar_text(s.to_text())
    assert s2.symbol_anchors == ["SessionStore", "src/store.py::SessionStore.save"]
    assert s2.path_anchors == ["src/store.py"]


def test_symbol_anchor_parsed_from_raw_frontmatter():
    from scar.model import parse_scar_text
    text = (
        "---\ntype: deadend\ntitle: t\nseverity: medium\nconfidence: 0.5\n"
        "anchors:\n  - path: src/store.py\n  - symbol: SessionStore\nstatus: active\n---\nbody\n"
    )
    s = parse_scar_text(text)
    assert s.symbol_anchors == ["SessionStore"]


def test_to_text_can_override_status_and_id():
    s = parse_scar_text(VALID)
    s.id, s.status = 12, "candidate"
    s2 = parse_scar_text(s.to_text())
    assert s2.id == 12 and s2.status == "candidate"


def test_evidence_with_inner_quotes_roundtrips():
    text = """\
---
type: landmine
title: Test with quotes
severity: high
confidence: 0.9
status: active
evidence:
  - note: "This has \"inner\" quotes"
---

Body.
"""
    s = parse_scar_text(text)
    assert len(s.evidence) == 1
    assert 'inner' in s.evidence[0]
    s2 = parse_scar_text(s.to_text())
    assert s2.evidence == s.evidence


def test_evidence_inline_comment_stripped(  # noqa: D103
):
    """An inline comment after an evidence value must not become part of the
    value (#144): `- commit: e665a43  # why` silently voided the receipt —
    _commit_shas' SHA regex failed and the unreachable check skipped the scar.
    The template itself ships evidence lines with inline comments, so this is
    the documented style, not an edge case. Same #69 semantics as scalar
    fields: unquoted values strip the comment, quoted values keep their '#'."""
    text = """\
---
type: landmine
title: Evidence comment footgun
severity: medium
confidence: 0.7
anchors:
  - path: src/scar/
evidence:
  - commit: e665a43  # why this sha matters
  - pr: 123                # at least one receipt: pr, issue, url, commit
  - note: "quoted # stays data"
status: active
---

Body.
"""
    s = parse_scar_text(text)
    assert s.evidence == [
        "commit: e665a43",
        "pr: 123",
        "note: quoted # stays data",
    ]


def test_issue_and_url_evidence_parse_and_roundtrip():
    text = """\
---
type: landmine
title: Durable evidence forms
severity: medium
confidence: 0.7
anchors:
  - path: src/scar/
evidence:
  - pr: 123
  - issue: 50
  - url: https://github.com/org/repo/commit/abc1234
status: active
---

Body.
"""
    s = parse_scar_text(text)
    assert s.evidence == [
        "pr: 123",
        "issue: 50",
        "url: https://github.com/org/repo/commit/abc1234",
    ]
    s2 = parse_scar_text(s.to_text())
    assert s2.evidence == s.evidence


def test_title_with_hash_survives_roundtrip():
    # Issue #91.1: a '#' in a free-text title (issue ref) must not be stripped
    # as an inline comment on round-trip (parse -> to_text -> parse).
    s = Scar(title="Fix #40 regression", type="deadend", severity="high",
             confidence=0.9, status="active", path_anchors=["src/"])
    s2 = parse_scar_text(s.to_text())
    assert s2.title == "Fix #40 regression"


def test_crlf_frontmatter_parses():
    # Issue #91.3: a scar with CRLF line endings must still parse.
    crlf = VALID.replace("\n", "\r\n")
    s = parse_scar_text(crlf)
    assert s.id == 7
    assert s.title == "Redis sessions failed"
    assert s.path_anchors == ["services/auth/"]


def test_path_anchor_with_space_captured():
    # Issue #91.4: a path anchor containing a space must be captured, not dropped.
    text = VALID.replace("  - path: services/auth/\n",
                         "  - path: src/my dir/\n")
    s = parse_scar_text(text)
    assert s.path_anchors == ["src/my dir/"]


def test_path_anchor_inline_comment_still_stripped():
    # Guard: widening the path capture must not re-admit the template's inline
    # comment into the anchor value.
    text = VALID.replace("  - path: services/auth/\n",
                         "  - path: services/auth/   # protects auth\n")
    s = parse_scar_text(text)
    assert s.path_anchors == ["services/auth/"]


def test_violation_field_parses_quoted():
    # Task 1: violation is an optional top-level frontmatter scalar — a
    # post-edit tripwire regex. Quoted form, mirroring expires.condition.
    text = VALID.replace(
        'expires:\n  condition: "sessions become re-derivable"\n  review_after: 2027-03-12\n',
        'expires:\n  condition: "sessions become re-derivable"\n  review_after: 2027-03-12\n'
        'violation: "shutil\\.which"\n',
    )
    s = parse_scar_text(text)
    assert s.violation == "shutil\\.which"


def test_violation_field_parses_unquoted():
    text = VALID.replace("status: active\n", "violation: shutil.which\nstatus: active\n")
    s = parse_scar_text(text)
    assert s.violation == "shutil.which"


def test_violation_defaults_empty_when_absent():
    s = parse_scar_text(VALID)
    assert s.violation == ""


def test_violation_roundtrip_via_to_text():
    s = Scar(title="t", type="deadend", severity="high", confidence=0.9,
             status="active", path_anchors=["src/"], violation="shutil\\.which")
    s2 = parse_scar_text(s.to_text())
    assert s2.violation == s.violation


def test_to_text_omits_violation_line_when_absent():
    s = Scar(title="t", type="deadend", severity="high", confidence=0.9,
             status="active", path_anchors=["src/"])
    assert "violation:" not in s.to_text()


def test_violation_with_embedded_double_quotes_roundtrips():
    # #200: a violation regex matching an HTML attribute (id="state") needs a
    # literal double quote. to_text() used to always wrap in double quotes,
    # producing `violation: "id="state""` -- unrecoverable on the next parse,
    # since nothing un-escapes the interior quotes and stripping only removes
    # the outermost quote characters. The stored regex silently stopped
    # matching what it was written for while `lint` still reported it clean.
    regex = 'id="state"[^>]*aria-live|aria-live[^>]*id="state"'
    s = Scar(title="t", type="fence", severity="high", confidence=0.9,
             status="active", path_anchors=["src/"], violation=regex)
    s2 = parse_scar_text(s.to_text())
    assert s2.violation == regex
    compiled = re.compile(s2.violation)
    assert compiled.search('<div id="state" aria-live="polite">')
    assert compiled.search('<div aria-live="polite" id="state">')


def test_violation_single_quoted_source_with_embedded_double_quotes_parses():
    # #200 Path B: an author works around the lack of escaping by wrapping the
    # value in single quotes so the interior double quotes stay literal. The
    # read side used to strip only double quotes, leaving the wrapper single
    # quotes attached -- the regex then began with a literal "'" and could
    # never match real source, even though `scar lint` reported 0 errors.
    text = VALID.replace(
        "status: active\n",
        "violation: 'id=\"state\"[^>]*aria-live|aria-live[^>]*id=\"state\"'\n"
        "status: active\n",
    )
    s = parse_scar_text(text)
    assert s.violation == 'id="state"[^>]*aria-live|aria-live[^>]*id="state"'
    compiled = re.compile(s.violation)
    assert compiled.search('<div id="state" aria-live="polite">')


def test_violation_with_edge_apostrophes_survives_roundtrip():
    # A regex whose content legitimately starts/ends with an apostrophe
    # (matching a single-quoted token like 'use client'). Wrapper removal must
    # take exactly one matching PAIR — char-wise stripping eats the data's own
    # apostrophes, silently broadening the regex, and every re-serialization
    # path persists the corruption.
    scar = Scar(title="t", violation="'use client'")
    again = parse_scar_text(scar.to_text())
    assert again.violation == "'use client'"


def test_violation_emission_stays_double_quoted():
    # .scars/ files are git-shared while scar binaries are per-machine: every
    # released parser removes only double-quote wrappers, so a single-quoted
    # emission reads back with wrapper apostrophes attached on older binaries
    # — regex compiles, lint is clean, tripwire silently dead. Emission must
    # stay double-quoted; _unquote's pair semantics make embedded double
    # quotes recoverable without a wrapper flip.
    scar = Scar(title="t", violation='id="state"')
    line = [ln for ln in scar.to_text().splitlines() if ln.startswith("violation:")][0]
    assert line == 'violation: "id="state""'


def test_existing_evidence_prefixes_still_parse():
    text = """\
---
type: deadend
title: keeps old forms
severity: low
confidence: 0.5
anchors:
  - path: a/
evidence:
  - commit: a3f9c21
  - incident: 2024-prod-outage
  - note: archived 2025-01-01: superseded
status: active
---

Body.
"""
    s = parse_scar_text(text)
    assert s.evidence == [
        "commit: a3f9c21",
        "incident: 2024-prod-outage",
        "note: archived 2025-01-01: superseded",
    ]


# --- command anchors (#175) ---

COMMAND_SCAR = """\
---
id: 4
type: deadend
title: Bare uv sync strips extras
severity: high
confidence: 0.9
created: 2026-07-30
authors: ["kib"]
anchors:
  - command: "uv sync(?!.* --all-extras)"
evidence:
  - issue: 175
status: active
---

Always run uv sync --all-extras.
"""


def test_parse_command_anchor():
    scar = parse_scar_text(COMMAND_SCAR)
    assert scar.command_anchors == ["uv sync(?!.* --all-extras)"]
    assert scar.path_anchors == []


def test_command_anchor_roundtrips_through_to_text():
    scar = parse_scar_text(COMMAND_SCAR)
    again = parse_scar_text(scar.to_text())
    assert again.command_anchors == ["uv sync(?!.* --all-extras)"]


# --- #202: quoted values must survive a write/read round-trip byte-identical.
# to_text() wraps pattern/command/condition in exactly one double-quote pair;
# parse must remove exactly that pair, never edge quote CHARACTERS that are
# part of the value.


def test_pattern_anchor_with_edge_quote_survives_roundtrip():
    scar = Scar(title="t", pattern_anchors=['class="'])
    again = parse_scar_text(scar.to_text())
    assert again.pattern_anchors == ['class="']


def test_command_anchor_with_embedded_quotes_survives_roundtrip():
    scar = Scar(title="t", command_anchors=['grep "foo"'])
    again = parse_scar_text(scar.to_text())
    assert again.command_anchors == ['grep "foo"']


def test_condition_with_edge_quote_survives_roundtrip():
    scar = Scar(title="t", expires_condition='flag="on"')
    again = parse_scar_text(scar.to_text())
    assert again.expires_condition == 'flag="on"'


def test_pattern_anchor_fully_quoted_value_survives_roundtrip():
    # A regex that itself matches a double-quoted token: the wrapper pair is
    # removed once, the value's own quotes stay.
    scar = Scar(title="t", pattern_anchors=['"redis"'])
    again = parse_scar_text(scar.to_text())
    assert again.pattern_anchors == ['"redis"']


def test_single_quoted_command_anchor_still_unwrapped():
    # daimon-0021 protection: a hand-written single-quoted command anchor must
    # not keep its wrapper (silently-dead tripwire).
    text = COMMAND_SCAR.replace(
        '- command: "uv sync(?!.* --all-extras)"',
        "- command: 'uv sync(?!.* --all-extras)'",
    )
    assert parse_scar_text(text).command_anchors == ["uv sync(?!.* --all-extras)"]


def test_quoted_pattern_with_trailing_comment_is_stripped():
    # The template ships trailing comments; a quoted value used to fuse the
    # comment into the regex (compiles, lints clean, never matches).
    text = VALID.replace(
        '- pattern: "redis|aioredis"',
        '- pattern: "redis|aioredis"  # tripwire',
    )
    assert parse_scar_text(text).pattern_anchors == ["redis|aioredis"]


def test_quoted_condition_with_trailing_comment_is_stripped():
    text = VALID.replace(
        'condition: "sessions become re-derivable"',
        'condition: "sessions become re-derivable"  # when to retire',
    )
    assert parse_scar_text(text).expires_condition == "sessions become re-derivable"


def test_quoted_command_with_trailing_comment_is_stripped():
    text = COMMAND_SCAR.replace(
        '- command: "uv sync(?!.* --all-extras)"',
        '- command: "uv sync(?!.* --all-extras)"  # regex',
    )
    assert parse_scar_text(text).command_anchors == ["uv sync(?!.* --all-extras)"]


# --- #203: ONE quote policy. Every quoted field round-trips byte-identical
# through to_text()/parse for any single-line value without edge whitespace.


def test_evidence_note_with_trailing_quote_roundtrips():
    s = Scar(title="t", path_anchors=["src/"], evidence=['note: say "hi"'])
    s2 = parse_scar_text(s.to_text())
    assert s2.evidence == ['note: say "hi"']


NASTY = [
    'id="state"[^>]*aria-live',
    "'use client'",
    '"redis"',
    'class="',
    'foo"',
    "foo'",
    'id="x" state=\'on\'',
    'say "hi"\'',
    "shutil\\.which",
    "a  # not a comment",
    '"foo"  # tail',
]


def test_quoted_fields_roundtrip_property():
    # Pair-removal is the exact inverse of one-pair emission: there is no
    # unrepresentable single-line value (edge whitespace aside, which the
    # field regex trims for every field). This corpus is the receipt.
    for value in NASTY:
        scar = Scar(title="t", pattern_anchors=[value], command_anchors=[value],
                    expires_condition=value, violation=value)
        again = parse_scar_text(scar.to_text())
        assert again.pattern_anchors == [value], value
        assert again.command_anchors == [value], value
        assert again.expires_condition == value, value
        assert again.violation == value, value


# --- #205: revives_if — an archived scar names its resurrection condition.


def test_revives_if_roundtrips_through_the_nasty_corpus():
    """Same raw-regex contract as violation/pattern: wrapper quotes removed,
    nothing un-escaped. Scar #4 is exactly this class of bug — a field the
    serializer writes that the parser cannot read back."""
    for value in NASTY:
        scar = Scar(title="t", path_anchors=["src/"], revives_if=value)
        again = parse_scar_text(scar.to_text())
        assert again.revives_if == value, value


def test_revives_if_absent_emits_no_key():
    """An empty predicate must not write a bare `revives_if:` line — the
    parser would read it back as the empty string, but every existing scar
    would grow a meaningless field on any promote round-trip."""
    text = Scar(title="t", path_anchors=["src/"]).to_text()
    assert "revives_if" not in text


def _scalar_scar(**lines: str) -> str:
    fm = "\n".join(f"{k}: {v}" for k, v in lines.items())
    return f"---\n{fm}\nanchors:\n  - path: src/\n---\n\nbody\n"


@pytest.mark.parametrize("wrapped", ['"{}"', "'{}'", "{}"])
@pytest.mark.parametrize("field,value,attr", [
    ("type", "fence", "type"),
    ("title", "Keep it", "title"),
    ("severity", "high", "severity"),
    ("status", "archived", "status"),
    ("created", "2026-01-02", "created"),
    ("promoted_by", "mara", "promoted_by"),
    ("promoted_by_source", "git", "promoted_by_source"),
])
def test_scalar_quote_style_does_not_change_value(wrapped, field, value, attr):
    s = parse_scar_text(_scalar_scar(**{field: wrapped.format(value)}))
    assert getattr(s, attr) == value


@pytest.mark.parametrize("wrapped", ['"{}"', "'{}'", "{}"])
def test_numeric_scalars_ignore_quote_style(wrapped):
    s = parse_scar_text(_scalar_scar(
        id=wrapped.format("7"), confidence=wrapped.format("0.9")))
    assert s.id == 7
    assert s.confidence == 0.9


@pytest.mark.parametrize("wrapped", ['"{}"', "'{}'", "{}"])
def test_expires_scalars_ignore_quote_style(wrapped):
    text = ("---\ntype: fence\ntitle: t\nanchors:\n  - path: src/\nexpires:\n"
            f"  review_after: {wrapped.format('2027-01-01')}\n"
            f"  review_after_firings: {wrapped.format('12')}\n---\n\nb\n")
    s = parse_scar_text(text)
    assert s.review_after == "2027-01-01"
    assert s.review_after_firings == 12


def test_title_not_wrapped_keeps_its_leading_quoted_word():
    t = '"authors" is reserved in frontmatter'
    assert parse_scar_text(_scalar_scar(title=t)).title == t


def test_quoted_title_trailing_comment_is_dropped():
    s = parse_scar_text(_scalar_scar(title='"Keep it"  # why'))
    assert s.title == "Keep it"


def test_unquoted_title_hash_is_data():
    assert parse_scar_text(_scalar_scar(title="Fix #40 now")).title == "Fix #40 now"


@pytest.mark.parametrize("title", [
    "plain",
    '"authors" is reserved',
    '"quoted" and "again"',
    "'single' wrapped",
    "has: colon and #40",
    '"fully wrapped"',
    "x  # looks like comment",
])
def test_title_roundtrips_through_to_text(title):
    s = Scar(title=title, type="fence", severity="high", confidence=0.9,
             status="active", path_anchors=["src/"])
    assert parse_scar_text(s.to_text()).title == title


def test_promoted_from_parses_and_roundtrips():
    """The candidate a scar was promoted from is its own field, read back
    verbatim, absent (empty) on every scar promoted before it existed."""
    from scar.model import Scar, parse_scar_text
    s = Scar(title="t", path_anchors=["src/"], promoted_from="candidates/tried-x.md")
    text = s.to_text()
    assert "promoted_from: candidates/tried-x.md" in text
    assert parse_scar_text(text).promoted_from == "candidates/tried-x.md"
    assert "promoted_from" not in Scar(title="t", path_anchors=["src/"]).to_text()
    assert parse_scar_text(VALID).promoted_from == ""


def test_promotion_receipt_round_trips_next_to_the_act():
    text = ("---\nid: 3\ntype: fence\ntitle: T\nseverity: high\nconfidence: 0.7\n"
            "promoted_by: kibukx\npromotion_act: a.b.c\npromotion_receipt: uEiAbc123\n"
            "anchors:\n  - path: src/x.py\nstatus: active\n---\n\nBody.\n")
    scar = parse_scar_text(text)
    assert scar.promotion_receipt == "uEiAbc123"
    out = scar.to_text()
    assert out.index("promotion_act: a.b.c") < out.index("promotion_receipt: uEiAbc123")
    assert parse_scar_text(out).promotion_receipt == "uEiAbc123"


def test_a_scar_without_a_receipt_writes_no_receipt_key():
    scar = parse_scar_text("---\nid: 3\ntype: fence\ntitle: T\nseverity: high\n"
                           "confidence: 0.7\nanchors:\n  - path: src/x.py\n"
                           "status: active\n---\n\nBody.\n")
    assert scar.promotion_receipt == ""
    assert "promotion_receipt" not in scar.to_text()


def _with_authors(raw: str) -> Scar:
    return parse_scar_text(
        f"---\ntype: fence\ntitle: t\nauthors: {raw}\nanchors:\n  - path: a/\nstatus: active\n---\n\nb\n")


@pytest.mark.parametrize("raw, expected", [
    ('["codex"]', ["codex"]),
    ('["codex"]   # who drafted it, not the reviewer', ["codex"]),
    ('["a", "b"]  # two of them', ["a", "b"]),
    ('["a, b", "c"]', ["a, b", "c"]),
    ('["a # b"]  # real comment', ["a # b"]),
    ("['codex']", ["codex"]),
    ("['codex', 'x']  # c", ["codex", "x"]),
    ("[codex, mara]", ["codex", "mara"]),
    ("[codex, mara]  # c", ["codex", "mara"]),
    ('["a",]', ["a"]),
    ("[]", []),
    ("[]  # none yet", []),
])
def test_authors_flow_list_forms(raw, expected):
    s = _with_authors(raw)
    assert s.authors == expected
    assert s.unreadable_fields == []


@pytest.mark.parametrize("raw", [
    '["codex"', '"codex"', "codex", '["a" x]', "[a,,b]", '["a"] junk',
    "[a, b # c]", '["unterminated]',
])
def test_malformed_authors_is_flagged_not_guessed(raw):
    s = _with_authors(raw)
    assert s.authors == []
    assert s.unreadable_fields == ["authors"]


@pytest.mark.parametrize("authors", [
    ["codex"], ["a, b", "c"], ["has # hash"], ["x'y"], ["it's", "z"],
])
def test_authors_round_trip(authors):
    s = Scar(title="t", path_anchors=["src/"], authors=authors)
    assert parse_scar_text(s.to_text()).authors == authors


@pytest.mark.parametrize("empty_key", ["title", "created", "type", "severity", "status"])
def test_field_does_not_cross_newlines(empty_key):
    """An empty `key:` must not capture the NEXT line: _field's `\\s*` after the
    colon matched the newline, so `title:` then `severity: high` read the title
    as "severity: high"."""
    lines = {
        "title": "title:",
        "created": "created:",
        "type": "type:",
        "severity": "severity:",
        "status": "status:",
    }
    front = ["---", "id: 1", lines[empty_key], "confidence: 0.7", "---", "", "body"]
    s = parse_scar_text("\n".join(front) + "\n")
    assert s.confidence == 0.7
    for value in (s.title, s.created, s.type, s.severity, s.status):
        assert "confidence" not in value
    # An empty value is empty, never the field's default (missing key is not a
    # value): where the default means something the name is recorded unreadable.
    empty = {"title": s.title == "", "created": s.created == "", "type": s.type == "",
             "severity": s.severity == "", "status": s.status == ""}
    assert empty[empty_key]
    assert (empty_key in s.unreadable_fields) == (empty_key in ("type", "severity", "status"))


_SIBLING = {"path": ("symbol", "symbol_anchors"), "pattern": ("path", "path_anchors"),
            "symbol": ("path", "path_anchors"), "command": ("path", "path_anchors")}


@pytest.mark.parametrize("kind", ["path", "pattern", "symbol", "command"])
def test_empty_anchor_value_does_not_swallow_next_line(kind):
    """The list regexes had the same flaw as `_field`: `\\s*` after the colon
    matched the newline, so an empty `- path:` captured the NEXT line as its
    value and the sibling anchor vanished."""
    other, attr = _SIBLING[kind]
    front = ["---", "id: 1", "type: deadend", "title: T", "anchors:", f"  - {kind}:",
             f"  - {other}: keep", "---", "", "body"]
    s = parse_scar_text("\n".join(front) + "\n")
    assert getattr(s, attr) == ["keep"]
    assert getattr(s, f"{kind}_anchors") == []


def test_empty_evidence_value_does_not_swallow_next_line():
    front = ["---", "id: 1", "type: deadend", "title: T", "evidence:", "  - note:",
             "  - url: https://e.example", "---", "", "body"]
    s = parse_scar_text("\n".join(front) + "\n")
    assert s.evidence == ["url: https://e.example"]


# A value on the line AFTER its key belongs to the key only when that line is
# indented deeper than the key's own line (YAML continuation). Released parsers
# read these forms, so a consumer's file must keep parsing the same way.

def _fm(*lines: str) -> str:
    return "\n".join(["---", "id: 1", "type: deadend", *lines, "---", "", "body", ""])


def test_continuation_line_scalars_are_read():
    s = parse_scar_text(_fm("title:", "  Multi line", "violation:", "  'foo\\('",
                            "severity:", "    high"))
    assert s.title == "Multi line"
    assert s.violation == "foo\\("
    assert s.severity == "high"


def test_continuation_line_list_values_are_read():
    s = parse_scar_text(_fm("title: T", "anchors:", "  - pattern:", "      'bar\\('",
                            "  - path:", "      src/", "evidence:", "  - commit:",
                            "      abc1234"))
    assert s.pattern_anchors == ["bar\\("]
    assert s.path_anchors == ["src/"]
    assert s.evidence == ["commit: abc1234"]


def test_continuation_skips_blank_lines_like_released_parsers():
    s = parse_scar_text(_fm("title:", "", "  Spaced"))
    assert s.title == "Spaced"


def test_a_following_line_at_the_same_or_lower_indent_is_never_swallowed():
    s = parse_scar_text(_fm("title:", "violation: v"))
    assert (s.title, s.violation) == ("", "v")
    s = parse_scar_text(_fm("title: T", "expires:", "  condition:", "  review_after: 2030-01-01"))
    assert (s.expires_condition, s.review_after) == ("", "2030-01-01")


# --- amendment keys (#528) ----------------------------------------------------

BASE = "u" + "A" * 46


def _with_amends(line: str) -> str:
    return VALID.replace("---\nid: 7\n", f"---\n{line}\nid: 7\n", 1)


def test_amends_roundtrip():
    s = parse_scar_text(_with_amends(f"amends: 3\namends_base: {BASE}"))
    assert (s.amends, s.amends_base, s.has_amendment_keys) == (3, BASE, True)
    assert s.unreadable_fields == []
    text = s.to_text()
    assert text.startswith(f"---\namends: 3\namends_base: {BASE}\nid: 7\n")
    again = parse_scar_text(text)
    assert (again.amends, again.amends_base) == (3, BASE)


def test_no_amends_bytes_unchanged():
    s = parse_scar_text(VALID)
    assert s.amends is None and s.amends_base == "" and not s.has_amendment_keys
    assert "amends" not in s.to_text()
    assert s.to_text() == parse_scar_text(s.to_text()).to_text()


@pytest.mark.parametrize("raw", ["abc", "3.5", "", "[3]", "0", "-2"])
def test_malformed_amends_is_unreadable(raw):
    s = parse_scar_text(_with_amends(f"amends: {raw}"))
    assert "amends" in s.unreadable_fields
    assert s.amends is None
    assert s.has_amendment_keys
    assert s.title == "Redis sessions failed"  # an empty value cannot eat the next line


def test_amends_absent_is_not_amendment():
    s = parse_scar_text(VALID)
    assert "amends" not in s.unreadable_fields
    assert not s.has_amendment_keys


def test_amends_inline_comment_tolerated():
    s = parse_scar_text(_with_amends("amends: 3  # the scar to change"))
    assert s.amends == 3 and "amends" not in s.unreadable_fields


# --- a line break in a single-line field cannot start a key (#528) -----------

# The line ends of the format are LF and the CR the file layer translates; the other separators are
# ordinary characters and tests/test_line_end_parity.py pins that they round-trip.
LINE_BREAKS = ["\n", "\r"]
SINGLE_LINE_FIELDS = {
    "title": "x", "type": "x", "severity": "x", "created": "x", "promoted_by": "x",
    "promoted_by_source": "x", "promoted_from": "x", "promotion_act": "x",
    "promotion_receipt": "x", "expires_condition": "x", "review_after": "x",
    "violation": "x", "revives_if": "x", "status": "x", "amends_base": "x",
    "authors": ["x"], "path_anchors": ["x"], "pattern_anchors": ["x"],
    "symbol_anchors": ["x"], "command_anchors": ["x"], "evidence": ["note: x"],
}


@pytest.mark.parametrize("brk", LINE_BREAKS, ids=lambda b: f"U+{ord(b):04X}")
@pytest.mark.parametrize("name", sorted(SINGLE_LINE_FIELDS))
def test_to_text_refuses_a_line_break_in_a_single_line_field(name, brk):
    from scar.model import LineBreakInField
    value = SINGLE_LINE_FIELDS[name]
    value = [value[0] + brk + "amends: 1"] if isinstance(value, list) else value + brk + "amends: 1"
    scar = Scar(title="T", status="candidate", authors=["a"])
    setattr(scar, name, value)
    with pytest.raises(LineBreakInField, match=name):
        scar.to_text()


def test_the_body_keeps_its_line_breaks():
    s = Scar(title="T", authors=["a"], body="one\ntwo\u2028three")
    assert parse_scar_text(s.to_text()).body == "one\ntwo\u2028three"


def test_the_injected_title_never_reaches_a_file():
    s = Scar(title="Tried X\namends: 1", status="candidate", authors=["a"])
    with pytest.raises(ValueError):
        s.to_text()
