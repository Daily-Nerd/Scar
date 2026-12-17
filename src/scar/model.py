"""The scar model: the ONE parser/serializer for the whole system.

Frontmatter is a constrained YAML subset parsed line-wise on purpose: zero
dependencies keeps hook startup ~20ms, and the format is ours to constrain.
Anything this module can't parse, no Scar tool fires on, so every consumer
must go through here (hooks included, eventually) to prevent parser drift.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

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
# exactly what is replaced. Every other key keeps _field's tolerance for leading
# whitespace; these two do not, because only a machine writes them (always at
# column 0) and an indented line of that name belongs to whatever block holds it.
ACT_LINE_RE = re.compile(r"^promotion_(act|receipt):[ \t]*(.*?)[ \t\r]*$", re.MULTILINE)
_URL_RE = re.compile(r"^https?://")


def is_valid_url(value: str) -> bool:
    """True iff value is an http(s) URL. Used by lint to flag durable-link
    evidence (url:) that isn't actually a link (#50)."""
    return bool(_URL_RE.match(value.strip()))


class ParseError(ValueError):
    """Text is not a scar (no/malformed frontmatter)."""


class LineBreakInField(ValueError):
    """A single-line field holds a line break, so writing it would start a new
    key (a title of "x\\namends: 1" is an amendment). Nothing is written."""


# The ONE definition of where a line ends for a scar file. The parser's own line
# end is LF (`^`/`$` in MULTILINE mode, `.`, the gap class below and
# `_continuation`'s split all work on it); the file layer also reads a lone CR as
# a line end (`read_scar_text` translates newlines like open()). `to_text`
# refuses exactly those two, so by construction no value parsed from a file can
# be refused when it is written back, and a refused one is exactly what would
# start a new key on the next read. VT, FF, NEL, U+2028 and U+2029 are ordinary
# characters inside a value: released parsers read them so, and main's own
# `scar challenge --reason` can write one into a note.
LINE_END = "\n"
_FILE_LINE_ENDS = LINE_END + "\r"
_LINE_BREAK_RE = re.compile("[" + _FILE_LINE_ENDS + "]")
# Horizontal whitespace: every character `\s` matches except the line end. The
# gap around a colon and a key's indent use it, never bare `\s` (which also
# crosses the line end and swallowed a sibling key) and never `[ \t]` (which
# missed NBSP, FF and the rest that released parsers skipped).
_HSPACE = r"[^\S" + LINE_END + r"]"
# The fields to_text writes on one line. The body is the only free-form field.
_SINGLE_LINE_TEXT = ("type", "title", "severity", "created", "promoted_by",
                     "promoted_by_source", "promoted_from", "promotion_act",
                     "promotion_receipt", "expires_condition", "review_after",
                     "violation", "revives_if", "status", "amends_base")
_SINGLE_LINE_LISTS = ("authors", "path_anchors", "pattern_anchors", "symbol_anchors",
                      "command_anchors", "evidence")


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
    def fires(self) -> bool:
        """The ONE test of whether a scar injects: its status fires AND none of
        the scalars with a meaningful default is present but empty. Every
        matcher, hook and liveness pass asks this, never `policy(status)`."""
        return policy(self.status).fires and not any(
            name in self.unreadable_fields for name in BLANK_REFUSED)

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

    def to_text(self) -> str:
        self._refuse_line_breaks()
        lines = ["---"]
        if self.amends is not None:
            lines.append(f"amends: {self.amends}")
            if self.amends_base:
                lines.append(f"amends_base: {self.amends_base}")
        if self.id is not None:
            lines.append(f"id: {self.id}")
        # Free text is written bare unless parsing it bare would drop
        # characters that belong to it (a value that starts and ends with a
        # quote, or carries a trailing "  # x"): then it gets the one
        # _quote pair, the exact inverse of _unquote.
        title = self.title if _unquote(self.title) == self.title else _quote(self.title)
        lines += [f"type: {self.type}", f"title: {title}",
                  f"severity: {self.severity}", f"confidence: {self.confidence}"]
        if self.created:
            lines.append(f"created: {self.created}")
        if self.authors:
            lines.append("authors: [" + ", ".join(_quote(a) for a in self.authors) + "]")
        if self.promoted_by:
            lines.append(f"promoted_by: {self.promoted_by}")
            if self.promoted_by_source:
                lines.append(f"promoted_by_source: {self.promoted_by_source}")
        if self.promoted_from:
            lines.append(f"promoted_from: {self.promoted_from}")
        if self.promotion_act:
            lines.append(f"promotion_act: {self.promotion_act}")
        if self.promotion_receipt:
            lines.append(f"promotion_receipt: {self.promotion_receipt}")
        lines.append("anchors:")
        lines += [f"  - path: {p}" for p in self.path_anchors]
        lines += [f"  - pattern: {_quote(p)}" for p in self.pattern_anchors]
        lines += [f"  - symbol: {s}" for s in self.symbol_anchors]
        lines += [f"  - command: {_quote(c)}" for c in self.command_anchors]
        if self.evidence:
            lines.append("evidence:")
            lines += [f"  - {_evidence_line(e)}" for e in self.evidence]
        if (self.expires_condition or self.review_after
                or self.review_after_firings is not None):
            lines.append("expires:")
            if self.expires_condition:
                lines.append(f"  condition: {_quote(self.expires_condition)}")
            if self.review_after:
                lines.append(f"  review_after: {self.review_after}")
            if self.review_after_firings is not None:
                lines.append(f"  review_after_firings: {self.review_after_firings}")
        if self.violation:
            lines.append(f"violation: {_quote(self.violation)}")
        if self.revives_if:
            lines.append(f"revives_if: {_quote(self.revives_if)}")
        lines += [f"status: {self.status}", "---", "", self.body.strip(), ""]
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
AMENDMENT_META = ("unreadable_fields", "amends", "amends_base")
# The names `amends` can leave in unreadable_fields: present but not a positive
# whole number, or present on more than one line (which one would win is a
# guess, so neither does).
AMENDS_UNREADABLE = ("amends", "amends_duplicate")
# The scalars whose default means something. Present but empty, the value is ""
# (or the default for confidence, which is a float) and the name lands in
# unreadable_fields, so lint refuses the file and `Scar.fires` is False.
BLANK_REFUSED = ("type", "severity", "confidence", "status")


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


def _strip_inline_comment(value: str) -> str:
    # Strip an unquoted inline comment (YAML: a '#' after whitespace starts a
    # comment). The template ships '# ...' on every field; a copied-but-uncleaned
    # comment otherwise lands in the value, silently for confidence/severity,
    # loudly for type. Quoted values are left intact so a '#' inside a quoted
    # scalar (title, condition) stays data. See issue #69.
    if '"' not in value and "'" not in value:
        value = re.sub(r"\s+#.*$", "", value).rstrip()
    return value


def _evidence_line(entry: str) -> str:
    """An evidence entry as written. One that parsing would cut at a ' #' (the
    inline-comment strip) is wrapped in the one quote pair, so it reads back
    whole: a note recording "module deleted in #99" kept only "module deleted
    in" the next time the file was read, and with it the actor stamp #442 puts
    at the note's end. Entries with quotes already are left as they are: the
    strip skips them."""
    kind, sep, value = entry.partition(": ")
    if sep and '"' not in value and "'" not in value and _strip_inline_comment(value) != value:
        return f"{kind}: {_quote(value)}"
    return entry


def _columns(prefix: str) -> int:
    """The width of leading whitespace in columns (a tab stops at 8), the one
    measure of indent. Counting characters made a tab-indented continuation
    (one character) shallower than its key (two spaces), so it was dropped
    where the released parser read it."""
    return len(prefix.expandtabs())


def _indent(line: str) -> int:
    return _columns(line[:len(line) - len(line.lstrip())])


def _continuation(front: str, end: int, key_indent: int) -> str:
    """The value a key kept on the line AFTER it: the next non-blank line,
    but only when it is indented deeper than the key's own line (YAML
    continuation). A line at the same or a lower indent is another key or list
    item and is never swallowed. "" when there is none."""
    for line in front[end + 1:].split(LINE_END):
        if line.strip():
            return line.strip() if _indent(line) > key_indent else ""
    return ""


_LIST_ITEM_RE: dict[str, re.Pattern[str]] = {}


def _list_items(front: str, kinds: str) -> list[tuple[str, str]]:
    """The (kind, value) pairs of `- kind: value` list lines (anchors and evidence), the
    sibling of `_raw_field` and under the same rule: only horizontal whitespace
    around the colon (`\\s*` there also matched the newline, so an empty
    `- path:` captured the NEXT line), and a value on the following line counts
    only when indented deeper than the dash. An empty value with no such
    continuation yields nothing."""
    rx = _LIST_ITEM_RE.setdefault(kinds, re.compile(
        rf"^({_HSPACE}*)-{_HSPACE}*({kinds}):{_HSPACE}*(.*?){_HSPACE}*$", re.MULTILINE))
    out = []
    for m in rx.finditer(front):
        value = m.group(3) or _continuation(front, m.end(), _columns(m.group(1)))
        if value:
            out.append((m.group(2), value))
    return out


def _list_values(front: str, kind: str) -> list[str]:
    return [value for _, value in _list_items(front, kind)]


def _key_re(name: str) -> re.Pattern[str]:
    """The ONE pattern for a `name:` key line: lookup and duplicate counting
    both use it, so what counts as "the key" cannot differ between them."""
    return re.compile(rf"^({_HSPACE}*){name}:{_HSPACE}*(.*?){_HSPACE}*$", re.MULTILINE)


def _raw_field(front: str, name: str, strip_comment: bool = True) -> str | None:
    """The ONE frontmatter key lookup. None when the key is absent, "" when it
    is present with nothing after the colon and no deeper-indented continuation
    line (missing key is not a value). Only horizontal whitespace may sit around
    the colon: `\\s*` there also matched the newline, so an empty `title:`
    captured whatever line followed, even a sibling key."""
    m = _key_re(name).search(front)
    if not m:
        return None
    value = m.group(2) or _continuation(front, m.end(), _columns(m.group(1)))
    # A free-text scalar (title) can legitimately contain a '#' (e.g. an issue
    # ref) and is written unquoted by to_text(); stripping it as a comment
    # truncates the value on round-trip (#91). Skip the strip for those fields.
    if strip_comment:
        value = _strip_inline_comment(value)
    return value


def _field(front: str, name: str, default: str = "", strip_comment: bool = True) -> str:
    """The value of `name:`, or *default* when the key is ABSENT. A key that is
    present but empty is "", never the default: where the default means
    something (active, deadend, medium, 0.5) reading the empty value as it made
    a record nobody had vetted look vetted (missing key is not a value)."""
    raw = _raw_field(front, name, strip_comment)
    return default if raw is None else raw


def _scalar(front: str, name: str, default: str = "", strip_comment: bool = True) -> str:
    """The ONE read path for a frontmatter scalar: field lookup, then the
    wrapper-quote removal. Every scalar goes through here so a parsed value
    never carries its YAML quotes (#383: type/title/severity were forgotten
    when unquoting was applied field by field)."""
    return _unquote(_field(front, name, default, strip_comment))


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


def _flow_list(front: str, name: str, unreadable: list[str]) -> list[str]:
    """The ONE read path for a one-line flow-list field (the sibling of
    _scalar). Absent is []. Present but malformed is [] too, and the name is
    appended to `unreadable` so lint can say so: never a best guess, never a
    ParseError (that would stop an otherwise good scar from firing)."""
    raw = _field(front, name, strip_comment=False)
    if not raw:
        return []
    items = _split_flow_list(raw)
    if items is None:
        unreadable.append(name)
        return []
    return items


def _amends(front: str, unreadable: list[str]) -> int | None:
    """The positive int in `amends:`. Absent is None. Present but anything else
    (empty, 0, negative, 3.5, abc, [3]) is None AND "amends" in `unreadable`,
    so the file stays an amendment that lint refuses instead of becoming a new
    scar (missing key is not a value)."""
    raw = _raw_field(front, "amends")
    if raw is None:
        return None
    if len(_key_re("amends").findall(front)) > 1:
        unreadable.append("amends_duplicate")
        return None
    if re.fullmatch(r"[0-9]+", raw) and int(raw) > 0:
        return int(raw)
    unreadable.append("amends")
    return None


def _act_scalar(front: str, name: str) -> str:
    """The value of the first column-0 `promotion_act` / `promotion_receipt`
    line, read through ACT_LINE_RE and given the same comment strip and unquote
    every scalar gets. Empty when there is none or the value is empty."""
    for m in ACT_LINE_RE.finditer(front):
        if f"promotion_{m.group(1)}" == name:
            return _unquote(_strip_inline_comment(m.group(2)))
    return ""


def _int_or_none(raw: str) -> int | None:
    """A non-negative int, or None when absent/unparseable. An unparseable
    value must NOT become 0: 0 means "never escalate", so coercing garbage to
    it would silently disarm the trigger the author was trying to set. None
    falls back to the per-type default, which is the loud path."""
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value >= 0 else None


def parse_scar_text(text: str) -> Scar:
    m = _FRONTMATTER_RE.match(text)
    if not m:
        raise ParseError("no YAML frontmatter (--- block), scar can never fire")
    front, body = m.groups()

    try:
        confidence = float(_scalar(front, "confidence", "0.5"))
    except ValueError:
        confidence = 0.5
    raw_id = _scalar(front, "id")
    try:
        scar_id: int | None = int(raw_id) if raw_id else None
    except ValueError:
        scar_id = None

    unreadable: list[str] = [name for name in BLANK_REFUSED
                             if _raw_field(front, name) == ""]
    authors = _flow_list(front, "authors", unreadable)
    amends = _amends(front, unreadable)

    # Evidence values get the same inline-comment strip as scalar fields (#69,
    # #144): the template documents evidence lines WITH trailing comments, and
    # an unstripped comment silently voids the receipt downstream (a commit SHA
    # with a comment fails _commit_shas' regex, hiding it from the
    # unreachable-evidence check). Quoted values keep their '#'.
    evidence = [f"{kind}: {_unquote(_strip_inline_comment(value).strip())}"
                for kind, value in _list_items(front, "commit|pr|issue|incident|note|url")]

    return Scar(
        type=_scalar(front, "type", "deadend"),
        title=_scalar(front, "title", strip_comment=False),
        id=scar_id,
        severity=_scalar(front, "severity", "medium"),
        confidence=confidence,
        created=_scalar(front, "created"),
        authors=authors,
        unreadable_fields=unreadable,
        promoted_by=_scalar(front, "promoted_by"),
        promoted_by_source=_scalar(front, "promoted_by_source") or None,
        promotion_act=_act_scalar(front, "promotion_act"),
        promotion_receipt=_act_scalar(front, "promotion_receipt"),
        promoted_from=_scalar(front, "promoted_from"),
        path_anchors=[_unquote(_strip_inline_comment(p))
                      for p in _list_values(front, "path")],
        pattern_anchors=[_unquote(p.strip())
                         for p in _list_values(front, "pattern")],
        symbol_anchors=[_unquote(_strip_inline_comment(s))
                        for s in _list_values(front, "symbol")],
        # Raw-regex contract, same as pattern/violation: wrapper quotes
        # removed, nothing un-escaped. Single-quote wrappers removed too so
        # the silently-dead single-quoted trap (daimon 0021) cannot recur.
        command_anchors=[_unquote(c.strip())
                         for c in _list_values(front, "command")],
        evidence=evidence,
        expires_condition=_scalar(front, "condition"),
        review_after=_scalar(front, "review_after"),
        # NOT a prefix collision with review_after: _field anchors on
        # "<name>:", and the line "review_after_firings: 10" has '_' where
        # review_after's rule needs ':'. Both directions are pinned by test,
        # because a silent cross-match here would either void the date
        # trigger or the count trigger with no error anywhere (#69 class).
        review_after_firings=_int_or_none(_scalar(front, "review_after_firings")),
        # Matched-pair removal, same as pattern/command/condition (#202): a
        # single-quoted violation value must not keep its wrapper attached
        # (silently-dead tripwire, #200), and a value with edge quotes of its
        # own must not lose them.
        violation=_scalar(front, "violation"),
        # Same raw-regex contract as violation (#205): wrapper quotes removed,
        # nothing un-escaped. Only meaningful on archived scars, but parsed
        # unconditionally so a promote/archive round-trip cannot drop it (#4).
        revives_if=_scalar(front, "revives_if"),
        status=_scalar(front, "status", "active"),
        body=body.strip(),
        amends=amends,
        amends_base=_scalar(front, "amends_base"),
    )
