"""The parity corpus (#532): every frontmatter shape the reader is judged on.

Stdlib only and pure enumeration: no randomness, no clock, no I/O, and no import
of `scar`, so two builds are byte-identical and no label can come from the code
under test. Each case is (case_id, cls, text, targets).

`cls` is `preserve:<shape>` (the shape must read exactly as 0.40.0 does) or
`change:<shape>` (the shape may read differently, but only through an allow-list
entry that gives a reason). `targets` are the Scar fields the case's mutation
aims at, recorded where the case is built: a `change:*` case may differ from the
release ONLY in those fields (compare.check enforces it), so a reader that also
loses a neighbouring field fails even when its class is allowed.

Class labels come from the rules written below (CONT_OUTCOME, STRIPS_COMMENT,
NUMERIC), each stated as YAML semantics or as a fact about the 0.40.0 release
that a test re-derives from the snapshot. None is computed by a helper that
copies the reader's own geometry.

Texts are stored the way the file layer hands them to the parser: newlines
translated to LF (`read_scar_text`). Cases that collapse to the same text after
that translation are dropped, first one wins, so a CR or CRLF variant is not a
second case. Two cases with one text and different labels are a bug here.
"""
from __future__ import annotations

from typing import NamedTuple


class Case(NamedTuple):
    case_id: str
    cls: str
    text: str
    # The Scar fields the case's mutation aims at, written where the case is
    # built (never read back from the reader). A `change:*` case may differ from
    # the release only in these fields; a `preserve:*` case has none.
    targets: tuple = ()


# (name, line). Names are unique handles, not always the YAML key.
BASE = [
    ("id", "id: 7"),
    ("type", "type: landmine"),
    ("title", "title: Do not touch the cache"),
    ("severity", "severity: high"),
    ("confidence", "confidence: 0.8"),
    ("created", "created: 2026-01-01"),
    ("authors", 'authors: ["claude-code"]'),
    ("promoted_by", "promoted_by: Alice"),
    ("promoted_by_source", "promoted_by_source: explicit"),
    ("promoted_from", "promoted_from: candidates/x.md"),
    ("anchors", "anchors:"),
    ("path", "  - path: src/cache.py"),
    ("pattern", '  - pattern: "cache_\\w+"'),
    ("symbol", "  - symbol: Cache.get"),
    ("command", '  - command: "rm -rf build"'),
    ("evidence", "evidence:"),
    ("commit", "  - commit: abc1234"),
    ("note", "  - note: something happened"),
    ("expires", "expires:"),
    ("condition", '  condition: "when cache goes"'),
    ("review_after", "  review_after: 2027-01-01"),
    ("review_after_firings", "  review_after_firings: 5"),
    ("violation", 'violation: "cache_bad"'),
    ("revives_if", 'revives_if: "cache_back"'),
    ("status", "status: active"),
]
CONTAINERS = ("anchors", "evidence", "expires")
LINES = [line for _, line in BASE]

# The Scar field each BASE line feeds (the container lines feed none).
FIELD_OF = {
    "id": "id", "type": "type", "title": "title", "severity": "severity",
    "confidence": "confidence", "created": "created", "authors": "authors",
    "promoted_by": "promoted_by", "promoted_by_source": "promoted_by_source",
    "promoted_from": "promoted_from", "path": "path_anchors",
    "pattern": "pattern_anchors", "symbol": "symbol_anchors",
    "command": "command_anchors", "commit": "evidence", "note": "evidence",
    "condition": "expires_condition", "review_after": "review_after",
    "review_after_firings": "review_after_firings", "violation": "violation",
    "revives_if": "revives_if", "status": "status",
}
LIST_NAMES = ("path", "pattern", "symbol", "command", "commit", "note")  # `- key:` lines
NESTED_NAMES = ("condition", "review_after", "review_after_firings")  # `  key:` under expires
NUMERIC = ("id", "confidence", "review_after_firings")  # read as a number

# ---------------------------------------------------------------------------
# Rule 1, YAML 1.2 (block scalars, 8.1 and 7.3): a value that is not on the key's
# own line continues on a later line only if that line is indented MORE than the
# key line; a block-sequence item is measured at its dash. YAML forbids tabs as
# indentation; this project (SPEC, "Reading the frontmatter") counts a tab as 8
# columns. Outcome per (key kind, continuation line), written out by hand:
#   c0 = a key at column 0; d2 = `  - key:` (dash at column 2); i2 = `  key:`.
# The continuation shapes are the `conts` below: sp4 = 4 spaces, sp1 = 1 space,
# sp2 = 2 spaces, tab = one tab (8), mixed = space then tab (8), blank_sp4 = a
# blank line then 4 spaces, blank_ws = a spaces-only line then 6 spaces, same =
# the key's own column.
CONT_OUTCOME = {
    ("c0", "c_none"): "empty",  # the next line is the next key, never deeper
    ("c0", "c_sp4"): "continuation", ("c0", "c_sp1"): "continuation",
    ("c0", "c_sp2"): "continuation", ("c0", "c_tab"): "continuation",
    ("c0", "c_mixed"): "continuation", ("c0", "c_blank_sp4"): "continuation",
    ("c0", "c_blank_ws"): "continuation", ("c0", "c_same"): "empty",
    ("d2", "c_none"): "empty",
    ("d2", "c_sp4"): "continuation", ("d2", "c_sp1"): "empty",
    ("d2", "c_sp2"): "empty", ("d2", "c_tab"): "continuation",
    ("d2", "c_mixed"): "continuation", ("d2", "c_blank_sp4"): "continuation",
    ("d2", "c_blank_ws"): "continuation", ("d2", "c_same"): "empty",
    ("i2", "c_none"): "empty",
    ("i2", "c_sp4"): "continuation", ("i2", "c_sp1"): "empty",
    ("i2", "c_sp2"): "empty", ("i2", "c_tab"): "continuation",
    ("i2", "c_mixed"): "continuation", ("i2", "c_blank_sp4"): "continuation",
    ("i2", "c_blank_ws"): "continuation", ("i2", "c_same"): "empty",
}

# Rule 2, a fact about the 0.40.0 release: a value followed by `  # note` loses
# the note for these keys and keeps it for the others (title, pattern, command,
# and every list or evidence value that starts with `#`: a reference such as
# `- issue: #42` is data). tests/test_parity_0_40_0.py re-derives this set from
# the snapshot, so it cannot drift from what the release did. Owner ruling
# (REQ-05): `key: # x` is empty, but only for a scalar key that strips the note.
STRIPS_COMMENT = ("id", "type", "severity", "confidence", "created", "authors",
                  "promoted_by", "promoted_by_source", "promoted_from", "condition",
                  "review_after", "review_after_firings", "violation", "revives_if",
                  "status", "path", "symbol", "commit", "note")


# Fact about 0.40.0, re-derived from the snapshot by the tests: these keys strip a
# trailing `  # x` but keep a value that STARTS with `#` (`violation: #x` is the
# regex `#x`), so a leading `#` is data for them like it is for title, pattern,
# command and every `- key:` item. Owner ruling (M5): they read as released.
COMMENT_IS_DATA = ("violation", "revives_if", "condition")


def comment_only_class(name: str) -> str:
    """`name: # x` is empty (REQ-05) for a scalar that strips a trailing note and
    reads a leading `#` as a comment; for title, pattern, command, violation,
    revives_if, condition and any `- key:` item it is data, as released. A deeper
    line below does not change that: a comment is not a value, and the key does
    not continue past it (the shape is ambiguous, so it is unreadable)."""
    if name in STRIPS_COMMENT and name not in LIST_NAMES and name not in COMMENT_IS_DATA:
        return "change:comment_only"
    return "preserve:comment_data"


# Rule 3, signed record and blocking set (SPEC, "Reading the frontmatter"): the
# fields whose unreadable value changes `hash` / `fires`. Used only by the
# compare step to decide which aspect differences follow from a case's targets.
RECORDED_FIELDS = ("id", "type", "title", "severity", "promoted_from", "path_anchors",
                   "pattern_anchors", "symbol_anchors", "command_anchors")
FIRING_FIELDS = RECORDED_FIELDS + ("status",)
# Fields read as plain text: when one is newly unreadable it holds "" (or None for
# promoted_by_source), never the next line and never a default (SPEC contract).
EMPTY_TEXT_FIELDS = ("type", "title", "severity", "created", "promoted_by", "promoted_from",
                     "promotion_act", "promotion_receipt", "expires_condition", "review_after",
                     "violation", "revives_if", "amends_base", "status")
# Words a lint message about a target field may use for it.
# A target that is no Scar field: the lint check of the anchors block.
LINT_ANCHOR_KINDS = "lint:anchor_kinds"
LINT_WORDS = {
    LINT_ANCHOR_KINDS: ("unsupported anchor type",),
    "path_anchors": ("path",), "pattern_anchors": ("pattern",),
    "symbol_anchors": ("symbol",), "command_anchors": ("command",),
    "evidence": ("evidence", "commit", "pr:", "issue", "incident", "note", "url"),
    "expires_condition": ("expires", "condition"),
    "review_after_firings": ("review_after",),
    "promoted_by_source": ("promoted_by",),
    "promotion_act": ("promotion",), "promotion_receipt": ("promotion",),
}


# An unreadable name that is a second reason for a field, mapped to the field.
UNREADABLE_OF = {"authors_empty": "authors", "amends_duplicate": "amends"}  # model.UNREADABLE_OF + 1


def lint_words(field: str) -> tuple:
    return (field,) + LINT_WORDS.get(field, ())


def _lf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def render(lines: list[str], body: str = "Body text.\n") -> str:
    return "---\n" + "\n".join(lines) + "\n---\n\n" + body


def _index(name: str) -> int:
    return next(i for i, (n, _) in enumerate(BASE) if n == name)


def _key(line: str) -> str:
    s = line.strip()
    if s.startswith("-"):
        s = s[1:].strip()
    return s.split(":")[0]


def _value(line: str) -> str:
    return line.partition(":")[2].strip()


def _indent_and_dash(line: str) -> tuple[str, str]:
    ind = line[: len(line) - len(line.lstrip())]
    return ind, ("- " if line.strip().startswith("-") else "")


def _bare(name: str, line: str) -> str:
    """The line with an UNQUOTED value (a quoted value hides whether a trailing
    note is stripped, so the rule-2 test needs the bare form)."""
    if name == "authors":
        return "authors: [bare]"
    if _value(line).startswith(('"', "'")):
        return line.partition(":")[0] + ": bare"
    return line


def _kind(name: str) -> str:
    return "d2" if name in LIST_NAMES else "i2" if name in NESTED_NAMES else "c0"


# The Scar fields whose value is written quoted, so a blank one reads back as it
# was (pattern, command, violation, revives_if, the expires condition).
BLANK_KEPT = ("pattern_anchors", "command_anchors", "violation", "revives_if", "expires_condition")

DROPPED_ON_REWRITE = "change:dropped_on_rewrite"
# Unreadable names the writer still writes back raw (#528), so they never count.
_WRITTEN_RAW = ("amends", "amends_duplicate")


def dropped_on_rewrite(old: dict) -> bool:
    """The content rule behind DROPPED_ON_REWRITE, over a 0.40.0 observation
    (a snapshot row): the released reader recorded a field unreadable AND its
    rewrite succeeded, so it wrote the scar back with that value gone. The
    writer now refuses (owner ruling: provenance such as `authors` is not
    exempt; dropping it on a rewrite is laundering). It names a content shape,
    never a case id, and the compare step applies it to the `rewrite` aspect
    only, so every other aspect of such a case must still match exactly."""
    parsed = old["parsed"]
    names = parsed.get("unreadable_fields") if isinstance(parsed, dict) else None
    names = [n for n in names or [] if n not in _WRITTEN_RAW]
    return bool(names) and str(old["rewrite"]).startswith("ok:")


REQUIRED_MISSING = "change:required_missing"


def required_missing(old: dict) -> bool:
    """The content rule behind REQUIRED_MISSING, over a 0.40.0 observation: the
    scar has no title at all and its rewrite succeeded, so 0.40.0 wrote a bare
    `title:` that swallowed the next line when it was read again. The writer now
    refuses a scar with no title. Applied to the `rewrite` and `roundtrip`
    aspects only; every other aspect of the case must still match."""
    parsed = old["parsed"]
    return (isinstance(parsed, dict) and parsed.get("title") == ""
            and str(old["rewrite"]).startswith("ok:"))


WRITER_NOT_INVERSE = "change:writer_not_inverse"


def writer_not_inverse(old: dict) -> bool:
    """The content rule behind WRITER_NOT_INVERSE, over a 0.40.0 observation: its
    rewrite succeeded and what it wrote reads back as another scar than it read
    (a source with no promoter dropped, a value written bare that reads as
    empty). The writer is now the exact inverse of the reader. Applied to the
    `rewrite` and `roundtrip` aspects only."""
    return str(old["rewrite"]).startswith("ok:") and bool(old["roundtrip"])


def matrix_class(name: str, vn: str, cn: str) -> str:
    """Class of base line `name` rewritten as variant `vn` followed by
    continuation `cn`, from rules 1 and 2 and the facts of each variant."""
    if vn in ("empty", "space", "tab", "nbsp"):
        if CONT_OUTCOME[(_kind(name), cn)] == "continuation":
            # the text on the later line is `CONT`: a number field cannot read it
            return "change:bad_number" if name in NUMERIC else "preserve:continuation"
        return "change:empty_key"
    if vn in ("dq", "sq"):
        return "change:quoted_empty"
    if vn == "bq":  # `key: " "`: blank once quoted, but only a field the writer quotes keeps it
        return "preserve:blank_quoted" if FIELD_OF[name] in BLANK_KEPT else "change:quoted_empty"
    if vn in ("comment", "comment2", "hashval"):
        return comment_only_class(name)
    if vn == "nbspv":  # `key:<NBSP>high`: the value is `high`
        return "change:bad_number" if name in NUMERIC else "preserve:nbspv"
    return "preserve:spcolon"  # `key : x` is not the key `key:` at all


def build_cases() -> list[Case]:
    out: list[Case] = []
    seen: dict[str, str] = {}

    def add(case_id: str, cls: str, text: str, targets: tuple = ()) -> None:
        text = _lf(text)
        assert cls.split(":", 1)[0] in ("preserve", "change"), cls
        if text in seen:
            # the same bytes are one case: only preserve against change is a
            # contradiction (which change shape it is, the first label says)
            same = seen[text].split(":", 1)[0] == cls.split(":", 1)[0]
            assert same, f"{case_id}: same text labeled {cls} and {seen[text]}"
            return
        assert bool(targets) == cls.startswith("change:"), (case_id, cls, targets)
        seen[text] = cls
        out.append(Case(case_id, cls, text, tuple(targets)))

    def swap(name: str, new_lines: list[str]) -> list[str]:
        i = _index(name)
        return LINES[:i] + new_lines + LINES[i + 1:]

    def swap_run(first: str, last: str, new_lines: list[str]) -> list[str]:
        return LINES[:_index(first)] + new_lines + LINES[_index(last) + 1:]

    def T(name: str) -> tuple:
        return (FIELD_OF[name],)

    add("base", "preserve:base", render(LINES))

    # --- the seven #532 findings, first so their ids win a dedupe ---
    add("f1_empty_last_status", "change:empty_key", render(swap("status", ["status:"])), T("status"))
    for name in ("title", "severity", "type", "violation", "condition",
                 "promoted_by", "commit", "path"):
        line = BASE[_index(name)][1]
        ind, dash = _indent_and_dash(line)
        add(f"f2_empty_{name}_swallows_next", "change:empty_key",
            render(swap(name, [f"{ind}{dash}{_key(line)}:"])), T(name))
    add("f3_quoted_empty_path", "change:quoted_empty",
        render(swap("path", ['  - path: ""', "  - path: src/a.py"])), T("path"))
    add("f3_quoted_empty_commit", "change:quoted_empty",
        render(swap("commit", ['  - commit: ""'])), T("commit"))
    add("f3_squoted_empty_note", "change:quoted_empty",
        render(swap("note", ["  - note: ''"])), T("note"))
    add("f4_empty_note_rewrite", "change:empty_key",
        render(swap("note", ["  - note:", "  - pr: 12"])), T("note"))
    add("f5_deeper_continuation", "preserve:continuation",
        render(swap("title", ["title:", "", "    Deep"])))
    add("f5_continuation_first_line_only", "preserve:continuation",
        render(swap("title", ["title:", "  Multi", "  line"])))
    add("f5_list_cont_deeper_than_dash", "preserve:continuation",
        render(swap("path", ["  - path:", "    src/x.py"])))
    add("f6_confidence_abc", "change:bad_number",
        render(swap("confidence", ["confidence: abc"])), T("confidence"))
    add("f6_confidence_dq_empty", "change:quoted_empty",
        render(swap("confidence", ['confidence: ""'])), T("confidence"))
    add("f7_nbsp_after_colon", "preserve:nbspv", render(swap("title", ["title:\u00a0T"])))
    add("f7_spaced_colon", "preserve:spcolon", render(swap("title", ["title : T"])))

    # --- per key matrix ---
    empties = {
        "empty": lambda i, d, k: f"{i}{d}{k}:",
        "space": lambda i, d, k: f"{i}{d}{k}:   ",
        "tab": lambda i, d, k: f"{i}{d}{k}:\t",
        "nbsp": lambda i, d, k: f"{i}{d}{k}:\u00a0",
        "dq": lambda i, d, k: f'{i}{d}{k}: ""',
        "sq": lambda i, d, k: f"{i}{d}{k}: ''",
        "comment": lambda i, d, k: f"{i}{d}{k}: # x",
        "comment2": lambda i, d, k: f"{i}{d}{k}:  # x",
        "nbspv": lambda i, d, k: f"{i}{d}{k}:\u00a0high",
        "spcolon": lambda i, d, k: f"{i}{d}{k} : x",
        "bq": lambda i, d, k: f'{i}{d}{k}: " "',
        "hashval": lambda i, d, k: f"{i}{d}{k}: #x",
    }
    conts = {
        "c_none": [],
        "c_sp4": ["    CONT"],
        "c_sp1": [" CONT"],
        "c_sp2": ["  CONT"],
        "c_tab": ["\tCONT"],
        "c_mixed": [" \tCONT"],
        "c_blank_sp4": ["", "    CONT"],
        "c_blank_ws": ["   ", "      CONT"],
    }
    for name, line in BASE:
        if name in CONTAINERS:
            continue
        ind, dash = _indent_and_dash(line)
        k = _key(line)
        for vn, vf in empties.items():
            for cn, cl in conts.items():
                if vn in ("comment", "comment2", "hashval") and cn in ("c_sp4", "c_tab"):
                    pass  # `key: # x` then a deeper line: a comment is no value (I2)
                elif vn not in ("empty", "space", "tab") and cn != "c_none":
                    continue
                if vn in ("space", "tab") and cn not in ("c_none", "c_sp4"):
                    continue  # the gap shape is the point here, not every continuation
                cls = matrix_class(name, vn, cn)
                add(f"{name}:{vn}:{cn}", cls, render(swap(name, [vf(ind, dash, k)] + cl)),
                    T(name) if cls.startswith("change:") else ())
        add(f"{name}:valplus_sp4", "preserve:valplus", render(swap(name, [line, "    EXTRA"])))
        add(f"{name}:dup", "preserve:duplicate_key",
            render(swap(name, [line, f"{ind}{dash}{k}: DUP"])))
        for un, uw in (("nbspind", "\u00a0"), ("vtind", "\x0b"), ("u2028ind", "\u2028")):
            add(f"{name}:{un}", "preserve:unicode_indent", render(swap(name, [uw + line.lstrip()])))
        add(f"{name}:tabind", "preserve:tabind", render(swap(name, ["\t" + line.lstrip()])))
        add(f"{name}:blankbefore", "preserve:blank_line", render(swap(name, ["", line])))
        add(f"{name}:trail_nbsp", "preserve:trailing_unicode_space", render(swap(name, [line + "\u00a0"])))
        add(f"{name}:trail_ff", "preserve:trailing_unicode_space", render(swap(name, [line + "\x0c"])))
        add(f"{name}:trail_cmt", "preserve:trail_comment",
            render(swap(name, [_bare(name, line) + "  # x"])))
        add(f"{name}:midcr", "preserve:midcr", render(swap(name, [line + "\rstatus: active"])))
        add(f"{name}:absent", "preserve:absent", render(swap(name, [])))
        same = matrix_class(name, "empty", "c_same")
        add(f"{name}:e_same", same,
            render(swap(name, [f"{ind}{dash}{k}:", ind + "CONT"])),
            T(name) if same.startswith("change:") else ())
        # the last line of the block, empty: nothing follows to swallow or to continue
        add(f"{name}:empty_last", "change:empty_key",
            render(swap(name, []) + [f"{ind}{dash}{k}:"]), T(name))

    # --- tab geometry of a list item (measured at the dash, tab = 8) ---
    add("tabdash_path_empty_tabcont", "change:tab_same_indent",
        render(swap("path", ["\t- path:", "\tCONT"])), T("path"))
    add("path_empty_tabcont_deeper", "preserve:continuation",
        render(swap("path", ["  - path:", "\tsrc/t.py"])))
    add("path_empty_deeper6", "preserve:continuation",
        render(swap("path", ["  - path:", "      deeper.py"])))
    add("pattern_empty_deeper", "preserve:continuation",
        render(swap("pattern", ["  - pattern:", '      "deep\\w"'])))

    # --- a dash on its own line, the key on a deeper line (YAML 1.2 8.2.1: the
    # entry's mapping starts on the next line). Every list kind and evidence. ---
    items = [("path", "src/cache.py"), ("pattern", '"cache_\\w+"'), ("symbol", "Cache.get"),
             ("command", '"rm -rf build"'), ("commit", "abc1234"), ("note", "something happened")]
    for name, value in items:
        key = _key(dict(BASE)[name])
        for vn, lines in (("sp4", ["  -", f"    {key}: {value}"]),
                          ("sp3", ["  -", f"   {key}: {value}"]),
                          ("blank", ["  -", "", f"    {key}: {value}"]),
                          ("trail_sp", ["  - ", f"    {key}: {value}"]),
                          ("two", ["  -", f"    {key}: {value}", "  -", f"    {key}: {value}2"])):
            add(f"dash_own:{name}:{vn}", "preserve:dash_own_line", render(swap(name, lines)))
    for key, value in (("pr", "12"), ("issue", "42"), ("incident", "INC-7"), ("url", "https://x.com/a")):
        add(f"dash_own:{key}", "preserve:dash_own_line",
            render(swap("note", ["  -", f"    {key}: {value}"])))

    # --- a dash alone on its line whose key is NOT on a deeper line (B1). YAML 1.2
    # 8.2.1: the entry's mapping starts on the next line only when that line is
    # indented deeper than the dash. At the dash's own column or shallower the
    # dash is a null entry, and 0.40.0 read the key as the item all the same, so
    # the file means two things: the list is unreadable (fail closed). ---
    for name, value in items:
        key = _key(dict(BASE)[name])
        for vn, lines in (("same", ["  -", f"  {key}: {value}"]),
                          ("shallow", ["  -", f" {key}: {value}"]),
                          ("col0", ["  -", f"{key}: {value}"]),
                          ("deeper_dash", ["    -", f"  {key}: {value}"]),
                          ("blank_same", ["  -", "", f"  {key}: {value}"]),
                          ("trail_sp_same", ["  - ", f"  {key}: {value}"])):
            add(f"dash_orphan:{name}:{vn}", "change:dash_orphan", render(swap(name, lines)),
                T(name))
    for key, value in (("pr", "12"), ("issue", "42"), ("incident", "INC-7"), ("url", "https://x.com/a")):
        add(f"dash_orphan:{key}:same", "change:dash_orphan",
            render(swap("note", ["  -", f"  {key}: {value}"])), ("evidence",))

    # --- a dash alone on its line, then a SCALAR key on a deeper line (I1). It is
    # the entry's key by YAML, and 0.40.0 read it as the scalar (its `_field` took
    # any leading whitespace): both readings at once, so the scalar and the list
    # block around it are unreadable, never a default and never a firing change. ---
    scalar_lines = [("id", "id: 7"), ("type", "type: landmine"), ("title", "title: Do not touch the cache"),
                    ("severity", "severity: high"), ("confidence", "confidence: 0.8"),
                    ("created", "created: 2026-01-01"), ("authors", 'authors: ["claude-code"]'),
                    ("promoted_by", "promoted_by: Alice"), ("promoted_from", "promoted_from: candidates/x.md"),
                    ("violation", 'violation: "cache_bad"'), ("revives_if", 'revives_if: "cache_back"'),
                    ("status", "status: archived")]
    anchor_lists = ("path_anchors", "pattern_anchors", "symbol_anchors", "command_anchors")
    for name, line in scalar_lines:
        lines_ = swap(name, ["  -", "    " + line])  # in place: the block above is no list
        add(f"dash_scalar:{name}", "change:dash_scalar", render(lines_), T(name))
        # inside the anchors block, and inside the evidence block
        for where, after, tgt in (("anchors", "anchors:", anchor_lists), ("evidence", "evidence:", ("evidence",))):
            body = [ln for n, ln in BASE if n != name]
            at = body.index(after) + 1
            body[at:at] = ["  -", "    " + line]
            add(f"dash_scalar:{where}:{name}", "change:dash_scalar", render(body), T(name) + tgt)
    for name in ("condition", "review_after", "review_after_firings"):
        line = dict(BASE)[name].strip()
        add(f"dash_scalar:{name}", "change:dash_scalar",
            render(swap(name, ["  -", "    " + line])), T(name))

    # --- `- key:` empty, then a deeper line that is itself an item (M2). The value
    # would be `- path: x` for the first and a second item for the next: two
    # readings, so the list is unreadable. ---
    for name, value in items:
        key = _key(dict(BASE)[name])
        add(f"dash_in_value:{name}", "change:ambiguous_item",
            render(swap(name, [f"  - {key}:", f"    - {key}: {value}"])), T(name))

    # --- a dash-keyed item named like a scalar is the item's key, not the scalar
    # (0.40.0 only read a scalar at the start of its line) ---
    for name, line in (("status", "status: archived"), ("severity", "severity: low"),
                       ("type", "type: fence"), ("title", "title: DASH"), ("id", "id: 99"),
                       ("confidence", "confidence: 0.1"), ("created", "created: 1999-01-01"),
                       ("violation", 'violation: "dash"'), ("promoted_by", "promoted_by: Zed"),
                       ("promoted_from", "promoted_from: candidates/z.md"), ("authors", "authors: [z]"),
                       ("revives_if", 'revives_if: "dash"')):
        body = list(LINES)
        at = body.index("anchors:") + 1
        body[at:at] = ["  - " + line]
        add(f"dash_not_scalar:{name}", "preserve:dash_not_scalar", render(body))

    # --- the tab is eight columns (SPEC): a tab continuation is deeper than a key
    # indented less than 8 and not deeper than one indented 8 or more ---
    for ind, cls in ((4, "preserve:continuation"), (6, "preserve:continuation"),
                     (8, "change:tab_same_indent"), (10, "change:tab_same_indent")):
        sp = " " * ind
        t_ = ("title",) if cls.startswith("change") else ()
        add(f"tab8:title:{ind}", cls, render(swap("title", [f"{sp}title:", "\tCONT"])), t_)
        t_ = ("path_anchors",) if cls.startswith("change") else ()
        add(f"tab8:path:{ind}", cls, render(swap("path", [f"{sp}- path:", "\tCONT"])), t_)

    # --- an act or receipt that is only blanks once quoted is empty, not " " ---
    for key in ("promotion_act", "promotion_receipt"):
        for label, val in (("dq", '""'), ("sq", "''"), ("dq_blank", '" "'), ("sq_blank", "' '")):
            add(f"{key}_{label}", "change:quoted_empty",
                render(swap("status", [f"{key}: {val}", "status: active"])), (key,))

    # --- the writer is the exact inverse of the reader (I3): a quoted value that
    # a bare write would read back differently (a leading `#`, an outer space,
    # a ` #` inside, quotes that look like a wrapper) comes back written quoted,
    # so it reads as it did. The read is unchanged; the bytes written differ from
    # what 0.40.0 wrote, which read back as another value or as empty. ---
    wq = [("promoted_by", "promoted_by: '#sec-team'"), ("promoted_by", 'promoted_by: " Alice "'),
          ("promoted_by", 'promoted_by: "Alice #1"'), ("promoted_by", "promoted_by: \"'x'\""),
          ("severity", "severity: '#x'"), ("severity", 'severity: " high "'),
          ("type", "type: '#t'"), ("created", 'created: "#d"'), ("created", 'created: "2026 # x"'),
          ("promoted_from", "promoted_from: '#c.md'"), ("promoted_by_source", "promoted_by_source: '#s'"),
          ("status", "status: '#s'"), ("review_after", "  review_after: '#2027'"),
          ("title", 'title: " T "'), ("title", "title: '#T'"), ("title", "title: \"'x'\"")]
    for i, (name, line) in enumerate(wq):
        if name == "title" and line != 'title: " T "':
            # a title is always written in one quote pair, as released: nothing changes
            add(f"writer_quotes:{i}:{name}", "preserve:written_as_released", render(swap(name, [line])))
            continue
        add(f"writer_quotes:{i}:{name}", "change:writer_quotes", render(swap(name, [line])), T(name))
    for name, line in (("path", '  - path: " a.py"'), ("path", '  - path: "a b # c"'),
                       ("symbol", '  - symbol: "x # y"'), ("symbol", "  - symbol: ' s'"),
                       ("commit", '  - commit: " abc"'), ("note", '  - note: " x"'),
                       ("note", "  - note: 'a'")):
        if line == "  - note: 'a'":
            # the one value written bare, as released (it read as `a` and was written `a`)
            add(f"writer_quotes:{name}:{line.strip()}", "preserve:written_as_released",
                render(swap(name, [line])))
            continue
        add(f"writer_quotes:{name}:{line.strip()}", "change:writer_quotes",
            render(swap(name, [line])), T(name))

    # --- a value that starts with `#` in a list item or evidence is data, as
    # released: `- issue: #42` is a reference, not a comment ---
    for key, value in (("pr", "#12"), ("issue", "#42"), ("incident", "#9"), ("url", "#frag"),
                       ("note", "#42 was the cause"), ("note", "# spaced"), ("commit", "#abc")):
        add(f"hash_value:evidence:{key}:{value}", "preserve:hash_value",
            render(swap("note", [f"  - {key}: {value}"])))
    for name, value in (("path", "#weird.py"), ("path", "# spaced"), ("symbol", "#x"),
                        ("pattern", "#x"), ("command", "#x")):
        key = _key(dict(BASE)[name])
        add(f"hash_value:{name}:{value}", "preserve:hash_value",
            render(swap(name, [f"  - {key}: {value}"])))
    add("hash_value:two_items", "preserve:hash_value",
        render(swap("note", ["  - issue: #42", "  - pr: #12", "  - note: #42 was the cause"])))

    # --- flow lists ---
    add("flow_authors_two", "preserve:flow_list", render(swap("authors", ["authors: [a, b]"])))
    add("flow_authors_quoted", "preserve:flow_list",
        render(swap("authors", ['authors: ["a, b", \'c\']'])))
    add("flow_authors_empty", "preserve:flow_list", render(swap("authors", ["authors: []"])))
    add("flow_authors_comment", "preserve:flow_list",
        render(swap("authors", ['authors: ["a"]  # who'])))
    add("flow_authors_multiline", "preserve:flow_list",
        render(swap("authors", ["authors: [a,", "  b]"])))
    add("flow_authors_block", "preserve:flow_list",
        render(swap("authors", ["authors:", "  - a", "  - b"])))
    add("flow_evidence", "preserve:flow_list", render(swap("evidence", ["evidence: [x]"])))
    add("flow_anchors_map", "preserve:flow_list", render(swap("anchors", ["anchors: [{path: a}]"])))
    add("flow_expires_map", "preserve:flow_list",
        render(swap_run("expires", "review_after_firings",
                        ["expires: {condition: x, review_after_firings: 5}"])))

    # --- the expires block in other shapes ---
    cond, ra, raf = LINES[_index("condition")], LINES[_index("review_after")], \
        LINES[_index("review_after_firings")]
    exp = {
        "reversed": ["expires:", raf, ra, cond],
        "only_condition": ["expires:", cond],
        "only_firings": ["expires:", raf],
        "sp4": ["expires:"] + ["  " + x for x in (cond, ra, raf)],
        "tab": ["expires:"] + ["\t" + x.strip() for x in (cond, ra, raf)],
        "comment_lines": ["expires:", "  # note", cond, "  # more", ra, raf],
        "trailing_comment": ["expires: # when", cond, ra, raf],
        "blank_after_key": ["expires:", "", cond, ra, raf],
        "col0_children": ["expires:", cond.strip(), ra.strip(), raf.strip()],
        "no_parent": [cond, ra, raf],
        "two_blocks": ["expires:", cond, "expires:", ra, raf],
        "firings_zero": ["expires:", cond, ra, "  review_after_firings: 0"],
        "quoted_condition_hash": ["expires:", '  condition: "a # b"', ra, raf],
    }
    for en, lines in exp.items():
        add(f"expires:{en}", "preserve:expires_shape", render(swap_run("expires", "review_after_firings", lines)))

    # --- status variants ---
    for st in ("candidate", "challenged", "amendment", "archived", "orphaned", "bogus", "Active"):
        add(f"status_is:{st}", "preserve:status_value", render(swap("status", [f"status: {st}"])))
    add("status_is:", "change:empty_key", render(swap("status", ["status: "])), T("status"))
    add("status_empty_then_indented_active", "preserve:continuation",
        render(swap("status", ["status:", "  active"])))
    add("status_empty_then_tab_active", "preserve:continuation",
        render(swap("status", ["status:", "\tactive"])))
    add("status_candidate_then_indented_active", "preserve:valplus",
        render(swap("status", ["status: candidate", "  active"])))
    add("status_cand_amends", "preserve:amends",
        render(swap("status", ["amends: 3", "status: candidate"])))
    for v in ("3", "0", "-1", "abc", "", "3.5", "[3]"):
        for st in ("active", "candidate"):
            # an empty `amends:` was already unreadable in 0.40.0 (#528): preserved
            add(f"amends_{st}:{v}", "preserve:amends",
                render(swap("status", [f"amends: {v}", f"status: {st}"])))
    add("amends_base_only_active", "preserve:amends",
        render(swap("status", ["amends_base: u" + "A" * 46, "status: active"])))
    add("amends_on_active", "preserve:amends", render(swap("status", ["status: active", "amends: 3"])))

    # --- list items ---
    add("empty_list_items", "change:empty_list_item",
        render(swap("path", ["  - path:", "  - pattern:", "  - path: real.py"])),
        ("path_anchors", "pattern_anchors"))
    add("empty_path_then_next_path", "change:empty_list_item",
        render(swap("path", ["  - path:", "  - path: src/b.py"])), T("path"))
    add("empty_evidence_then_pr", "change:empty_list_item",
        render(swap("commit", ["  - commit:", "  - pr: 12"])), T("commit"))
    add("empty_symbol_item", "change:empty_list_item", render(swap("symbol", ["  - symbol:"])), T("symbol"))
    add("empty_command_item", "change:empty_list_item", render(swap("command", ["  - command:"])), T("command"))
    add("dq_empty_pattern_item", "change:quoted_empty",
        render(swap("pattern", ['  - pattern: ""', '  - pattern: "ok"'])), T("pattern"))
    add("sq_empty_symbol_item", "change:quoted_empty",
        render(swap("symbol", ["  - symbol: ''", "  - symbol: Cache.get"])), T("symbol"))
    add("dq_empty_command_item", "change:quoted_empty",
        render(swap("command", ['  - command: ""'])), T("command"))
    add("evidence_pr_url_empty", "change:empty_list_item",
        render(swap("note", ["  - url:", "  - note: n"])), T("note"))
    add("anchor_flow_list", "preserve:flow_anchors", render(swap("path", ["  - path: [a.py, b.py]"])))
    add("list_dash_nospace", "preserve:list_dash", render(swap("path", ["  -path: src/a.py"])))
    add("list_dash_multi_space", "preserve:list_dash",
        render(swap("path", ["  -   path:   src/a.py  "])))
    add("tab_indent_list", "preserve:tabind", render(swap("path", ["\t- path: src/a.py"])))
    add("nbsp_indent_list", "preserve:unicode_indent",
        render(swap("path", ["\u00a0\u00a0- path: src/a.py"])))
    add("ideographic_indent_list", "preserve:unicode_indent",
        render(swap("pattern", ["\u3000\u3000- pattern: x"])))
    add("deep_cont_list_after_key", "preserve:continuation",
        render(swap("title", ["title:", "  - path: zzz"])))
    add("container_anchors_absent", "preserve:container", render(swap("anchors", [])))
    add("container_evidence_absent", "preserve:container", render(swap("evidence", [])))
    add("container_expires_absent", "preserve:container", render(swap("expires", [])))

    # --- the anchors block written last, with and without an unsupported kind ---
    anchors_run = LINES[_index("anchors"):_index("command") + 1]
    rest = LINES[:_index("anchors")] + LINES[_index("command") + 1:]
    add("anchors_last", "preserve:anchors_last", render(rest + anchors_run))
    # 0.40.0 never looked at the last line of an anchors block that ended the
    # frontmatter (its regex wanted a newline there): a listed fix, lint only.
    add("anchors_last_unsupported_kind", "change:last_line_scanned",
        render(rest + anchors_run + ["  - regexp: x"]), (LINT_ANCHOR_KINDS,))
    add("anchors_last_unsupported_only", "change:last_line_scanned",
        render(rest + ["anchors:", "  - regexp: x"]), (LINT_ANCHOR_KINDS,))
    add("anchors_last_blank_tail", "preserve:anchors_last", render(rest + anchors_run + [""]))
    add("anchors_last_dash_own_line", "preserve:anchors_last",
        render(rest + ["anchors:", "  -", "    path: src/cache.py"]))
    add("anchors_middle_unsupported_kind", "preserve:anchors_last",
        render(swap("command", ['  - command: "rm -rf build"', "  - regexp: x"])))

    # --- scalars: values and shapes ---
    for v in ("abc", "-1", "3.5", "1e3"):
        if v == "-1":
            # 0.40.0 and this reader both take -1 for an id: the malformed-number
            # follow-up (#532 M4) owns it, so it is pinned as preserved here
            add(f"id_bad:{v}", "preserve:negative_number", render(swap("id", [f"id: {v}"])))
        else:
            add(f"id_bad:{v}", "change:bad_number", render(swap("id", [f"id: {v}"])), T("id"))
        add(f"rafirings_bad:{v}", "change:bad_number",
            render(swap("review_after_firings", [f"  review_after_firings: {v}"])),
            T("review_after_firings"))
    add("confidence_nan_word", "change:bad_number",
        render(swap("confidence", ["confidence: high"])), T("confidence"))
    add("confidence_comment_only", "change:comment_only",
        render(swap("confidence", ["confidence: # x"])), T("confidence"))
    add("review_after_comment_only", "change:comment_only",
        render(swap("review_after", ["  review_after: # opt"])), T("review_after"))
    add("authors_empty_then_item", "preserve:continuation",
        render(swap("authors", ["authors:", "  - a"])))
    add("authors_malformed", "preserve:authors_value", render(swap("authors", ["authors: [a, b"])))
    add("title_hash", "preserve:misc", render(swap("title", ["title: Sample #12 title"])))
    add("title_dq", "preserve:misc", render(swap("title", ['title: "Quoted: title"'])))
    add("title_sq", "preserve:misc", render(swap("title", ["title: 'single'"])))
    add("severity_trailing_comment", "preserve:misc", render(swap("severity", ["severity: high # x"])))
    add("status_trailing_ws", "preserve:misc", render(swap("status", ["status: active   "])))
    add("tab_after_colon", "preserve:tab_gap", render(swap("title", ["title:\tSample"])))
    add("em_space_after_colon", "preserve:unicode_gap", render(swap("title", ["title:\u2003Sample"])))
    add("indented_key", "preserve:indented_key", render(swap("title", ["   title: Sample"])))
    add("indented_key_nbsp", "preserve:unicode_indent", render(swap("title", ["\u00a0title: Sample"])))
    add("severity_trailing_nbsp", "preserve:trailing_unicode_space",
        render(swap("severity", ["severity: high\u00a0"])))
    for un, ch in (("u2028", "\u2028"), ("u2029", "\u2029"), ("nel", "\u0085"), ("vt", "\x0b"),
                   ("ff", "\x0c"), ("fs", "\x1c"), ("gs", "\x1d"), ("rs", "\x1e")):
        add(f"title_with_{un}", "preserve:unicode_misc", render(swap("title", [f"title: Sample{ch}title"])))
    add("severity_line_ends_u2029", "preserve:unicode_misc",
        render(swap("severity", ["severity: high\u2029"])))
    add("severity_line_ends_ff", "preserve:unicode_misc",
        render(swap("severity", ["severity: high\x0c"])))
    add("comment_line_between", "preserve:misc",
        render(swap("severity", ["# a comment", "severity: high"])))
    add("blank_lines_in_front", "preserve:blank_line", render(swap("severity", ["severity: high", "", ""])))
    add("title_cont_same_key_next", "change:empty_key",
        render(swap("title", ["title:", "sevx: 1"])), T("title"))
    add("violation_empty_then_key", "change:empty_key",
        render(swap("violation", ["violation:", "revives_if: foo"])), T("violation"))
    add("promoted_by_empty_then_source", "change:empty_key",
        render(swap("promoted_by", ["promoted_by:"])), T("promoted_by"))
    add("confidence_empty_then_deeper", "preserve:continuation",
        render(swap("confidence", ["confidence:", "  0.5"])))
    add("condition_empty_then_review_after", "change:empty_key",
        render(swap("condition", ["  condition:"])), T("condition"))
    add("evidence_trailing_ws", "preserve:misc", render(swap("commit", ["  - commit: abc1234   "])))
    add("evidence_url_quoted_hash", "preserve:misc",
        render(swap("commit", ['  - url: "https://x.com/a#b"'])))
    add("evidence_comment", "preserve:misc", render(swap("commit", ["  - commit: abc1234  # c"])))

    # --- promotion act and receipt lines (column 0, the line's own text only) ---
    act = "promotion_act: AAAA"
    for label, line in (("col0", act), ("indented", "  " + act),
                        ("tab_indented", "\tpromotion_act: AAAA"),
                        ("lead_nbsp", "promotion_act:\u00a0AAAA"),
                        ("lead_ff", "promotion_act:\x0cAAAA"),
                        ("lead_space_nbsp", "promotion_act: \u00a0AAAA"),
                        ("trail_nbsp", "promotion_act: AAAA\u00a0"),
                        ("trail_ff", "promotion_act: AAAA\x0c"),
                        ("quoted", 'promotion_act: "AAAA"'),
                        ("comment", "promotion_act: AAAA # c")):
        add(f"act_{label}", "preserve:promotion_act", render(swap("status", [line, "status: active"])))
    add("act_only_nbsp", "change:empty_key",
        render(swap("status", ["promotion_act:\u00a0", "status: active"])), ("promotion_act",))
    add("receipt_col0", "preserve:promotion_act",
        render(swap("status", ["promotion_receipt: AAAA", "status: active"])))
    add("receipt_lead_nbsp", "preserve:promotion_act",
        render(swap("status", ["promotion_receipt:\u00a0AAAA", "status: active"])))
    add("act_duplicate", "preserve:promotion_act",
        render(swap("status", [act, "promotion_act: BBBB", "status: active"])))
    add("act_both_lines", "preserve:promotion_act",
        render(swap("status", [act, "promotion_receipt: BBBB", "status: active"])))
    add("act_empty_col0", "change:empty_key",
        render(swap("status", ["promotion_act:", "status: active"])), ("promotion_act",))
    add("receipt_empty_col0", "change:empty_key",
        render(swap("status", ["promotion_receipt:", "status: active"])), ("promotion_receipt",))
    for label, lines in (("deeper", ["  AAAA"]), ("deeper_tab", ["\tAAAA"]),
                         ("deeper_blank", ["", "    AAAA"])):
        add(f"act_empty_then_{label}", "change:empty_key",
            render(swap("status", ["promotion_act:"] + lines + ["status: active"])),
            ("promotion_act",))
        add(f"receipt_empty_then_{label}", "change:empty_key",
            render(swap("status", ["promotion_receipt:"] + lines + ["status: active"])),
            ("promotion_receipt",))

    # --- two mutations in one file ---
    atoms = [
        ("empty_title", "title", ["title:"], "change:empty_key", ("title",)),
        ("quoted_path", "path", ['  - path: ""', "  - path: src/a.py"], "change:quoted_empty",
         ("path_anchors",)),
        ("bad_conf", "confidence", ["confidence: abc"], "change:bad_number", ("confidence",)),
        ("empty_status", "status", ["status:"], "change:empty_key", ("status",)),
        ("hash_note", "note", ["  - note: #42 was the cause"], "preserve:hash_value", ()),
        ("dash_cmd", "command", ["  -", '    command: "rm -rf build"'],
         "preserve:dash_own_line", ()),
        ("comment_sev", "severity", ["severity: # x"], "change:comment_only", ("severity",)),
        ("empty_viol", "violation", ["violation:"], "change:empty_key", ("violation",)),
        ("tab_symbol", "symbol", ["\t- symbol: Cache.get"], "preserve:tabind", ()),
        ("empty_cond", "condition", ["  condition:"], "change:empty_key", ("expires_condition",)),
        ("empty_created", "created", ["created:"], "change:empty_key", ("created",)),
        ("spaced_colon_type", "type", ["type : landmine"], "preserve:spcolon", ()),
    ]
    for a in range(len(atoms)):
        for b in range(a + 1, len(atoms)):
            (ia, na, la, ca, ta), (ib, nb, lb, cb, tb) = atoms[a], atoms[b]
            lines = list(LINES)
            for nm, ln in sorted(((na, la), (nb, lb)), key=lambda p: -_index(p[0])):
                lines[_index(nm):_index(nm) + 1] = ln
            targets = tuple(dict.fromkeys(ta + tb))
            changes = [c for c in (ca, cb) if c.startswith("change:")]
            cls = "change:combined" if len(changes) == 2 else changes[0] if changes else ca
            add(f"pair:{ia}+{ib}", cls, render(lines), targets)
    return out
