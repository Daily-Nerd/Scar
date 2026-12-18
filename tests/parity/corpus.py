"""The parity corpus (#532): every frontmatter shape the reader is judged on.

Stdlib only and pure enumeration: no randomness, no clock, no I/O, so two
builds are byte-identical. Each case is (case_id, cls, text) where `cls` is
`preserve:<shape>` (the shape must read exactly as 0.40.0 does) or
`change:<shape>` (the shape may read differently, but only through an
allow-list entry that gives a reason).

Texts are stored the way the file layer hands them to the parser: newlines
translated to LF (`read_scar_text`). Cases that collapse to the same text after
that translation are dropped, first one wins, so a CR or CRLF variant is not a
second case.
"""
from __future__ import annotations

from typing import NamedTuple


class Case(NamedTuple):
    case_id: str
    cls: str
    text: str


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


def _indent_and_dash(line: str) -> tuple[str, str]:
    ind = line[: len(line) - len(line.lstrip())]
    return ind, ("- " if line.strip().startswith("-") else "")


def _col(s: str) -> int:
    """Columns of the leading space/tab run, tabs expanded to 8."""
    return len(s[: len(s) - len(s.lstrip(" \t"))].expandtabs(8))


def _key_col(line: str) -> int:
    """Where a key line sits: a list item is measured at the dash."""
    return _col(line)


def _empty_class(key_line: str, cont: list[str]) -> str:
    """Class of an empty key followed by `cont` lines: a value on a later line
    counts only when its first non-blank line is indented deeper than the key
    line; otherwise the key is empty."""
    for c in cont:
        if c.strip():
            return ("preserve:continuation" if _col(c) > _key_col(key_line)
                    else "change:empty_key")
    return "change:empty_key"


# Fields read as a number, and what makes the text one. A case that puts text
# in one of them which is not that number is #532 finding 6 whatever the
# indentation, so it is never a `preserve:*` shape (B1 labeled by geometry only).
def _int(v: str) -> bool:
    try:
        int(v)
        return True
    except ValueError:
        return False


def _non_negative_int(v: str) -> bool:
    return _int(v) and int(v) >= 0


def _float(v: str) -> bool:
    try:
        float(v)
        return True
    except ValueError:
        return False


NUMERIC_FIELDS = {"id": _int, "confidence": _float, "review_after_firings": _non_negative_int}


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


def numeric_text_is_bad(text: str) -> bool:
    """True when the first line of a numeric field holds a value (on its own
    line, or on a deeper continuation line) that is not that number. Empty
    values and comments are other classes (empty_key, comment_only)."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        key, sep, rest = line.strip().partition(":")
        check = NUMERIC_FIELDS.get(key)
        if not sep or check is None or line.lstrip().startswith("-"):
            continue
        value = rest.strip()
        if not value or value.startswith("#"):
            nxt = next((j for j in lines[i + 1:] if j.strip()), None)
            if nxt is None or _col(nxt) <= _col(line):
                continue
            value = nxt.strip()
        if not (value.startswith(("#", '"', "'")) or check(value)):
            return True
    return False


def build_cases() -> list[Case]:
    out: list[Case] = []
    seen: set[str] = set()

    def add(case_id: str, cls: str, text: str) -> None:
        text = _lf(text)
        if text in seen:
            return
        assert cls.split(":", 1)[0] in ("preserve", "change"), cls
        if cls.startswith("preserve:") and numeric_text_is_bad(text):
            cls = "change:bad_number"
        seen.add(text)
        out.append(Case(case_id, cls, text))

    def swap(name: str, new_lines: list[str]) -> list[str]:
        i = _index(name)
        return LINES[:i] + new_lines + LINES[i + 1:]

    add("base", "preserve:base", render(LINES))

    # --- the seven #532 findings, first so their ids win a dedupe ---
    add("f1_empty_last_status", "change:empty_key", render(swap("status", ["status:"])))
    for name in ("title", "severity", "type", "violation", "condition",
                 "promoted_by", "commit", "path"):
        line = BASE[_index(name)][1]
        ind, dash = _indent_and_dash(line)
        add(f"f2_empty_{name}_swallows_next", "change:empty_key",
            render(swap(name, [f"{ind}{dash}{_key(line)}:"])))
    add("f3_quoted_empty_path", "change:quoted_empty",
        render(swap("path", ['  - path: ""', "  - path: src/a.py"])))
    add("f3_quoted_empty_commit", "change:quoted_empty",
        render(swap("commit", ['  - commit: ""'])))
    add("f3_squoted_empty_note", "change:quoted_empty",
        render(swap("note", ["  - note: ''"])))
    add("f4_empty_note_rewrite", "change:empty_key",
        render(swap("note", ["  - note:", "  - pr: 12"])))
    add("f5_deeper_continuation", "preserve:continuation",
        render(swap("title", ["title:", "", "    Deep"])))
    add("f5_continuation_first_line_only", "preserve:continuation",
        render(swap("title", ["title:", "  Multi", "  line"])))
    add("f5_list_cont_deeper_than_dash", "preserve:continuation",
        render(swap("path", ["  - path:", "    src/x.py"])))
    add("f6_confidence_abc", "change:bad_number", render(swap("confidence", ["confidence: abc"])))
    add("f6_confidence_dq_empty", "change:quoted_empty",
        render(swap("confidence", ['confidence: ""'])))
    add("f7_nbsp_after_colon", "preserve:nbspv", render(swap("title", ["title:\u00a0T"])))
    add("f7_spaced_colon", "preserve:spcolon", render(swap("title", ["title : T"])))

    # --- per key matrix (unchanged structure of the spike generators) ---
    empties = {
        "empty": ("change:empty_key", lambda i, d, k: f"{i}{d}{k}:"),
        "space": ("change:empty_key", lambda i, d, k: f"{i}{d}{k}:   "),
        "tab": ("change:empty_key", lambda i, d, k: f"{i}{d}{k}:\t"),
        "nbsp": ("change:empty_key", lambda i, d, k: f"{i}{d}{k}:\u00a0"),
        "dq": ("change:quoted_empty", lambda i, d, k: f'{i}{d}{k}: ""'),
        "sq": ("change:quoted_empty", lambda i, d, k: f"{i}{d}{k}: ''"),
        "comment": ("change:comment_only", lambda i, d, k: f"{i}{d}{k}: # x"),
        "comment2": ("change:comment_only", lambda i, d, k: f"{i}{d}{k}:  # x"),
        "nbspv": ("preserve:nbspv", lambda i, d, k: f"{i}{d}{k}:\u00a0high"),
        "spcolon": ("preserve:spcolon", lambda i, d, k: f"{i}{d}{k} : x"),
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
        for vn, (vcls, vf) in empties.items():
            for cn, cl in conts.items():
                if vn not in ("empty", "space", "tab") and cn != "c_none":
                    continue
                if vn in ("space", "tab") and cn not in ("c_none", "c_sp4"):
                    continue  # the gap shape is the point here, not every continuation
                key_line = vf(ind, dash, k)
                if vn in ("empty", "space", "tab", "nbsp"):
                    cls = _empty_class(key_line, cl)
                else:
                    cls = vcls
                add(f"{name}:{vn}:{cn}", cls, render(swap(name, [key_line] + cl)))
        add(f"{name}:valplus_sp4", "preserve:valplus", render(swap(name, [line, "    EXTRA"])))
        add(f"{name}:dup", "preserve:duplicate_key",
            render(swap(name, [line, f"{ind}{dash}{k}: DUP"])))
        for un, uw in (("nbspind", "\u00a0"), ("vtind", "\x0b"), ("u2028ind", "\u2028")):
            add(f"{name}:{un}", "preserve:unicode_indent", render(swap(name, [uw + line.lstrip()])))
        add(f"{name}:tabind", "preserve:tabind", render(swap(name, ["\t" + line.lstrip()])))
        add(f"{name}:blankbefore", "preserve:blank_line", render(swap(name, ["", line])))
        add(f"{name}:trail_nbsp", "preserve:trailing_unicode_space", render(swap(name, [line + "\u00a0"])))
        add(f"{name}:trail_ff", "preserve:trailing_unicode_space", render(swap(name, [line + "\x0c"])))
        add(f"{name}:midcr", "preserve:midcr", render(swap(name, [line + "\rstatus: active"])))
        add(f"{name}:absent", "preserve:absent", render(swap(name, [])))
        add(f"{name}:e_same", _empty_class(f"{ind}{dash}{k}:", [ind + "CONT"]),
            render(swap(name, [f"{ind}{dash}{k}:", ind + "CONT"])))
    # an empty key followed directly by the next key is the swallow class: the
    # c_none rows above are exactly that for every key.

    # --- tab geometry of a list item (measured at the dash, tab = 8) ---
    add("tabdash_path_empty_tabcont", "change:tab_same_indent",
        render(swap("path", ["\t- path:", "\tCONT"])))
    add("path_empty_tabcont_deeper", "preserve:continuation",
        render(swap("path", ["  - path:", "\tsrc/t.py"])))
    add("path_empty_deeper6", "preserve:continuation",
        render(swap("path", ["  - path:", "      deeper.py"])))
    add("pattern_empty_deeper", "preserve:continuation",
        render(swap("pattern", ["  - pattern:", '      "deep\\w"'])))

    # --- status variants ---
    for st in ("candidate", "challenged", "amendment", "archived", "orphaned", "bogus", "Active"):
        add(f"status_is:{st}", "preserve:status_value", render(swap("status", [f"status: {st}"])))
    add("status_is:", "change:empty_key", render(swap("status", ["status: "])))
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
            cls = "change:empty_key" if v == "" else "preserve:amends"
            add(f"amends_{st}:{v}", cls, render(swap("status", [f"amends: {v}", f"status: {st}"])))
    add("amends_base_only_active", "preserve:amends",
        render(swap("status", ["amends_base: u" + "A" * 46, "status: active"])))
    add("amends_on_active", "preserve:amends", render(swap("status", ["status: active", "amends: 3"])))

    # --- list items ---
    add("empty_list_items", "change:empty_list_item",
        render(swap("path", ["  - path:", "  - pattern:", "  - path: real.py"])))
    add("empty_path_then_next_path", "change:empty_list_item",
        render(swap("path", ["  - path:", "  - path: src/b.py"])))
    add("empty_evidence_then_pr", "change:empty_list_item",
        render(swap("commit", ["  - commit:", "  - pr: 12"])))
    add("empty_symbol_item", "change:empty_list_item", render(swap("symbol", ["  - symbol:"])))
    add("empty_command_item", "change:empty_list_item", render(swap("command", ["  - command:"])))
    add("dq_empty_pattern_item", "change:quoted_empty",
        render(swap("pattern", ['  - pattern: ""', '  - pattern: "ok"'])))
    add("sq_empty_symbol_item", "change:quoted_empty",
        render(swap("symbol", ["  - symbol: ''", "  - symbol: Cache.get"])))
    add("dq_empty_command_item", "change:quoted_empty", render(swap("command", ['  - command: ""'])))
    add("evidence_pr_url_empty", "change:empty_list_item",
        render(swap("note", ["  - url:", "  - note: n"])))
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

    # --- scalars: values and shapes ---
    for v in ("abc", "-1", "3.5", "1e3"):
        add(f"id_bad:{v}", "change:bad_number", render(swap("id", [f"id: {v}"])))
        add(f"rafirings_bad:{v}", "change:bad_number",
            render(swap("review_after_firings", [f"  review_after_firings: {v}"])))
    add("confidence_nan_word", "change:bad_number", render(swap("confidence", ["confidence: high"])))
    add("confidence_comment_only", "change:comment_only",
        render(swap("confidence", ["confidence: # x"])))
    add("review_after_comment_only", "change:comment_only",
        render(swap("review_after", ["  review_after: # opt"])))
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
    add("title_cont_same_key_next", "change:empty_key", render(swap("title", ["title:", "sevx: 1"])))
    add("violation_empty_then_key", "change:empty_key",
        render(swap("violation", ["violation:", "revives_if: foo"])))
    add("promoted_by_empty_then_source", "change:empty_key",
        render(swap("promoted_by", ["promoted_by:"])))
    add("confidence_empty_then_deeper", "preserve:continuation",
        render(swap("confidence", ["confidence:", "  0.5"])))
    add("condition_empty_then_review_after", "change:empty_key",
        render(swap("condition", ["  condition:"])))
    add("evidence_trailing_ws", "preserve:misc", render(swap("commit", ["  - commit: abc1234   "])))
    add("evidence_url_quoted_hash", "preserve:misc",
        render(swap("commit", ['  - url: "https://x.com/a#b"'])))
    add("evidence_comment", "preserve:misc", render(swap("commit", ["  - commit: abc1234  # c"])))

    # --- promotion act and receipt lines (column 0 only) ---
    act = "promotion_act: AAAA"
    add("act_col0", "preserve:promotion_act", render(swap("status", [act, "status: active"])))
    add("act_indented", "preserve:promotion_act",
        render(swap("status", ["  " + act, "status: active"])))
    add("act_empty_col0", "change:empty_key",
        render(swap("status", ["promotion_act:", "status: active"])))
    add("receipt_empty_col0", "change:empty_key",
        render(swap("status", ["promotion_receipt:", "status: active"])))
    add("receipt_col0", "preserve:promotion_act",
        render(swap("status", ["promotion_receipt: AAAA", "status: active"])))

    # --- file shapes around the block ---
    add("body_anchor_lookalike", "preserve:body_lookalike",
        render(LINES, "- path: src/cache.py\ntitle:\nstatus: archived\n"))
    add("body_empty", "preserve:misc", "---\n" + "\n".join(LINES) + "\n---\n")
    add("closing_dashes_four", "preserve:boundary", "---\n" + "\n".join(LINES) + "\n----\n\nBody.\n")
    add("closing_dashes_suffix", "preserve:boundary",
        "---\n" + "\n".join(LINES) + "\n---x\n\nBody.\n")
    add("no_frontmatter", "preserve:boundary", "Just a body, no frontmatter.\n")
    add("unclosed_frontmatter", "preserve:boundary", "---\n" + "\n".join(LINES) + "\n")
    add("empty_frontmatter", "preserve:boundary", "---\n---\n\nBody.\n")
    add("leading_blank_before_open", "preserve:boundary", "\n---\n" + "\n".join(LINES) + "\n---\n\nB.\n")
    return out
