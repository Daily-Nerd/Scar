"""The scar model: the ONE parser/serializer for the whole system.

Frontmatter is a constrained YAML subset parsed line-wise on purpose: zero
dependencies keeps hook startup ~20ms, and the format is ours to constrain.
Anything this module can't parse, no Scar tool fires on, so every consumer
must go through here (hooks included, eventually) to prevent parser drift.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import NamedTuple

TYPES = ("deadend", "fence", "landmine")
SEVERITIES = ("low", "medium", "high", "critical")


@dataclass(frozen=True)
class StatusPolicy:
    """What one lifecycle status allows (#442).

    moves: the statuses it can become (#377).
    fires: it is injected into agents and scanned for orphans.
    signable: a tool may sign its record (`scar resign`, signing in place).
    act_judged: lint judges its act (unreadable, stale, or missing and not
      pinned in pre_signing). Only a status a command can sign, or reach a signable
      status from, is judged, so every act error lint raises has a remedy.
    pending: a file in candidates/ waiting for a person's `scar promote`
      (candidate and amendment): it never fires and is held to the draft rules."""
    moves: tuple[str, ...] = ()
    fires: bool = False
    signable: bool = False
    act_judged: bool = False
    pending: bool = False


# #377, #442: the ONE table of lifecycle policy, defined here beside the parser
# so lint can read it without importing the store (the store imports lint);
# the store re-exports it. promote(), transition(),
# firing(), signing and lint all read it, so no caller keeps its own list of
# statuses. archived is terminal on purpose: retired knowledge is brought
# back by writing a new scar, never by flipping a flag (revives_if only
# reports it). Because nothing can sign an archived scar, lint does not judge
# its act: an error there could never be cleared.
LIFECYCLE: dict[str, StatusPolicy] = {
    "candidate": StatusPolicy(moves=("active", "archived"), pending=True),
    # #528: an amendment file. Promote CONSUMES it (the file is removed and its
    # target is rewritten, the target's own status unchanged), so promote is not
    # an edge here: amendment -> active does not exist, which is the point. A
    # CLI that predates amendments reads this status as "not candidate" and
    # refuses it, instead of promoting it as a new duplicate scar. The only
    # status move is retiring the draft in place (scar archive), history kept.
    "amendment": StatusPolicy(moves=("archived",), pending=True),
    "active": StatusPolicy(moves=("challenged", "archived", "orphaned"),
                           fires=True, signable=True, act_judged=True),
    "challenged": StatusPolicy(moves=("active", "archived", "orphaned"),
                               fires=True, act_judged=True),
    "archived": StatusPolicy(),
    "orphaned": StatusPolicy(moves=("active", "challenged", "archived"),
                             act_judged=True),
    "template": StatusPolicy(),
}
LIFECYCLE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    status: p.moves for status, p in LIFECYCLE.items()}
# candidate -> active is promote()'s move alone: it needs a fresh id and a
# reviewer, which transition() has no way to supply.
PROMOTE_ONLY = {("candidate", "active")}


def policy(status: str) -> StatusPolicy:
    """The policy of `status`. A status the table does not name (lint reports
    it as invalid) allows nothing: it does not fire, is not signed, is not
    judged and cannot move."""
    return LIFECYCLE.get(status, StatusPolicy())


def signable_after_move(status: str) -> str | None:
    """A signable status a command can move `status` to, or None. The way an
    act error on a scar that cannot be signed where it stands is cleared."""
    return next((new for new in policy(status).moves
                 if policy(new).signable and (status, new) not in PROMOTE_ONLY), None)


def unsignable_reason(scar_id: int | None, status: str) -> str | None:
    """Why a scar in `status` cannot be signed where it stands, or None when it
    can. The ONE wording, read by the signing step (`check_signable_status`) and
    by the amendment verdict, so lint, amend, the review queue and promote say
    the same thing about the same target."""
    if policy(status).signable:
        return None
    first = (f"; run scar reactivate {scar_id} --reason ... first"
             if signable_after_move(status) else "")
    return f"scar #{scar_id} is {status}: only an active scar is signed{first}"


STATUSES = tuple(LIFECYCLE)
AMENDMENT_STATUS = "amendment"

_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---\r?\n?(.*)$", re.DOTALL)

# The ONE definition of the two lines a machine writes (#439): promotion_act and
# promotion_receipt, at column 0 and nowhere else. The parser reads them through
# it and signedpromote.with_act removes them through it, so what is read is
# exactly what is replaced. Every other key is read at any indent; these two are
# not, because only a machine writes them (always at column 0) and an indented
# line of that name belongs to whatever block holds it. The tokenizer applies
# the same rule (Token.at_col0), pinned against this regex by test_act_line.
ACT_LINE_RE = re.compile(r"^promotion_(act|receipt):[ \t]*(.*?)[ \t\r]*$", re.MULTILINE)
_URL_RE = re.compile(r"^https?://")


def is_valid_url(value: str) -> bool:
    """True iff value is an http(s) URL. Used by lint to flag durable-link
    evidence (url:) that isn't actually a link (#50)."""
    return bool(_URL_RE.match(value.strip()))


class ParseError(ValueError):
    """Text is not a scar (no/malformed frontmatter)."""


class UnreadableValue(ValueError):
    """A scar holds a field that is present but unreadable (empty, quoted-empty,
    a comment, malformed) or a required field that is missing. Writing it would
    launder the gap into a value (or into a bare `title:`), so nothing is
    written. Every command already catches ValueError and prints this."""


class LineBreakInField(ValueError):
    """A single-line field holds a line break, so writing it would start a new
    key (a title of "x\\namends: 1" is an amendment). Nothing is written."""


# The ONE definition of where a line ends for a scar file. The parser's own line
# end is LF (`^`/`$` in MULTILINE mode and `.` work on it); the file layer also
# reads a lone CR as a line end (`read_scar_text` translates newlines like open()). `to_text`
# refuses exactly those two, so by construction no value parsed from a file can
# be refused when it is written back, and a refused one is exactly what would
# start a new key on the next read. VT, FF, NEL, U+2028 and U+2029 are ordinary
# characters inside a value: released parsers read them so, and main's own
# `scar challenge --reason` can write one into a note.
_FILE_LINE_ENDS = "\n\r"
_LINE_BREAK_RE = re.compile("[" + _FILE_LINE_ENDS + "]")
# The fields to_text writes on one line. The body is the only free-form field.
_SINGLE_LINE_TEXT = ("type", "title", "severity", "created", "promoted_by",
                     "promoted_by_source", "promoted_from", "promotion_act",
                     "promotion_receipt", "expires_condition", "review_after",
                     "violation", "revives_if", "status", "amends_base")


@dataclass(frozen=True)
class ReadRule:
    """What a field that is present but unreadable does (#532).

    blocks_firing: the scar is not injected and is named as broken. True for
      what a person vouched for (the signed record: id, type, title, severity,
      promoted_from, the four anchor kinds) and for the status. False for the
      rest: a bad confidence or evidence item is a lint error, the scar still
      fires.
    writer: "refuse" means no command writes or signs the scar while the field
      is unreadable (UnreadableValue); "raw" means the Scar carries the original
      text back verbatim (`amends`, #528), so the rewrite is not a laundering.
    message: the lint error, with `{name}` for the field."""
    blocks_firing: bool
    writer: str
    message: str


_NO_VALUE = ("{name} is present but has no readable value (empty, quoted-empty, a "
             "comment, or malformed): it was read as empty, not as a default")
_FLOW_LIST = ("{name} is not a well-formed flow list (expected "
              '["a", "b"] on one line): it was read as empty')


def _rule(blocks: bool, message: str = _NO_VALUE, writer: str = "refuse") -> ReadRule:
    return ReadRule(blocks, writer, message)


# The ONE table of per-field read policy, total over the Scar dataclass: a field
# is either a key of this table or in NOT_READ_FROM_A_KEY, and a test fails for
# any field that is in neither. `Scar.fires`, the writer (`refuse_unreadable`)
# and lint all read it, so no surface keeps its own list of fields.
READ_RULES: dict[str, ReadRule] = {
    "id": _rule(True),
    "type": _rule(True),
    "title": _rule(True),
    "severity": _rule(True),
    "promoted_from": _rule(True),
    "path_anchors": _rule(True),
    "pattern_anchors": _rule(True),
    "symbol_anchors": _rule(True),
    "command_anchors": _rule(True),
    "status": _rule(True),
    # An unreadable confidence holds the 0.5 rank fallback and still fires
    # (owner ruling): it is a ranking weight, not part of what was vouched for.
    "confidence": _rule(False),
    "created": _rule(False),
    "promoted_by": _rule(False),
    "promoted_by_source": _rule(False),
    "promotion_act": _rule(False),
    "promotion_receipt": _rule(False),
    # Provenance: dropping it on a rewrite would be laundering, so the writer
    # refuses (no exemption).
    "authors": _rule(False, _FLOW_LIST),
    # `authors:` with nothing after it: a key with no readable value, worded as
    # every other one. Its own name (as `amends_duplicate` is for `amends`) because
    # the reason differs; the writer refuses it like `authors`.
    "authors_empty": _rule(False, _NO_VALUE.replace("{name}", "authors")),
    "evidence": _rule(False),
    "expires_condition": _rule(False),
    "review_after": _rule(False),
    "review_after_firings": _rule(False),
    "violation": _rule(False),
    "revives_if": _rule(False),
    "amends_base": _rule(False),
    # #528: the Scar carries the raw `amends:` text back, so an archived
    # malformed amendment keeps it as history (the writer does not refuse).
    "amends": _rule(False, "amends is not a positive whole number (e.g. amends: 3): the "
                    "file is still an amendment, so it is refused and never promoted as "
                    "a new scar", "raw"),
    "amends_duplicate": _rule(False, "amends is written more than once: which one counts is "
                              "a guess, so none does; keep a single amends line (the file "
                              "is still an amendment, so it is never promoted as a new "
                              "scar)", "raw"),
}
# Scar fields no key of the file feeds as a value of its own.
NOT_READ_FROM_A_KEY = ("body", "unreadable_fields", "amends_raw")
# Written on every scar, so empty means missing or unreadable, never a value.
_REQUIRED_TEXT = ("type", "title", "severity", "status")
_SINGLE_LINE_LISTS = ("authors", "path_anchors", "pattern_anchors", "symbol_anchors",
                      "command_anchors", "evidence")
# Written bare (every other text field goes through _quote), so a value of only
# blanks would read back empty: the writer refuses it, as the reader reads it.
_WRITTEN_BARE = tuple(n for n in _SINGLE_LINE_TEXT
                      if n not in ("violation", "revives_if", "expires_condition"))
_BARE_LISTS = ("path_anchors", "symbol_anchors", "evidence")


@dataclass
class Scar:
    type: str = "deadend"
    title: str = ""
    id: int | None = None
    severity: str = "medium"
    confidence: float = 0.5
    created: str = ""
    authors: list[str] = field(default_factory=list)
    # Names of one-line list fields that were present but not well-formed
    # (filled by the parser, never written by to_text). Lint reports them.
    unreadable_fields: list[str] = field(default_factory=list)
    # #287: who VOUCHED, distinct from who drafted. Written only by promote,
    # which overwrites whatever a candidate carried. Empty on every scar
    # promoted before the field existed, and never inferred from authors:
    # the reviewer used to be appended there with no marker, so position is
    # not a role.
    promoted_by: str = ""
    # #295: whether promoted_by was typed via --reviewer or read from git
    # config user.name. None means the scar predates this field (or has no
    # promoted_by at all), never defaulted, the same missing-key-is-not-a-
    # value contract as review_after_firings.
    promoted_by_source: str | None = None
    # #386: the compact JWS a person's promotion produced. Written only by the
    # signed promote (#392). Never part of promoted_record: storing the act must
    # not change the bytes it signed.
    promotion_act: str = ""
    # #392: the receipt id the checker returned when it first accepted the act.
    # The only ingestion data kept: a stored valid/reason would be constant and
    # forgeable. Every scar's receipt feeds the checker's `seen` list, so one
    # act cannot be reused for another scar. Never part of promoted_record.
    promotion_receipt: str = ""
    # The candidate this scar was promoted from, as a path relative to
    # .scars/ ("candidates/foo.md"). Written only by promote, which owns the
    # slug rule, so no reader re-derives it. Empty on scars promoted earlier.
    promoted_from: str = ""
    path_anchors: list[str] = field(default_factory=list)
    pattern_anchors: list[str] = field(default_factory=list)
    symbol_anchors: list[str] = field(default_factory=list)
    command_anchors: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    expires_condition: str = ""
    review_after: str = ""
    # Count-based sibling of review_after (#274). None = field absent, which
    # is NOT the same as 0: absent falls back to the per-type default, 0 is an
    # explicit "never escalate this scar". Collapsing the two would make
    # opting out impossible for a landmine.
    review_after_firings: int | None = None
    violation: str = ""
    revives_if: str = ""
    status: str = "active"
    body: str = ""

    # #528: an amendment candidate names the active scar it would change
    # (`amends`) and the fingerprint of that scar's amendable content when the
    # draft was made (`amends_base`). Neither is ever written onto an active
    # scar. A present-but-malformed `amends` leaves None here and its name in
    # unreadable_fields; the file is an amendment by its status alone, so it can
    # never be mistaken for a new scar and promoted as one.
    amends: int | None = None
    amends_base: str = ""
    # The raw text of every `amends:` line that could not be read as a positive
    # int (none for an absent key or a good one), so a rewrite writes back what
    # it read: an archived amendment keeps its keys as history, a missing key
    # is never invented and a present one never dropped.
    amends_raw: tuple[str, ...] = ()

    @property
    def is_amendment(self) -> bool:
        """The ONE discriminator (#528): the status, nothing else. Whether the
        amendment keys are well formed is lint's question, never this one's."""
        return self.status == AMENDMENT_STATUS

    @property
    def has_amendment_keys(self) -> bool:
        """Any trace of `amends` / `amends_base`, readable or not. A file that
        has them without the amendment status is an error, never a new scar."""
        return (self.amends is not None or bool(self.amends_base) or any(
            name in self.unreadable_fields for name in AMENDS_UNREADABLE))

    @property
    def blocked_by(self) -> tuple[str, ...]:
        """The unreadable fields that stop this scar from firing (READ_RULES)."""
        return tuple(n for n in self.unreadable_fields
                     if n in READ_RULES and READ_RULES[n].blocks_firing)

    @property
    def status_fires(self) -> bool:
        """What the lifecycle status alone allows. Not a firing decision: use
        `fires`. Exposed so `blocked` can tell a scar the status would fire."""
        return policy(self.status).fires

    @property
    def fires(self) -> bool:
        """The ONE firing rule: the status allows it and no field a person
        vouched for is unreadable. Every surface that injects asks this."""
        return self.status_fires and not self.blocked_by

    @property
    def blocked(self) -> bool:
        """A scar that would have fired (or whose status could not be read, and
        used to default to active) but is held back by an unreadable field. It
        is reported as broken, never silently skipped (fail closed, named)."""
        return bool(self.blocked_by) and (self.status_fires or "status" in self.blocked_by)

    def _refuse_line_breaks(self) -> None:
        """The ONE place a field is checked before it is written: a line break
        in a bare single-line value starts a new key, so it is refused here for
        every field and every caller, never escaped."""
        for name in _SINGLE_LINE_TEXT:
            if _LINE_BREAK_RE.search(getattr(self, name) or ""):
                raise LineBreakInField(f"{name} holds a line break; refusing to write it")
        for name in _SINGLE_LINE_LISTS:
            if any(_LINE_BREAK_RE.search(v) for v in getattr(self, name)):
                raise LineBreakInField(f"{name} holds a line break; refusing to write it")

    def unwritable(self) -> tuple[list[str], list[str]]:
        """(names, missing): the fields the writer will not write back as they
        stand. `names` are present but unreadable (or only blanks, which the
        reader calls empty); `missing` are required fields with no value at
        all. A field whose rule is writer="raw" (`amends`) is in neither."""
        names = [n for n in self.unreadable_fields
                 if n not in READ_RULES or READ_RULES[n].writer == "refuse"]
        # A value of only blanks is what the reader calls empty: written bare it
        # would be an unreadable key in the file just written.
        names += [n for n in _WRITTEN_BARE
                  if getattr(self, n) and not getattr(self, n).strip() and n not in names]
        names += [n for n in _BARE_LISTS
                  if any(not v.strip() for v in getattr(self, n)) and n not in names]
        # A name is said once: an unreadable required field is not also "missing".
        missing = [n for n in _REQUIRED_TEXT if not getattr(self, n).strip() and n not in names]
        return names, missing

    def refuse_unreadable(self) -> None:
        """The writer is the boundary (#532): a scar with a field the reader
        could not read, or with no type, title, severity or status at all, is
        never serialized, so an unreadable value is not written back as a
        default, dropped, or signed. A field whose rule is writer="raw" (`amends`) is the one exception:
        the Scar carries its raw text (`amends_raw`) and writes that back (#528)."""
        names, missing = self.unwritable()
        if names or missing:
            who = f"scar #{self.id}" if self.id is not None else "this scar"
            parts = []
            if names:
                shown = list(dict.fromkeys(UNREADABLE_OF.get(n, n) for n in names))
                parts.append(f"{', '.join(shown)} present but unreadable (empty or malformed)")
            if missing:
                parts.append(f"{', '.join(missing)} missing")
            raise UnreadableValue(
                f"{who} cannot be rewritten: {'; '.join(parts)}. Fix them by hand "
                "(scar lint names each one), then run the command again. Nothing was written.")

    def _spell(self, name: str) -> str:
        """How the single-line field `name` is written: see `_spell_scalar`."""
        return _spell_scalar(name, getattr(self, name))

    def to_text(self) -> str:
        self.refuse_unreadable()
        self._refuse_line_breaks()
        lines = ["---"]
        if self.amends is not None:
            lines.append(f"amends: {self.amends}")
        lines += [f"amends: {raw}".rstrip() for raw in self.amends_raw]
        if self.amends_base:
            lines.append(f"amends_base: {self._spell('amends_base')}")
        if self.id is not None:
            lines.append(f"id: {self.id}")
        # ONE rule for every single-line field (#532): a value is written bare
        # when the reader reads that bare text back as the same value, and
        # quoted (the one pair, the exact inverse of _unquote) when it does not.
        # The reader itself is asked, so no per-character case lives here, and a
        # value no spelling reads back is refused, never written as another.
        lines += [f"type: {self._spell('type')}", f"title: {self._spell('title')}",
                  f"severity: {self._spell('severity')}", f"confidence: {self.confidence}"]
        if self.created:
            lines.append(f"created: {self._spell('created')}")
        if self.authors:
            lines.append("authors: " + _spell_list(self.authors))
        if self.promoted_by:
            lines.append(f"promoted_by: {self._spell('promoted_by')}")
        if self.promoted_by_source:
            lines.append(f"promoted_by_source: {self._spell('promoted_by_source')}")
        if self.promoted_from:
            lines.append(f"promoted_from: {self._spell('promoted_from')}")
        if self.promotion_act:
            lines.append(f"promotion_act: {self._spell('promotion_act')}")
        if self.promotion_receipt:
            lines.append(f"promotion_receipt: {self._spell('promotion_receipt')}")
        lines.append("anchors:")
        lines += [f"  - path: {_spell_item('path', p, 'path_anchors')}" for p in self.path_anchors]
        lines += [f"  - pattern: {_spell_item('pattern', p, 'pattern_anchors', (_quote(p),))}"
                  for p in self.pattern_anchors]
        lines += [f"  - symbol: {_spell_item('symbol', s, 'symbol_anchors')}"
                  for s in self.symbol_anchors]
        lines += [f"  - command: {_spell_item('command', c, 'command_anchors', (_quote(c),))}"
                  for c in self.command_anchors]
        if self.evidence:
            lines.append("evidence:")
            lines += [f"  - {_spell_evidence(e)}" for e in self.evidence]
        if (self.expires_condition or self.review_after
                or self.review_after_firings is not None):
            lines.append("expires:")
            if self.expires_condition:
                lines.append(f"  condition: {_quote(self.expires_condition)}")
            if self.review_after:
                lines.append(f"  review_after: {self._spell('review_after')}")
            if self.review_after_firings is not None:
                lines.append(f"  review_after_firings: {self.review_after_firings}")
        if self.violation:
            lines.append(f"violation: {_quote(self.violation)}")
        if self.revives_if:
            lines.append(f"revives_if: {_quote(self.revives_if)}")
        lines += [f"status: {self._spell('status')}", "---", "", self.body.strip(), ""]
        return "\n".join(lines)


# Every Scar field is in exactly ONE of these three sets (pinned by
# tests/test_record.py against dataclasses.fields(Scar), so a new field fails
# until someone decides which it is). An amendment (#528) replaces AMENDABLE
# from the candidate, keeps PRESERVED from the active scar (evidence only
# grows), and never carries AMENDMENT_META onto the target. Hash, merge and
# scaffold all iterate AMENDABLE, so a field added there is picked up by all
# three with no other edit.
AMENDABLE = ("title", "severity", "confidence", "path_anchors", "pattern_anchors",
             "symbol_anchors", "command_anchors", "expires_condition", "review_after",
             "review_after_firings", "violation", "revives_if", "body")
PRESERVED = ("id", "type", "status", "created", "authors", "promoted_by",
             "promoted_by_source", "promotion_act", "promotion_receipt",
             "promoted_from", "evidence")
# An unreadable name that is a second reason for a field, mapped to the field a
# person reads about.
UNREADABLE_OF = {"authors_empty": "authors"}
# PRESERVED fields' unreadable names: what a merge keeps from the target.
PRESERVED_UNREADABLE = PRESERVED + ("authors_empty",)
AMENDMENT_META = ("unreadable_fields", "amends", "amends_base", "amends_raw")
# The names `amends` can leave in unreadable_fields: present but not a positive
# whole number, or present on more than one line (which one would win is a
# guess, so neither does).
AMENDS_UNREADABLE = ("amends", "amends_duplicate")
_TRAILING_COMMENT_RE = re.compile(r"\s+#.*$")


def _quote(value: str) -> str:
    # The ONE emission policy for quoted fields: exactly one double-quote
    # pair, no wrapper flip, no escaping. Released parsers only remove
    # double-quote wrappers, and _unquote's pair removal recovers any
    # single-line interior, including embedded/edge quotes, so this is
    # the exact inverse of parse (#203).
    return f'"{value}"'


def _unquote(value: str) -> str:
    # Remove exactly ONE matching wrapper-quote pair, never edge quote
    # characters that are part of the value (#202: to_text always adds one
    # double-quote pair, so pair-removal is the exact inverse; char-wise
    # .strip('"') corrupted regexes with edge/embedded quotes). A trailing
    # "  # comment" after the closing quote is dropped first: quoted values
    # skip _strip_inline_comment (a '#' inside quotes is data), which
    # otherwise fuses the template's trailing comments into the value.
    if value[:1] in ('"', "'"):
        closing = value.rfind(value[0])
        if closing > 0:
            tail = value[closing + 1:]
            if not tail or _TRAILING_COMMENT_RE.fullmatch(tail):
                return value[1:closing]
    return value


def _reads_back(probe: str, name: str, value) -> bool:
    """Does a frontmatter made of the one line `probe` read, in field `name`, as
    `value`? The writer's only test of a spelling is the reader itself."""
    try:
        return getattr(parse_scar_text(f"---\n{probe}\n---\n"), name) == value
    except ParseError:
        return False


def _unspellable(name: str) -> UnreadableValue:
    return UnreadableValue(f"{name} cannot be written so that it reads back as the same value "
                           "(no spelling of it is read as itself). Fix it by hand, then run "
                           "the command again. Nothing was written.")


def _spell_scalar(name: str, value: str) -> str:
    """The text after `name:` for a one-line scalar: bare when the reader reads it
    back as `value`, else in the one quote pair, else refused."""
    for text in (value, _quote(value)):
        if _reads_back(f"{name}: {text}", name, value):
            return text
    raise _unspellable(name)


def _spell_item(kind: str, value: str, name: str, candidates: tuple[str, ...] = ()) -> str:
    """The text after `- kind:` for a list item, as `_spell_scalar` does for a scalar."""
    for text in candidates or (value, _quote(value)):
        if _reads_back(f"anchors:\n  - {kind}: {text}", name, [value]):
            return text
    raise _unspellable(name)


def _spell_evidence(entry: str) -> str:
    """An evidence entry (`kind: value`), always held as the value, as written:
    bare when the reader reads it back whole, else the value in the one quote
    pair, else refused. The same rule as every other field, so a value that
    itself starts and ends in quotes is written wrapped, not "as it stands".
    A note recording "module deleted in #99" kept only "module deleted in" the
    next time the file was read, and with it the actor stamp #442 puts at the
    note's end."""
    kind, sep, value = entry.partition(": ")
    for text in ((entry,) if not sep else (entry, f"{kind}: {_quote(value)}")):
        if _reads_back(f"evidence:\n  - {text}", "evidence", [entry]):
            return text
    raise _unspellable("evidence")


def _spell_list(items: list[str]) -> str:
    """The flow list `authors: [...]`, each item in the one quote pair; refused when
    the reader would split it differently (an item with `", "` inside)."""
    text = "[" + ", ".join(_quote(a) for a in items) + "]"
    if _reads_back(f"authors: {text}", "authors", items):
        return text
    raise _unspellable("authors")


def _strip_inline_comment(value: str) -> str:
    # Strip an unquoted inline comment (YAML: a '#' after whitespace starts a
    # comment). The template ships '# ...' on every field; a copied-but-uncleaned
    # comment otherwise lands in the value, silently for confidence/severity,
    # loudly for type. Quoted values are left intact so a '#' inside a quoted
    # scalar (title, condition) stays data. See issue #69.
    if '"' not in value and "'" not in value:
        value = value[:_comment_start(value)].rstrip()
    return value


def _comment_start(value: str) -> int:
    """Where the first `<whitespace>#` comment begins, else len(value): what
    the old `re.sub` on blanks then `#` removed, found in one pass. The regex retried
    from every blank of a long run (a 60,000 space value cost seconds); here each
    run is walked once, from the `#` that ends it. `.` stops at a newline and
    `$` allows one at the very end, so a `#` whose tail holds a newline of its
    own is no comment (the next `#` may be)."""
    if "#" not in value:
        return len(value)
    last = len(value) - 1
    nl = value.rfind("\n")
    before_nl = value.rfind("\n", 0, nl) if nl == last else -1
    k = value.find("#")
    while k != -1:
        if k and value[k - 1].isspace() and (nl <= k or (nl == last and before_nl <= k)):
            s = k - 1
            while s and value[s - 1].isspace():
                s -= 1
            return s
        k = value.find("#", k + 1)
    return len(value)


_FLOW_ITEM_RE = re.compile(r"""\s*(?:"(.*?)"|'(.*?)'|([^,\]"'\[][^,\]]*?))\s*(?=[,\]])""")


def _split_flow_list(raw: str) -> list[str] | None:
    """Items of a one-line YAML flow list, or None when it is not well formed.
    Commas inside a quoted item are data, a quoted item closes at the first
    quote followed by ',' or ']', and a "  # comment" after the closing ']'
    is dropped. Nothing is guessed: any other shape is None."""
    s = raw.strip()
    if not s.startswith("["):
        return None
    items: list[str] = []
    i = 1
    while True:
        while s[i:i + 1].isspace():
            i += 1
        if s[i:i + 1] == "]":
            break
        m = _FLOW_ITEM_RE.match(s, i)
        if not m:
            return None
        dq, sq, bare = m.groups()
        item = dq if dq is not None else sq if sq is not None else bare.strip()
        if bare is not None and (not item or re.search(r"\s#", item)):
            return None
        items.append(item)
        i = m.end()
        if s[i] == ",":
            i += 1
    tail = s[i + 1:]
    if tail and not _TRAILING_COMMENT_RE.fullmatch(tail):
        return None
    return items


# ---------------------------------------------------------------------------
# The ONE frontmatter reader (#532). Every key a scar file carries is read here
# and nowhere else; lint, renames and signedpromote ask this module for spans
# and kinds instead of matching the text again.
#
# The contract: an ABSENT key reads as its default; a key that is PRESENT but
# has no readable value (empty, quoted-empty, a comment, a malformed number) is
# recorded in Scar.unreadable_fields and holds an empty value, never a default
# and never the next line. A value may continue on a later line only when that
# line is indented deeper than the key line (YAML's rule; a list item is
# measured at its dash, a tab counts as 8 columns); only its first line counts.
# A list dash alone on its line, with its key on a deeper line below, is one
# entry. A list item's value that starts with `#` is data, as released; the two
# machine-written act lines are the text of their own line and nothing else.
# ---------------------------------------------------------------------------

# One key line: indent, optional list dash, key, colon, the rest of the line.
# The gap characters are [^\S\n], every character `\s` matches except LF, so a
# no-break space, form feed or U+2028 around a colon read as they always did.
_KEY_LINE_RE = re.compile(
    r"(?P<ind>[^\S\n]*)(?P<dash>-[^\S\n]*)?(?P<key>[A-Za-z_][A-Za-z0-9_]*):(?P<rest>.*)")
_TAB_COLUMNS = 8


class Token(NamedTuple):
    """One `key: value` line of a frontmatter block (a scalar, or a `- key:`
    list item). `val_start`/`val_end` are offsets in the text the tokens were
    read from, around the stripped value on that same line; `cont` is the first
    line of a deeper-indented continuation (stripped), only looked for when the
    same-line value is empty or a comment."""
    line_no: int
    ind: str
    col: int
    dash: bool
    key: str
    rest: str
    val_start: int
    val_end: int
    cont: str | None
    # The line has two readings and the reader takes neither (fail closed): a key
    # on the line after a dash alone that could be that entry's key or a sibling
    # (a scalar one level up), or a `- key:` item whose value would be the next
    # `- key:` item.
    ambiguous: bool = False
    # The key line follows a dash alone on its line, whether or not it belongs to
    # that entry (lint reads such a key as the entry's kind, as 0.40.0 did).
    after_dash: bool = False

    @property
    def at_col0(self) -> bool:
        return not self.ind and not self.dash


_INDENT_RE = re.compile(r"[^\S\n]*")
# A line that is only a list dash: its entry's key is on a later, deeper line.
_DASH_ONLY_RE = re.compile(r"[^\S\n]*-[^\S\n]*")


def _continuation(lines: list[str], i: int, col: int) -> str | None:
    """The first non-blank line after line `i`, stripped, when it is indented
    deeper than `col`; None when it is not (the key is then empty). Walks by
    index: a copy of the rest of the file per empty key would make a file of
    n empty keys cost n squared."""
    for j in range(i + 1, len(lines)):
        line = lines[j]
        if line.strip():
            deeper = len(_INDENT_RE.match(line).group().expandtabs(_TAB_COLUMNS)) > col
            return line.strip() if deeper else None
    return None


# The keys a list item can have, and the Scar field each one feeds.
_EVIDENCE_KINDS = ("commit", "pr", "issue", "incident", "note", "url")
_LIST_FIELD = {"path": "path_anchors", "pattern": "pattern_anchors",
               "symbol": "symbol_anchors", "command": "command_anchors",
               **{kind: "evidence" for kind in _EVIDENCE_KINDS}}
# The scalar keys the reader looks up on a line of their own (act lines are
# column 0 only, and not here).
_SCALAR_KEYS = ("id", "type", "title", "severity", "confidence", "created", "authors",
                "promoted_by", "promoted_by_source", "promoted_from", "condition",
                "review_after", "review_after_firings", "violation", "revives_if",
                "status", "amends", "amends_base")
# What a list block holds, by the column-0 key that opens it.
_BLOCK_FIELDS = {"anchors": ("path_anchors", "pattern_anchors", "symbol_anchors",
                             "command_anchors"), "evidence": ("evidence",)}
_DASH_KEY_RE = re.compile(r"-[^\S\n]*[A-Za-z_][A-Za-z0-9_]*:")


def _tokens(front: str, base: int = 0) -> list[Token]:
    """Every key line of a frontmatter block, in order. A list dash alone on its
    line (`  -`) followed by a deeper `key: value` line is ONE entry (YAML 1.2
    8.2.1: the entry's mapping starts on the next line) when that key is a list
    kind, so that key line is a dash token measured at the dash. The same dash
    before a deeper key that is not a list kind (a scalar the old reader also
    took), or before a list kind that is not deeper, has two readings: the key
    line is flagged ambiguous. A dash alone before anything else is an empty
    entry and starts nothing."""
    out: list[Token] = []
    lines = front.split("\n")
    pos = 0
    pending: tuple[str, int] | None = None  # (indent, column) of a dash-only line
    for i, line in enumerate(lines):
        m = _KEY_LINE_RE.fullmatch(line)
        if m:
            rest = m["rest"]
            value = rest.strip()
            val_start = base + pos + m.start("rest") + (len(rest) - len(rest.lstrip()))
            ind, dash = m["ind"], bool(m["dash"])
            col = len(ind.expandtabs(_TAB_COLUMNS))
            key = m["key"]
            ambiguous = False
            after_dash = pending is not None and not dash
            if pending is not None and not dash:
                if col > pending[1] and key in _LIST_FIELD:
                    ind, dash, col = pending[0], True, pending[1]
                else:
                    ambiguous = col > pending[1] or key in _LIST_FIELD
            pending = None
            cont = (_continuation(lines, i, col)
                    if not value or value.startswith("#") else None)
            # `- key:` with nothing after it, whose next deeper line is another
            # item: the value would be that whole line and the item another
            # entry as well.
            if dash and not value and cont is not None and _DASH_KEY_RE.match(cont):
                ambiguous = True
            out.append(Token(i, ind, col, dash, key, rest,
                             val_start, val_start + len(value), cont, ambiguous, after_dash))
        elif _DASH_ONLY_RE.fullmatch(line):
            ind = _INDENT_RE.match(line).group()
            pending = (ind, len(ind.expandtabs(_TAB_COLUMNS)))
        elif line.strip():
            pending = None
        pos += len(line) + 1
    return out


class Frontmatter(NamedTuple):
    """Where the frontmatter block sits in a scar file's text."""
    start: int
    end: int
    body_start: int


def frontmatter_bounds(text: str) -> Frontmatter | None:
    """The span of the frontmatter block, None when the text has none. The ONE
    boundary rule: the first line that starts with `---` closes the block, so
    `---x` and `----` close it too, for the parser and for everyone who asks."""
    m = _FRONTMATTER_RE.match(text)
    return Frontmatter(m.start(1), m.end(1), m.start(2)) if m else None


def split_frontmatter(text: str) -> tuple[str, str] | None:
    """(frontmatter, body) of a scar file's text, None when it has no block."""
    b = frontmatter_bounds(text)
    return None if b is None else (text[b.start:b.end], text[b.body_start:])


def frontmatter_tokens(text: str) -> list[Token]:
    """Every key line of the frontmatter, offsets taken in `text`."""
    b = frontmatter_bounds(text)
    return [] if b is None else _tokens(text[b.start:b.end], b.start)


def has_key(text: str, key: str) -> bool:
    """Is `key` written as a scalar in the frontmatter, whatever its value?"""
    return any(t.key == key and not t.dash for t in frontmatter_tokens(text))


def has_flow_anchors(text: str) -> bool:
    """`anchors: [...]` on the key line (#344). A trailing comment is no value."""
    for t in frontmatter_tokens(text):
        if t.at_col0 and t.key == "anchors":
            tail = t.rest.lstrip(" \t")
            if tail and not tail[0].isspace() and tail[0] != "#":
                return True
    return False


def anchor_block_kinds(text: str) -> list[str]:
    """The `- kind:` names written inside the `anchors:` block, in order (#344).
    The block is every indented or blank line after the first `anchors:` line,
    up to and including the last line of the frontmatter. A kind on a dash's own
    line (`-` then `  kind: x`) counts, as the reader reads it."""
    b = frontmatter_bounds(text)
    if b is None:
        return []
    front = text[b.start:b.end]
    lines = front.split("\n")
    start = next((i for i, line in enumerate(lines) if line.startswith("anchors:")), None)
    if start is None:
        return []
    end = next((i for i in range(start + 1, len(lines))
                if lines[i] and lines[i][0] not in " \t"), len(lines))
    return [t.key for t in _tokens(front)
            if (t.dash or t.after_dash) and start < t.line_no < end
            and all(c == "_" or "a" <= c <= "z" for c in t.key)]


def _value(tok: Token, strip_comment: bool = True, unquote: bool = True,
           keep_blank: bool = False, hash_is_data: bool = False) -> str:
    """The value a key line holds: the same-line text, else the first deeper
    continuation line, comment-stripped (when the field reads comments) and
    unquoted. Empty means the key is present with nothing readable in it.

    `key: # x` is empty for a scalar that strips a trailing note, and a deeper
    line below does not rescue it (a comment is no value, so which line holds the
    value is a guess): the key is unreadable. The value of a list item or
    evidence entry that starts with `#` is data (`- issue: #42` is a reference),
    as released, and so is it for the fields in `_HASH_IS_DATA` (`hash_is_data`).
    A value that is only blanks once unquoted is empty too, unless the writer
    quotes the field (`keep_blank`): a bare write of blanks would read back
    empty."""
    text = tok.rest.strip()
    comment_empties = strip_comment and not tok.dash and not hash_is_data
    if comment_empties and text.startswith("#"):
        return ""
    if not text and tok.cont is not None:
        text = tok.cont
        if comment_empties and text.startswith("#"):
            text = ""
    if strip_comment:
        text = _strip_inline_comment(text)
    value = _unquote(text) if unquote else text
    if not keep_blank and not value.strip():
        return ""
    return value


# Keys whose value the writer always quotes, so a blank one reads back as it was.
_KEEPS_BLANK = ("pattern", "command", "violation", "revives_if", "condition")
# Keys whose value may start with `#`: a regex (`violation: #todo`), or free text
# the writer always quotes. Released parsers read them as data, so this one does.
_HASH_IS_DATA = ("violation", "revives_if", "condition")


class _Reader:
    """One parse's view of the tokens: the first scalar per key (a duplicate
    key stays first-wins, as released), every list item in file order, the
    column-0 act lines, and the unreadable names collected so far."""

    def __init__(self, tokens: list[Token]) -> None:
        self.scalars: dict[str, list[Token]] = {}
        self.col0: dict[str, Token] = {}
        self.dashes: list[Token] = []
        self.unreadable: list[str] = []
        block = ""  # the column-0 key whose lines these are
        for t in tokens:
            if t.at_col0:
                block = t.key
            if t.dash:
                self.dashes.append(t)
                continue
            if t.ambiguous:
                # A key after a dash alone: the entry's key, or a sibling. Two
                # readings, so the list it may belong to is unreadable, and so is
                # the scalar when it is one (read in `scalar`).
                if t.key in _LIST_FIELD:
                    self.bad(_LIST_FIELD[t.key])
                elif t.key in _SCALAR_KEYS:
                    for name in _BLOCK_FIELDS.get(block, ()):
                        self.bad(name)
            self.scalars.setdefault(t.key, []).append(t)
            if t.at_col0:
                self.col0.setdefault(t.key, t)

    def bad(self, name: str) -> None:
        if name not in self.unreadable:
            self.unreadable.append(name)

    def scalar(self, key: str, default: str = "", field: str | None = None,
               strip_comment: bool = True) -> str:
        """The ONE read path for a scalar. Absent is `default`. Present but with
        no readable value is "" and the field's name is recorded: never the
        default, never the next line."""
        toks = self.scalars.get(key)
        if not toks:
            return default
        value = ("" if toks[0].ambiguous else
                 _value(toks[0], strip_comment, keep_blank=key in _KEEPS_BLANK,
                        hash_is_data=key in _HASH_IS_DATA))
        if not value:
            self.bad(field or key)
        return value

    def act(self, key: str) -> str:
        """`promotion_act` / `promotion_receipt`: column 0 and nowhere else (an
        indented line of that name belongs to whatever block holds it), and the
        text of that one line, exactly as released: only spaces and tabs are
        stripped around it (a no-break space or form feed is part of the value),
        and a deeper line below is not a continuation. Machine-written lines
        are never wrapped, so none is looked for."""
        tok = self.col0.get(key)
        if tok is None:
            return ""
        raw = tok.rest.lstrip(" \t").rstrip(" \t\r")
        value = _unquote(_strip_inline_comment(raw))
        if not value.strip():
            self.bad(key)  # a quoted blank is no more a value than a bare one
            return ""
        return value

    def items(self, key: str, field: str, strip_comment: bool = True) -> list[str]:
        """Every `- key: value` item, in order. An item with no readable value
        is dropped and the list's name recorded."""
        out = []
        for t in self.dashes:
            if t.key == key:
                value = ("" if t.ambiguous else
                         _value(t, strip_comment, keep_blank=key in _KEEPS_BLANK))
                if value:
                    out.append(value)
                else:
                    self.bad(field)
        return out

    def evidence(self) -> list[str]:
        out = []
        for t in self.dashes:
            if t.key in _EVIDENCE_KINDS:
                value = "" if t.ambiguous else _value(t)
                if value:
                    out.append(f"{t.key}: {value}")
                else:
                    self.bad("evidence")
        return out

    def authors(self) -> list[str]:
        toks = self.scalars.get("authors")
        if not toks:
            return []
        raw = "" if toks[0].ambiguous else toks[0].rest.strip() or toks[0].cont or ""
        items = _split_flow_list(raw) if raw else None
        if items is None:
            # nothing at all after the key is a missing value; anything else that
            # is not a one-line flow list is a malformed one
            self.bad("authors" if raw or toks[0].ambiguous else "authors_empty")
            return []
        return items

    def amends(self) -> int | None:
        """The positive int in `amends:`. Absent is None. Present but anything
        else (empty, 0, negative, 3.5, abc, [3]) is None AND "amends" is
        unreadable, so the file stays an amendment that lint refuses instead of
        becoming a new scar (missing key is not a value). Present on more than
        one line is also unreadable: which one would win is a guess."""
        toks = self.scalars.get("amends")
        if not toks:
            return None
        if len(toks) > 1:
            self.bad("amends_duplicate")
            return None
        raw = "" if toks[0].ambiguous else _value(toks[0], unquote=False)
        if re.fullmatch(r"[0-9]+", raw) and int(raw) > 0:
            return int(raw)
        self.bad("amends")
        return None

    def amends_raw(self) -> tuple[str, ...]:
        """The text after every `amends:` key, as written, for a rewrite to
        write back what it read (only used for an `amends` it could not read)."""
        return tuple(t.rest.strip() for t in self.scalars.get("amends", [])
                     if not t.ind.strip(" \t"))

    def whole(self, key: str, field: str, convert, default=None):
        """A scalar converted by `convert` (ValueError means malformed). Absent
        is `default`; unreadable or malformed records `field` and is `default`."""
        raw = self.scalar(key, field=field)
        if not raw:
            return default
        try:
            return convert(raw)
        except ValueError:
            self.bad(field)
            return default


def _non_negative_int(raw: str) -> int:
    value = int(raw)
    if value < 0:
        raise ValueError(raw)
    return value


def parse_scar_text(text: str) -> Scar:
    split = split_frontmatter(text)
    if split is None:
        raise ParseError("no YAML frontmatter (--- block), scar can never fire")
    front, body = split
    r = _Reader(_tokens(front))

    authors = r.authors()
    amends = r.amends()
    confidence = r.whole("confidence", "confidence", float, 0.5)

    return Scar(
        type=r.scalar("type", "deadend"),
        title=r.scalar("title", strip_comment=False),
        id=r.whole("id", "id", int),
        severity=r.scalar("severity", "medium"),
        confidence=confidence,
        created=r.scalar("created"),
        authors=authors,
        unreadable_fields=r.unreadable,
        promoted_by=r.scalar("promoted_by"),
        promoted_by_source=r.scalar("promoted_by_source") or None,
        promotion_act=r.act("promotion_act"),
        promotion_receipt=r.act("promotion_receipt"),
        promoted_from=r.scalar("promoted_from"),
        path_anchors=r.items("path", "path_anchors"),
        # Raw-regex contract for pattern and command, same as violation: wrapper
        # quotes removed, nothing un-escaped, and a '#' is data. Single-quote
        # wrappers removed too so the silently-dead single-quoted trap (daimon
        # 0021) cannot recur.
        pattern_anchors=r.items("pattern", "pattern_anchors", strip_comment=False),
        symbol_anchors=r.items("symbol", "symbol_anchors"),
        command_anchors=r.items("command", "command_anchors", strip_comment=False),
        # Evidence values get the same inline-comment strip as scalar fields (#69,
        # #144): the template documents evidence lines WITH trailing comments, and
        # an unstripped comment silently voids the receipt downstream. Quoted
        # values keep their '#'.
        evidence=r.evidence(),
        expires_condition=r.scalar("condition", field="expires_condition"),
        review_after=r.scalar("review_after"),
        # NOT a prefix collision with review_after: a key is its whole name up
        # to the colon, so "review_after_firings: 10" is not review_after.
        # Absent is None, which is NOT 0 (0 is an explicit "never escalate");
        # malformed is unreadable, never coerced to 0.
        review_after_firings=r.whole("review_after_firings", "review_after_firings",
                                     _non_negative_int),
        # Matched-pair removal, same as pattern/command/condition (#202): a
        # single-quoted violation value must not keep its wrapper attached
        # (silently-dead tripwire, #200), and a value with edge quotes of its
        # own must not lose them.
        violation=r.scalar("violation"),
        # Same raw-regex contract as violation (#205). Parsed unconditionally so
        # a promote/archive round-trip cannot drop it (#4).
        revives_if=r.scalar("revives_if"),
        status=r.scalar("status", "active"),
        body=body.strip(),
        amends=amends,
        amends_base=r.scalar("amends_base"),
        amends_raw=r.amends_raw() if amends is None else (),
    )
