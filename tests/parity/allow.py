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
The firing rule is not part of this change yet (B4), so `fires` describes what
the reader alone does.
"""

_EMPTY = ("a key present with no readable value is recorded as unreadable and holds an "
          "empty value; 0.40.0 read the next line, or the default (#532 findings 1, 2)")
_REFUSED = ("0.40.0 rewrote the value it read (the next line, or a default); the writer now "
            "refuses a scar with an unreadable field instead of laundering it (criterion 4)")
_NOTE = ("the old reader's value (next line or default) is gone, so the record and "
         "the rewritten bytes differ")

ALLOW: list[tuple[str, str, str]] = [
    # --- a key with nothing after the colon (findings 1, 2) ---
    ("change:empty_key", "parsed", _EMPTY),
    ("change:empty_key", "lint", "each unreadable field is a lint error (REQ-14); 0.40.0 linted the swallowed value"),
    ("change:empty_key", "hash", _NOTE + " (the signed record reads the empty value)"),
    ("change:empty_key", "rewrite", _REFUSED),
    ("change:empty_key", "fires", "an empty status is unreadable and not 'active' (#532 finding 1)"),
    # --- "" or '' (finding 3) ---
    ("change:quoted_empty", "parsed", "a quoted-empty value is unreadable like a bare empty one (#532 finding 3, REQ-04)"),
    ("change:quoted_empty", "lint", "each unreadable field is a lint error (REQ-14)"),
    ("change:quoted_empty", "hash", _NOTE),
    ("change:quoted_empty", "rewrite", _REFUSED),
    # --- key: # comment (owner ruling, REQ-05) ---
    ("change:comment_only", "parsed", "a comment is not a value: key: # x reads as empty, unreadable, for fields that strip "
     "inline comments (owner ruling, REQ-05; title, pattern, command keep # x as data)"),
    ("change:comment_only", "lint", "each unreadable field is a lint error (REQ-14)"),
    ("change:comment_only", "hash", _NOTE),
    ("change:comment_only", "rewrite", _REFUSED),
    # --- malformed numbers (finding 6) ---
    ("change:bad_number", "parsed", "a malformed id, confidence or review_after_firings is unreadable, "
     "not a silent default (#532 finding 6, REQ-06)"),
    ("change:bad_number", "rewrite", _REFUSED),
    ("change:bad_number", "lint", "each unreadable field is a lint error (REQ-14)"),
    # --- empty list items (finding 2, REQ-07) ---
    ("change:empty_list_item", "parsed", "an empty list item is dropped and the list's name recorded (REQ-07); "
     "0.40.0 read the next line as its value"),
    ("change:empty_list_item", "lint", "each unreadable field is a lint error (REQ-14)"),
    ("change:empty_list_item", "hash", _NOTE),
    ("change:empty_list_item", "rewrite", _REFUSED),
    # --- a tab at the dash's own column (REQ-02) ---
    ("change:tab_same_indent", "parsed", "a continuation at the dash's own column is not deeper, so the key is "
     "empty and unreadable (REQ-02); 0.40.0 read it as the value"),
    ("change:tab_same_indent", "lint", "each unreadable field is a lint error (REQ-14)"),
    ("change:tab_same_indent", "hash", _NOTE),
    ("change:tab_same_indent", "rewrite", _REFUSED),
]
