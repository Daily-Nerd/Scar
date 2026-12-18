"""Allowed differences between this checkout and the 0.40.0 snapshot (#532).

Each entry is (class_glob, aspect, reason). Rules, enforced by compare.check:
every diff matches an entry, every entry matches at least one diff, and no
entry may match a `preserve:*` class. A `preserve:*` diff is a bug in the
reader, never a line in this list.

Owner rulings recorded here: a comment-only value (`key: # x`) is empty, but
only for fields that already strip inline comments (title, pattern and command
keep `# x` as data); a 0.40.0 rewrite that raised may become the clean
UnreadableValue refusal without an entry (compare.rewrite_outcome_ok), while a
rewrite that was `ok` and is now a refusal needs the entry below.
`fires` is Scar.fires: the status allows it and no field a person vouched for
(READ_RULES blocks_firing) is unreadable, so every `fires` diff is True -> False.
"""

_BLOCKED = ("a field a person vouched for (id, type, title, severity, promoted_from, an anchor "
            "kind, or the status) is unreadable, so the scar no longer fires and is listed "
            "as broken (REQ-10 to REQ-12); 0.40.0 fired it on the swallowed value or default")

_EMPTY = ("a key present with no readable value is recorded as unreadable and holds an "
          "empty value; 0.40.0 read the next line, or the default (#532 findings 1, 2)")
_REFUSED = ("0.40.0 rewrote the value it read (the next line, or a default); the writer now "
            "refuses a scar with an unreadable field instead of laundering it (criterion 4)")
_NOTE = ("the old reader's value (next line or default) is gone, so the record and "
         "the rewritten bytes differ")

ALLOW: list[tuple[str, str, str]] = [
    # --- a rewrite that dropped an unreadable value (owner ruling, criterion 4) ---
    # Not a case class: compare.diff gives this label to the `rewrite` diff of any
    # case whose 0.40.0 reader recorded a field unreadable and whose rewrite
    # succeeded (corpus.dropped_on_rewrite, a content rule). It applies to that
    # one aspect; every other aspect of the case must still match exactly.
    ("change:dropped_on_rewrite", "rewrite", "0.40.0 recorded the field unreadable and still rewrote the "
     "scar with its value dropped (authors included: provenance is not exempt); the writer now "
     "refuses instead of laundering it (criterion 4)"),
    # --- a key with nothing after the colon (findings 1, 2) ---
    ("change:empty_key", "parsed", _EMPTY),
    ("change:empty_key", "lint", "each unreadable field is a lint error (REQ-14); 0.40.0 linted the swallowed value"),
    ("change:empty_key", "hash", _NOTE + " (the signed record reads the empty value)"),
    ("change:empty_key", "rewrite", _REFUSED),
    ("change:empty_key", "fires", "an empty status is unreadable and not 'active' (#532 finding 1); " + _BLOCKED),
    # --- "" or '' (finding 3) ---
    ("change:quoted_empty", "parsed", "a quoted-empty value is unreadable like a bare empty one (#532 finding 3, REQ-04)"),
    ("change:quoted_empty", "lint", "each unreadable field is a lint error (REQ-14)"),
    ("change:quoted_empty", "hash", _NOTE),
    ("change:quoted_empty", "rewrite", _REFUSED),
    ("change:quoted_empty", "fires", _BLOCKED),
    # --- key: # comment (owner ruling, REQ-05) ---
    ("change:comment_only", "parsed", "a comment is not a value: key: # x reads as empty, unreadable, for fields that strip "
     "inline comments (owner ruling, REQ-05; title, pattern, command keep # x as data)"),
    ("change:comment_only", "lint", "each unreadable field is a lint error (REQ-14)"),
    ("change:comment_only", "hash", _NOTE),
    ("change:comment_only", "rewrite", _REFUSED),
    ("change:comment_only", "fires", _BLOCKED),
    # --- malformed numbers (finding 6) ---
    ("change:bad_number", "parsed", "a malformed id, confidence or review_after_firings is unreadable, "
     "not a silent default (#532 finding 6, REQ-06)"),
    ("change:bad_number", "rewrite", _REFUSED),
    ("change:bad_number", "fires", _BLOCKED + " (a malformed id)"),
    ("change:bad_number", "lint", "each unreadable field is a lint error (REQ-14)"),
    # --- empty list items (finding 2, REQ-07) ---
    ("change:empty_list_item", "parsed", "an empty list item is dropped and the list's name recorded (REQ-07); "
     "0.40.0 read the next line as its value"),
    ("change:empty_list_item", "lint", "each unreadable field is a lint error (REQ-14)"),
    ("change:empty_list_item", "hash", _NOTE),
    ("change:empty_list_item", "rewrite", _REFUSED),
    ("change:empty_list_item", "fires", _BLOCKED + " (an empty anchor item)"),
    # --- a tab at the dash's own column (REQ-02) ---
    ("change:tab_same_indent", "parsed", "a continuation at the dash's own column is not deeper, so the key is "
     "empty and unreadable (REQ-02); 0.40.0 read it as the value"),
    ("change:tab_same_indent", "lint", "each unreadable field is a lint error (REQ-14)"),
    ("change:tab_same_indent", "hash", _NOTE),
    ("change:tab_same_indent", "rewrite", _REFUSED),
    ("change:tab_same_indent", "fires", _BLOCKED + " (an empty path anchor)"),
    # --- the last line of an anchors block that ends the frontmatter (lint only) ---
    ("change:last_line_scanned", "lint", "an unsupported anchor kind on the last line of the "
     "frontmatter is warned like one anywhere else; 0.40.0's block regex needed a newline "
     "after every line, and the last line has none (listed in the upgrade note)"),
    # --- two mutations in one file ---
    # Each aspect is still judged by compare.scope_problems against the union of the
    # two cases' targets, so this entry widens nothing beyond what both allow.
    ("change:combined", "parsed", "two of the shapes above in one file: each read as its own class says"),
    ("change:combined", "lint", "each unreadable field is a lint error (REQ-14)"),
    ("change:combined", "hash", _NOTE),
    ("change:combined", "rewrite", _REFUSED),
    ("change:combined", "fires", _BLOCKED),
]
