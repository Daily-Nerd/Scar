"""Who did it (#442). One place decides who the actor of a lifecycle write is,
and one place says how that is written into an evidence note.

Promote records `promoted_by` and `promoted_by_source`. Every other write that
changes a scar's status or record (challenge, reactivate, archive, orphan
--apply, reanchor --apply, orphan --fix-renames) records the same two facts in
the evidence note it already appends, as a trailing stamp:

    (by <name>, <source>)

`source` is one of the values promoted_by_source has: `explicit` (the name was
typed with --reviewer), `git-config-interactive` (read from git config while
stdin is a terminal) or `git-config` (read from git config with no terminal,
which may be an unattended run), plus `unresolved` when no name could be had.
The stamp is a record, not a check: only a signed scar needs a presence touch.

Stdlib only: the parser and the hooks import the store, which imports this.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

SOURCES = ("explicit", "git-config-interactive", "git-config", "unresolved")

# A stamp: "(by <name>, <source>)" at the very end of the note's value. A quote
# after it is part of the value (a hand-written `"x (by A, explicit)"`), never
# the closing quote of a note we built.
STAMP_RE = re.compile(r"\(by [^()]+, (?:" + "|".join(SOURCES) + r")\)\s*$")


_CONTROL = {c: None for c in (*range(0x20), 0x7F)}


def note_safe(text: str, *, keep_hash: bool = False) -> str:
    """*text* flattened to one line with nothing in it that a note's own syntax
    would read: quotes, a comment marker, parentheses, control characters, and
    invisible format characters (bidi overrides, zero-width marks, BOM, soft
    hyphen: Unicode category Cf) that a screen would not show. The
    one rule for any string that is not ours going into a note (a name from
    --reviewer, an author or file name written by an agent). A neutralized
    string cannot end in a STAMP_RE match. keep_hash keeps "#" for text a person
    typed (a reason citing #528): the writer quotes a note that holds " #", so
    only a file name or an author, which nothing quotes for, loses it."""
    spaced = text.translate({c: " " for c in (9, 10, 11, 12, 13)})
    # Invisible characters the terminal or a reader acts on without showing them:
    # format characters (bidi overrides, zero-width joiners, BOM, soft hyphen)
    # and C1 controls. Dropped, not replaced, so they cannot split a word either.
    spaced = "".join(c for c in spaced if unicodedata.category(c) not in ("Cf", "Cc"))
    hashless = spaced if keep_hash else spaced.replace("#", "")
    clean = " ".join(hashless.replace('"', "'").translate(_CONTROL).split())
    return clean.translate({ord("("): "[", ord(")"): "]"}).strip(", ")


@dataclass(frozen=True)
class Actor:
    """Who a write is attributed to. `name` is "" and `source` None when
    neither --reviewer nor git config gave a name (promote's old behavior:
    no reviewer recorded); a note still stamps that case, as unresolved."""
    name: str = ""
    source: str | None = None

    @property
    def from_git(self) -> bool:
        return self.source in ("git-config", "git-config-interactive")

    @property
    def label(self) -> str:
        """The text inside the stamp. A name is flattened to one line with
        nothing in it that the note's own syntax would read: quotes, a
        comment marker, parentheses."""
        return f"by {note_safe(self.name) or 'unknown'}, {self.source or 'unresolved'}"


def resolve_actor(explicit: str, git_name: str, *, interactive: bool) -> Actor:
    """The one rule for "who": the explicit name if given, else the git
    identity (git-config-interactive when a person is at a terminal,
    git-config otherwise), else nobody. The caller reads git and the terminal;
    this only decides."""
    if explicit:
        return Actor(explicit, "explicit")
    if git_name:
        return Actor(git_name, "git-config-interactive" if interactive else "git-config")
    return Actor()


def stamp_note(note: str, actor: Actor) -> str:
    """*note* with the actor stamp at its end, always. Evidence is held in one
    form, the value (a note's quote pair, if the file had one, is already
    removed), and this builds that form: the writer decides how to spell it on
    disk. A note that already looks stamped is stamped again: text that looks
    like a stamp is not ours (it came from a reason, a file name, an author), and
    the real stamp must be the last thing in the note. Callers pass such text
    through note_safe first, so it cannot read as one at all."""
    return f"{note} ({actor.label})"


def lifecycle_note(verb: str, date: str, reason: str, actor: Actor) -> str:
    """The one place a status-change note is built: `note: <verb> <date>:
    <reason>` with the reason (typed by whoever ran the command, so not ours)
    made safe, then the real stamp."""
    return stamp_note(f"note: {verb} {date}: {note_safe(reason, keep_hash=True)}", actor)


def has_stamp(entry: str) -> bool:
    return STAMP_RE.search(entry) is not None
