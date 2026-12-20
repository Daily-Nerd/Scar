"""ScarStore, the filesystem layer: discovery, listing, init, promotion.

All path conventions live here and nowhere else. README/template content is
embedded so `scar init` works from a bare install with no data files.
"""

from __future__ import annotations

import copy
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from . import config
from .actor import Actor, has_stamp, lifecycle_note, note_safe, stamp_note
from .atomic import atomic_write_text
from .lint import AmendmentVerdict, amendment_verdict, lint_text
from .model import (AMENDABLE, AMENDMENT_STATUS, LIFECYCLE_TRANSITIONS, PROMOTE_ONLY, TYPES, ParseError,
                    Scar, UnreadableValue, parse_scar_text, policy, unsignable_reason)
from .record import (amendable_hash, amendment_diff, apply_amendment, record_hash,
                     signed_record_message, signed_record_would_change)

SLUG_MAX = 60
_TYPE_EXT_CHAIN = re.compile(r"(?:\.(?:%s))+$" % "|".join(TYPES))


def _strip_link_targets(s: str) -> str:
    """Drop markdown link targets and bare URLs. Shared by display-text cleaning
    and slug building: in both, a URL must not eat the text or the 60-char slug
    budget (#159)."""
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)  # [text](url) -> text
    return re.sub(r"https?://\S+", "", s)


_CODE_SPAN = re.compile(r"`([^`]*)`")
_PLACEHOLDER_CHARS = re.compile("[\ue000\ue001]")
_PLACEHOLDER = re.compile("\ue000(\\d+)\ue001")
# A run of `_`/`*` is an emphasis delimiter unless word characters sit on both
# sides of it (CommonMark's intraword rule). For `_` that is exact; `*` is
# treated the same way for simplicity, so `a*b` keeps its star although
# CommonMark would let it emphasise.
_EMPHASIS_RUN = re.compile(r"(?<!\w)[*_]+|[*_]+(?!\w)")


def sanitize_signal_text(s: str) -> str:
    """Clean mined git free text (revert subjects, squash-merge subjects) for
    use as a candidate title. Markdown links lose their targets, bare URLs go
    (#159), whitespace collapses, backticks are dropped but code-span content
    is kept verbatim, and `_`/`*` are removed only where they can be emphasis
    delimiters, never between two word characters, so `retry_count` survives
    (#402). Identifiers (keys, paths, components) must not be passed through
    here at all. This is DISPLAY text; a filename must not reuse the rule, see
    `slugify` (#365)."""
    # Mask code spans first so link and emphasis rules see the whole string
    # (a link may wrap a code span) while span content is never rewritten. The
    # placeholder is private-use, hence not \w, exactly like the backtick it
    # replaces, so adjacent `_`/`*` classify the same. Stray private-use
    # input is dropped so it cannot forge a placeholder.
    spans: list[str] = []

    def _mask(m: re.Match) -> str:
        spans.append(m.group(1))
        return f"\ue000{len(spans) - 1}\ue001"

    s = _PLACEHOLDER_CHARS.sub("", s)
    s = _CODE_SPAN.sub(_mask, s)
    s = _EMPHASIS_RUN.sub("", _strip_link_targets(s)).replace("`", "")
    s = _PLACEHOLDER.sub(lambda m: spans[int(m.group(1))], s)
    return " ".join(s.split())


def slugify(text: str, fallback: str = "scar") -> str:
    """The one slug normaliser (#352): every writer of a scar filename (promote,
    the MCP draft tool, harvest --write) goes through here so the rules cannot
    drift apart. Drop link targets/URLs, transliterate accents to ASCII (NFKD,
    combining marks dropped), lowercase, turn every other non-alnum run
    (including `_`, `*`, backticks) into one '-', cap at SLUG_MAX without
    leaving a sliced-mid-token fragment. Output stays ASCII on purpose:
    non-ASCII names can be stored in different normal forms per filesystem."""
    s = unicodedata.normalize("NFKD", _strip_link_targets(text))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    if len(s) > SLUG_MAX:
        cut = s[:SLUG_MAX]
        if s[SLUG_MAX] != "-" and "-" in cut:
            cut = cut.rsplit("-", 1)[0]
        s = cut.rstrip("-")
    return s or fallback


def active_slug(stem: str, scar_type: str) -> str:
    """Candidate stem -> slug for the active `NNNN-<slug>.<type>.md` name.
    A trailing `.{type}` chain (any type) is the extension leaking into the
    stem; a trailing `-{type}` is redundant only for the scar's own type."""
    stem = _TYPE_EXT_CHAIN.sub("", stem)
    slug = slugify(stem, fallback="scar")
    suffix = "-" + scar_type
    if slug.endswith(suffix):
        slug = slug[: -len(suffix)] or slug
    return slug

SKIP_NAMES = {"readme.md", "template.md"}

# The lifecycle table (#377, #442) is LIFECYCLE in model.py: lint reads it
# too, and lint cannot import the store, which imports lint.

class UnparseableCandidate(ValueError):
    """A candidate whose frontmatter cannot be parsed. Still a ValueError so
    existing callers keep catching it; promote's lint step reports it."""


class OutsideCandidates(ValueError):
    """A path given as a candidate does not resolve to a file inside
    .scars/candidates/ (a symlink pointing out, a path elsewhere). Still a
    ValueError so promote keeps reporting it as a refusal; lint reports it as a
    finding of that file."""


def _check_transition(old: str, new: str, *, via_promote: bool = False) -> None:
    if not old:
        # an empty `status:` is an unreadable field, not a lifecycle state: name it
        raise UnreadableValue(
            f"status is present but unreadable (empty or malformed), so the scar cannot "
            f"become {new}. Fix it by hand (scar lint names it), then run the command "
            "again. Nothing was written.")
    if old == "archived":
        raise ValueError(
            f"status is archived, and archived is terminal (cannot become {new}). "
            "To bring the knowledge back, write a new candidate in "
            ".scars/candidates/ that cites the archived scar, then a human "
            "promotes it")
    if new not in LIFECYCLE_TRANSITIONS.get(old, ()) or (
            ((old, new) in PROMOTE_ONLY) != via_promote):
        raise ValueError(f"illegal lifecycle transition {old} -> {new}")

class SignedRecordWouldChange(ValueError):
    """A rewrite was refused because the scar carries a promotion act that
    matches its record today and would not afterwards. Nothing was written."""

    def __init__(self, scar_id: int | None):
        self.scar_id = scar_id
        super().__init__(signed_record_message(scar_id))


class UnrecordedRewrite(Exception):
    """A write would change a scar's record or status and add no evidence note
    (#311). Every tool that rewrites what a scar says leaves a dated note
    saying so and who did it (#442); this is raised for a code path that forgot, so it is a bug in
    Scar, not a refusal a person acts on. Nothing is written."""

    def __init__(self, scar_id: int | None):
        self.scar_id = scar_id
        super().__init__(
            f"scar {scar_id}: this rewrite changes the record or status and appends "
            "no evidence note naming who did it, so nothing was written")


def _noted_state(scar: Scar) -> tuple[str | None, str]:
    """What a rewrite must record a note for: the signed record (id, type,
    title, severity, anchors, body) and the status."""
    return (record_hash(scar) if scar.id is not None else None, scar.status)


def _appends_evidence(old: Scar, new: Scar) -> bool:
    """True when *new* keeps every evidence entry of *old*, in order, and adds
    at least one that names who did it (#442): an entry carrying the actor
    stamp. A note with no actor is not a record of the write."""
    kept = len(old.evidence)
    return (len(new.evidence) > kept and new.evidence[:kept] == old.evidence
            and any(has_stamp(e) for e in new.evidence[kept:]))


def with_evidence_note(text: str, note: str, actor: Actor) -> str:
    """`text` with *note* appended as a new evidence entry, built in memory
    and written nowhere (#434). The one owner of how a note is added: stamp it
    with the actor (#442), parse, append, reserialize through Scar.to_text(),
    so an existing evidence: list
    keeps its entries and a scar with none gets one. append_evidence_note
    writes this text; a tool that signs the scar builds it first and writes
    once, last. The line ending of the file is kept, as with_act keeps it: a
    CRLF file comes back all CRLF, never a mix of the two. Raises ParseError
    for text that is not a scar."""
    crlf = text.startswith("---\r\n")
    # The same translation read_scar_text applies (one owner, _to_lf): text
    # handed over untranslated (keep_newlines) holds a lone CR the reader and
    # lint count as a line end, and to_text would refuse it as a line break.
    scar = parse_scar_text(_to_lf(text))
    scar.evidence.append(stamp_note(note, actor))
    out = scar.to_text()
    return out.replace("\n", "\r\n") if crlf else out


class CandidateNotRemoved(OSError):
    """The scar was written but its candidate file could not be removed."""

    def __init__(self, candidate: Path, cause: OSError):
        super().__init__(f"{candidate.name} was not removed: {cause}")
        self.candidate = candidate


class UnreadableScars(Exception):
    """One or more scar files in the store cannot be read (#439). `files` is
    [(path, reason)]. Raised where a short view of the store is not safe,
    which today is the receipts list signing hands to the checker."""

    def __init__(self, files: list[tuple[Path, str]]):
        self.files = list(files)
        listed = "; ".join(f"{f.name} ({why})" for f, why in self.files)
        super().__init__(
            f"{len(self.files)} scar file(s) cannot be read: {listed}. "
            "Fix or remove them first; `scar lint` shows each one.")


def read_scar_text(path: Path, *, keep_newlines: bool = False) -> str:
    """The one place a scar file is read (#439). Returns the text, or raises
    ParseError when the bytes are not valid UTF-8, so a file that cannot be
    decoded is an unparseable scar like one with no frontmatter, listed where
    those are listed. OSError is not converted: a file that cannot be opened
    is a different case and each caller decides (the store reports it as
    unreadable). Newlines are translated like open() does, so parse and lint see
    what they always saw; a caller that rewrites the file passes
    `keep_newlines` to keep the exact bytes (CRLF included)."""
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ParseError(
            f"not valid UTF-8 (byte {exc.start}: {exc.reason}); scar can never fire"
        ) from None
    return text if keep_newlines else _to_lf(text)


def _to_lf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _is_all_crlf(text: str) -> bool:
    """True when every line ending in *text* is CRLF and there is at least one."""
    return "\r\n" in text and "\n" not in text.replace("\r\n", "") \
        and "\r" not in text.replace("\r\n", "")


def read_scar(path: Path) -> Scar:
    """The parsed scar at `path`, or ParseError (no frontmatter, or not valid
    UTF-8). The reader every parse of a scar file goes through."""
    return parse_scar_text(read_scar_text(path))


def _check_rewrite(path: Path, new_text: str) -> tuple[Path, str | None]:
    """The two gates of write_active_scar (signed-record rule, unrecorded
    rewrite) as a pure judgement: raises what the write would raise, writes
    nothing. Returns the resolved target and the file's current raw text."""
    target = Path(os.path.realpath(path))
    try:
        raw_old = read_scar_text(target, keep_newlines=True)
        old = parse_scar_text(_to_lf(raw_old))
    except ParseError:
        raw_old = old = None
    try:
        new = parse_scar_text(new_text)
    except ParseError:
        new = None
    if signed_record_would_change(old, new):
        raise SignedRecordWouldChange(old.id)
    if (old is not None and new is not None
            and _noted_state(new) != _noted_state(old) and not _appends_evidence(old, new)):
        raise UnrecordedRewrite(old.id)
    return target, raw_old


def check_active_rewrite(path: Path, new_text: str) -> None:
    """Raise exactly what write_active_scar(path, new_text) would raise, and
    write nothing (#528). A batch that rewrites active scars asks this for each
    one before the first write, so the refusals this gate owns are made before
    anything changes (#377). It judges the text, not the moment: a file that
    changes after the check can still refuse its own write (the re-read guard),
    and a batch reports how far it got when that happens."""
    _check_rewrite(path, new_text)


def _as_written(raw_old: str | None, new_text: str) -> str:
    """The bytes (as text) write_active_scar puts on disk for `new_text` over a
    file that held `raw_old`: the file's line endings are kept (#464). The one
    place that rule lives, so a diff can show exactly what will be written."""
    if raw_old is not None and _is_all_crlf(raw_old) and "\r" not in new_text:
        return new_text.replace("\n", "\r\n")
    return new_text


def write_active_scar(path: Path, new_text: str) -> None:
    """The one in-place write of an active scar file (#412).

    Rule: no Scar command turns an act that matches its record into one that
    does not. An act that already mismatched or cannot be read is left to
    lint, and the file is written, so such a scar stays archivable. When the
    old act matched, the new text is accepted in exactly two cases: it keeps
    the same act over the same record, or it changes the record and carries a
    different act whose inputs_hash is the hash of the new record (#434: a tool
    that signed the new bytes). The gate does no crypto, so the second case
    proves the act was made for these bytes, not that it is genuine; the
    checker stays the authority. Anything else (record changed with the old
    act kept, act dropped, act altered over an unchanged record, text that no
    longer parses) raises SignedRecordWouldChange and the file is untouched.

    Second rule, signed or not (#311): a write that changes the record or the
    status keeps every evidence entry and appends at least one, the note that
    says what the tool did. Otherwise it raises UnrecordedRewrite and the file
    is untouched. A file that does not parse, before or after, has no record to
    compare and is not judged by this rule.
    The write goes through atomic_write_text, keeping the file's mode and
    following a symlink.

    Line endings belong to the file (#464): when the file on disk is all CRLF
    and the new text carries no CR at all (it came from a normalised read or
    from Scar.to_text()), the text is written back all CRLF. Every in-place
    rewrite passes through here, so no caller has to remember. Text that
    already carries a CR is the caller's own bytes (the signing path keeps
    them) and is written as given. A file with mixed endings is not guessed
    at: the text is written as given."""
    target, raw_old = _check_rewrite(path, new_text)
    atomic_write_text(target, _as_written(raw_old, new_text), copymode_from=target)


README = """\
# .scars/: Negative knowledge for this repo

This directory records what this codebase **refused to be**: approaches that
were tried and failed (`deadend`), configuration that looks wrong but is
intentional (`fence`), and changes that break non-obvious things elsewhere
(`landmine`).

Before "cleaning up" anything these files anchor to, read the scar first.
Every scar carries evidence (commits, PRs, incidents). If a scar is stale,
challenge it: update or archive it with a note, don't ignore it.

## The contract (humans and agents)

1. **New scars start as candidates.** Copy `template.md`, write to
   `candidates/<slug>.md` with `status: candidate`. Never write directly
   into `.scars/`, only a human reviewer promotes (`scar promote`).
2. **YAML frontmatter is mandatory.** A scar without it is unparseable and
   will NEVER fire in any tool. `scar lint` checks; the hooks warn loudly.
3. **Promotion** = human review: `scar promote candidates/<slug>.md`.
4. **Evidence required.** A scar without a pr/issue/url/commit/incident
   reference is an opinion and can be challenged on sight. Prefer durable
   pr/issue/url refs, feature-branch commit SHAs orphan on squash-merge.

Format details: `template.md`. Project: Scar.
"""

TEMPLATE = """\
---
# COPY THIS FILE, do not edit the template itself.
# New scars: write to .scars/candidates/<slug>.md with status: candidate.
# A human reviewer promotes via `scar promote` (assigns id + renames).
id: 0                      # assigned at promotion
type: deadend              # deadend = tried+failed | fence = looks wrong, intentional | landmine = touching A breaks B
title: One line, searchable, says the constraint
severity: medium           # low | medium | high | critical
confidence: 0.7            # 0..1, how sure are we this still holds
created: 1970-01-01
# authors = the RUNTIME that DRAFTED it (claude-code, codex, cursor...). Replace the placeholder; never the human reviewer (promoted_by, written by promote).
authors: ["<your-runtime>"]
anchors:
  - path: src/module/      # file or directory this protects
  - pattern: "regex"       # optional: fires when matching code appears in ANY new/edited file
violation: "regex"         # optional: post-edit tripwire, added code matching this on anchored files = the scar was violated
revives_if: "regex"        # optional: for an ARCHIVED scar, what would make the hazard relevant again (reported, never auto-rearmed)
evidence:
  - pr: 123                # at least one receipt: pr, issue, url, commit, incident, or note
  # Prefer pr/issue/url over a bare commit: SHA, feature-branch SHAs orphan on squash-merge.
  - issue: 50
  - url: https://github.com/org/repo/commit/abc1234
expires:
  condition: "what change would make this scar obsolete"
  review_after: 1971-01-01
status: template           # candidate | active | challenged | archived  (template = never parsed)
---

Body: 5-15 lines of prose. What was tried/observed, why it failed or why the
weirdness is intentional, and what a future editor must do instead. Write it
for someone (human or agent) with zero context. Cite the evidence inline.
"""


EXAMPLE_SEED_NAME = "example-first-scar.md"

# A real, lint-clean candidate seeded on FRESH init only (#136 item 3): shows
# the format, the path anchor, and the candidate -> promote lifecycle before
# any real pain accumulates. status: candidate means it never injects and is
# never orphan-checked. It carries NO pattern anchor on purpose: a candidate
# pattern that matches no tracked file draws a lint warning (#404), and the
# seed must not demonstrate a shape lint calls a mistake.
EXAMPLE_SEED = """\
---
type: fence
title: Example scar, this is what recorded negative knowledge looks like
severity: low
confidence: 1.0
authors: ["scar-init"]
anchors:
  - path: .scars/candidates/example-first-scar.md
evidence:
  - note: seeded by `scar init` as a worked example
status: candidate
---

A scar records something a past attempt PROVED: an approach that failed
(deadend), weirdness that is intentional (fence), or a change here that breaks
something there (landmine). Agents get matching scars injected before they
edit anchored code, pain recorded once, never repeated.

This file is a live example of the format. The `path:` anchor points at a file
(this one). A `pattern:` anchor fires when matching code appears in any edit,
and lint warns if it matches nothing. `status: candidate` means it does NOT
inject yet, a human reviews and runs `scar promote example-first-scar.md` to
activate it, which assigns an id and moves it to `.scars/`.

Delete this file whenever you like, it exists only to be read once.
"""


def init_scars(repo_root: Path) -> Path:
    """Create .scars/ layout. Idempotent; never clobbers existing files."""
    scars = Path(repo_root) / ".scars"
    scars.mkdir(exist_ok=True)
    ScarStore(root=Path(repo_root), scars_dir=scars).ensure_candidates_dir()
    for name, content in (("README.md", README), ("template.md", TEMPLATE)):
        f = scars / name
        if not f.exists():
            f.write_text(content, encoding="utf-8")
    return scars


@dataclass
class PreparedPromotion:
    """A promotion that exists only in memory: the candidate it came from, the
    scar to write (id and lifecycle already set) and where it will land."""
    candidate: Path
    scar: Scar
    destination: Path


@dataclass
class PreparedAmendment:
    """An amendment that exists only in memory (#528): the candidate, the
    active scar it changes, that scar's bytes when the diff was built (the
    re-read guard), the text it will become with the stamped note already in
    it (scar 36), and the escaped diff a person is shown."""
    candidate: Path
    target: Path
    target_scar: Scar
    original: str
    new_text: str
    diff: list[str]


class RootRefused(Exception):
    """`--root` cannot answer; the message says why, in one line (#535)."""


@dataclass
class ScarStore:
    root: Path        # repo root
    scars_dir: Path   # root/.scars

    @classmethod
    def discover(cls, start: Path) -> "ScarStore | None":
        cur = Path(start).resolve()
        cur = cur if cur.is_dir() else cur.parent
        for d in [cur, *cur.parents]:
            if (d / ".scars").is_dir():
                return cls(root=d, scars_dir=d / ".scars")
            if (d / ".git").exists():
                return None
        return None

    @staticmethod
    def resolve_root(raw: str | Path) -> Path:
        """The one spelling of a pinned root, and the one validation of it:
        expanded and resolved, so a symlinked root and the folder it points at
        are the same root. A value that names nothing usable (empty, blank,
        an unknown `~user`, a NUL byte) raises RootRefused, because the empty
        string would otherwise resolve to the cwd (#535)."""
        text = str(raw)
        if not text.strip():
            raise RootRefused("--root is empty (it needs a directory that holds .scars/)")
        try:
            return Path(text).expanduser().resolve()
        except (RuntimeError, ValueError, OSError) as exc:
            # RuntimeError: unknown ~user or a symlink loop; ValueError: NUL.
            raise RootRefused(f"--root {text!r} cannot be resolved ({exc})") from exc

    @classmethod
    def pinned(cls, root: str | Path) -> "ScarStore":
        """The store at exactly `<root>/.scars`. Never searches (a parent's
        store is not an answer for a root that has none) and never returns
        None: every way the root cannot answer is a RootRefused naming why,
        including a store directory or scar file that resolves outside it
        (#535)."""
        r = cls.resolve_root(root)
        scars = r / ".scars"
        if not scars.is_dir():
            raise RootRefused(f"no .scars/ directory at {r} "
                              "(--root pins the store and never searches)")
        real = scars.resolve()
        if not real.is_relative_to(r):
            raise RootRefused(f"store directory {scars} resolves to {real}, "
                              f"outside --root {r}")
        for entry in [real / "candidates", *sorted(real.glob("*.md")),
                      *sorted((real / "candidates").glob("*.md"))]:
            try:
                target = entry.resolve()
            except (OSError, RuntimeError) as exc:
                raise RootRefused(f"store entry {entry} cannot be resolved ({exc})") from exc
            if not target.is_relative_to(real):
                raise RootRefused(f"store entry {entry} resolves to {target}, "
                                  f"outside the store {real}")
        return cls(root=r, scars_dir=scars)

    def contain(self, raw: str | Path) -> str | None:
        """`raw` as a posix path relative to the root (`.` for the root), or
        None when it resolves outside it: `..`, a symlink out, or a foreign
        absolute path. A relative `raw` is joined to the root, not the cwd."""
        try:
            rel = (self.root / raw).resolve().relative_to(self.root)
        except (ValueError, OSError, RuntimeError):  # outside, NUL byte, symlink loop
            return None
        return rel.as_posix()

    def _inventory(self) -> tuple[list[Path], bool]:
        """One listing supplies both the scar files and config presence. A
        command hook with no config needs no extra filesystem operation."""
        files = []
        has_config = False
        for f in self.scars_dir.glob("*"):
            if f.name == config.CONFIG_NAME:
                has_config = True
            elif f.match("*.md") and f.name.lower() not in SKIP_NAMES and not f.name.startswith("_"):
                files.append(f)
        return sorted(files), has_config

    def _scar_files(self):
        return self._inventory()[0]

    def rel(self, source: Path) -> str:
        """A scar file's key: repo-relative, always present, so a scar with no
        `id:` is still nameable by every findings producer (#499)."""
        try:
            return str(Path(source).relative_to(self.root))
        except ValueError:
            return str(source)

    def parsed(self) -> list[tuple[Path, Scar]]:
        out = []
        for f in self._scar_files():
            try:
                out.append((f, read_scar(f)))
            except (ParseError, OSError):
                continue
        return out

    def _read_all(self) -> tuple[list[tuple[Path, Scar]], list[tuple[Path, str]]]:
        """Every scar file read once: (parsed, unreadable). A file is
        unreadable when it does not parse, is not valid UTF-8, or cannot be
        opened; the reason is one short line for a message. The one place the
        store decides which files it could not read."""
        scars: list[tuple[Path, Scar]] = []
        unreadable: list[tuple[Path, str]] = []
        for f in self._scar_files():
            try:
                scars.append((f, read_scar(f)))
            except ParseError as exc:
                unreadable.append((f, str(exc)))
            except OSError as exc:
                unreadable.append((f, exc.strerror or type(exc).__name__))
        return scars, unreadable

    def unreadable(self) -> list[tuple[Path, str]]:
        """The scar files this store cannot read, each with the reason:
        unparseable, not valid UTF-8, or not openable. broken() lists the same
        files without the reason (#501)."""
        return self._read_all()[1]

    def seen_receipts(self) -> list[str]:
        """Receipt ids of every scar's promotion act, whatever its status
        (archived and orphaned included), for the checker's `seen` list: an act
        already used must stay refused after its scar retires, so one act
        cannot be replayed for another scar. Sorted and unique, so the checker
        input does not depend on file order. Raises UnreadableScars, naming
        them, when any scar file cannot be read (#439): a file the store cannot
        read has no receipt it can list, and a short list is not safe to hand
        to the checker."""
        scars, unreadable = self._read_all()
        if unreadable:
            raise UnreadableScars(unreadable)
        return sorted({s.promotion_receipt for _f, s in scars if s.promotion_receipt})

    def active(self) -> list[tuple[Path, Scar]]:
        return [(f, s) for f, s in self.parsed() if s.status == "active"]

    def firing(self) -> list[tuple[Path, Scar]]:
        """Scars that still inject: each status whose policy fires (#442).
        Today that is active, plus challenged (disputed but not yet resolved
        by a human: suppressing them would let a mere objection silently
        delete knowledge)."""
        return [(f, s) for f, s in self.parsed() if s.fires]

    def scan(self) -> tuple[list[tuple[Path, Scar]], list[Path]]:
        """One directory pass returning (firing, broken) together (#186).
        The hook hot path needs both; calling firing() then broken() re-reads
        and re-parses every scar file a second time per edit. Deliberately a
        fresh read, not an instance cache, commands that write scars and
        re-read through the same store must never see stale results."""
        firing, broken, _ = self.scan_with_config()
        return firing, broken

    def scan_with_config(self) -> tuple[list[tuple[Path, Scar]], list[Path], bool]:
        """Like scan(), also reporting whether the listing included a config
        file. Only config.load reads its contents, and only if needed."""
        files, has_config = self._inventory()
        firing: list[tuple[Path, Scar]] = []
        broken: list[Path] = []
        for f in files:
            try:
                scar = read_scar(f)
            except (ParseError, OSError):
                # A file the hook cannot open is as dead as one it cannot
                # parse (#501): name it, never drop it without a word.
                broken.append(f)
                continue
            if scar.fires:
                firing.append((f, scar))
            elif scar.blocked:
                # Parsed, but a field a person vouched for is unreadable (#532):
                # not injected, and named with the unparseable files.
                broken.append(f)
        return firing, broken, has_config

    def broken(self) -> list[Path]:
        out = []
        for f in self._scar_files():
            try:
                scar = read_scar(f)
            except (ParseError, OSError):
                out.append(f)
                continue
            if scar.blocked:
                out.append(f)
        return out

    @property
    def candidates_dir(self) -> Path:
        return self.scars_dir / "candidates"

    def ensure_candidates_dir(self) -> Path:
        """The one place candidates/ is created (#370). Idempotent. Also keeps
        an empty .gitkeep so the folder survives the last promotion in git;
        candidates() and lint only look at *.md, so it is never a candidate."""
        cand = self.candidates_dir
        cand.mkdir(exist_ok=True)
        keep = cand / ".gitkeep"
        if not keep.exists():
            keep.write_text("", encoding="utf-8")
        return cand

    def candidates(self) -> list[Path]:
        cand = self.candidates_dir
        return sorted(p for p in cand.glob("*.md")) if cand.is_dir() else []

    def pending_candidates(self) -> list[Path]:
        """Candidates still awaiting review. An archived candidate stays in
        candidates/ (history kept, lint still checks it) but is not pending.
        An unparseable file is kept: it still needs a human."""
        out = []
        for p in self.candidates():
            try:
                status = read_scar(p).status
            except (ParseError, OSError):
                status = "candidate"
            if status != "archived":
                out.append(p)
        return out

    def shadow_candidates(self) -> list[tuple[Path, Scar]]:
        """The pending candidates a hook may MEASURE against (#536): parsed,
        status exactly `candidate` (never an amendment or archived), nothing
        blocking. Lifecycle only: whether a candidate's regexes may RUN is the
        matcher's question (match.runnable_scar), because candidates are local
        files CI never linted (landmine #11). Shaped like `firing()` so the
        same matcher takes it."""
        out = []
        for path in self.candidates():
            try:
                scar = read_scar(path)
            except (ParseError, OSError):
                continue
            if scar.status != "candidate" or scar.blocked_by:
                continue
            out.append((path, scar))
        return out

    def pending_amendments(self) -> list[Path]:
        """The pending candidates that are amendments (status amendment): the
        subset of pending_candidates() a person promotes into an existing scar.
        An unparseable file is never one (it is listed as a candidate)."""
        out = []
        for p in self.pending_candidates():
            try:
                if read_scar(p).is_amendment:
                    out.append(p)
            except (ParseError, OSError):
                continue
        return out

    def archive_candidate(self, candidate: Path, reason: str, date: str,
                          actor: Actor) -> Path:
        """Retire a candidate in place: same file, same name, status archived,
        reason recorded as an evidence note (as transition() does for numbered
        scars). It stays in candidates/ so its history sits next to its
        siblings; the table makes archived terminal, so promote() refuses it."""
        candidate = self.candidate_path(candidate)
        scar = self._parse_candidate_file(candidate)
        _check_transition(scar.status, "archived")
        scar.status = "archived"
        scar.evidence.append(lifecycle_note("archived", date, reason, actor))
        candidate.write_text(scar.to_text(), encoding="utf-8")
        return candidate

    def candidate_path(self, path: Path) -> Path:
        """The one owner of "is this file inside .scars/candidates/" (#394).
        Returns *path* resolved (cwd-relative, dotted and symlinked spellings
        all collapse to one absolute path), or raises ValueError. Every
        lifecycle step that takes a candidate goes through here, so a path
        typed any way gets one answer and the same recorded form."""
        try:
            resolved = Path(path).resolve()
            inside = resolved.is_relative_to(self.candidates_dir.resolve())
        except OSError:
            inside = False
        if not inside:
            raise OutsideCandidates(
                f"{Path(path).name}: not inside {self.candidates_dir.name}/")
        return resolved

    def _parse_candidate_file(self, path: Path) -> Scar:
        path = self.candidate_path(path)
        try:
            return read_scar(path)
        except (ParseError, OSError) as exc:
            raise UnparseableCandidate(f"{path.name}: unreadable ({exc})") from None

    def next_id(self) -> int:
        ids = [scar.id for _, scar in self.active() if scar.id is not None]
        for f in self._scar_files():  # count non-active numbered scars too
            try:
                s = read_scar(f)
                if s.id is not None:
                    ids.append(s.id)
            except (ParseError, OSError):
                continue
        return max(ids, default=0) + 1

    def allocate_ids(self, candidates: list[Path]) -> list[int | None]:
        """The ONE owner of the ids a batch will be handed (#528): next_id()
        and one more per non-amendment candidate, in order; None for an
        amendment, which takes no id. A list, not a mapping, so a repeated
        argument cannot collapse. promote's plan, the signing preflight and
        lint's render-fit all read this instead of predicting `base + i`.
        Raises UnparseableCandidate for a file that cannot be parsed."""
        nxt, out = self.next_id(), []
        for cand in candidates:
            if self._parse_candidate_file(cand).is_amendment:
                out.append(None)
            else:
                out.append(nxt)
                nxt += 1
        return out

    def signing_org(self) -> str | None:
        """The org signing is on for, from the config promote reads. Raises
        config.ConfigError for a config that cannot be read: never "no org"."""
        return config.load(self.scars_dir).org

    def verdict_for(self, candidate: Scar) -> AmendmentVerdict:
        """The verdict on an amendment candidate, the one promote, `scar amend`
        and lint all read, org included (#528). Raises config.ConfigError."""
        return amendment_verdict(
            candidate, [s for _, s in self.amendment_target(candidate.amends)]
            if candidate.amends is not None else [], self.signing_org())

    def amendment_target(self, scar_id: int) -> list[tuple[Path, Scar]]:
        """Every numbered scar carrying `scar_id`: one for a healthy store,
        none when it is missing, several when a duplicate id exists (the
        verdict refuses that). Candidates are never targets."""
        return [(f, s) for f, s in self.parsed() if s.id == scar_id]

    def write_amendment_candidate(self, scar_id: int, date: str) -> Path:
        """The draft of an amendment to active scar *scar_id* (#528): a
        candidate carrying the target's AMENDABLE fields, `amends` and the
        fingerprint they have now. Writes only under candidates/, as an
        exclusive create, and only after every refusal. Raises ValueError."""
        targets = self.amendment_target(scar_id)
        if not targets:
            raise ValueError(f"no scar with id {scar_id}")
        if len(targets) > 1:
            raise ValueError(f"id {scar_id} is carried by several scars; "
                             "fix the duplicate id first")
        _, target = targets[0]
        if not policy(target.status).fires:
            raise ValueError(f"scar {scar_id} is {target.status}; only an active or "
                             "challenged scar can be amended")
        try:
            org = self.signing_org()
        except config.ConfigError as exc:
            raise ValueError(f"cannot tell whether signing is on: {exc}") from None
        if org is not None and (why := unsignable_reason(scar_id, target.status)):
            raise ValueError(why)
        for pending in self.pending_amendments():
            try:
                other = read_scar(pending)
            except (ParseError, OSError):
                continue
            if other.amends == scar_id:
                raise ValueError(f"candidates/{pending.name} already amends scar "
                                 f"{scar_id}; promote or delete it first")
        names, _ = target.unwritable()
        if names:
            # Promoting the draft rewrites this scar, which the writer refuses
            # while a field is unreadable; and a draft built from it would carry
            # a default or an empty value where a field was (#532).
            raise UnreadableValue(
                f"scar {scar_id} cannot be amended: {', '.join(names)} present but "
                "unreadable (empty or malformed). Fix them by hand (scar lint names "
                "each one), then run scar amend again. Nothing was written.")
        draft = Scar(type=target.type, status=AMENDMENT_STATUS, created=date,
                     authors=["<your-runtime>"], amends=scar_id,
                     amends_base=amendable_hash(target))
        for name in AMENDABLE:
            setattr(draft, name, copy.deepcopy(getattr(target, name)))

        # An archived draft stays in candidates/ as history and keeps its name,
        # so a later draft takes the next free one: refusing would block
        # amending the scar with no remedy short of deleting kept history.
        stem = f"amend-{scar_id}-{slugify(target.title)}"
        text = draft.to_text()
        candidates = self.ensure_candidates_dir()
        n = 1
        while True:
            name = f"{stem}.md" if n == 1 else f"{stem}-{n}.md"
            path = self.candidate_path(candidates / name)
            try:
                with open(path, "x", encoding="utf-8") as fh:
                    fh.write(text)
            except FileExistsError:
                n += 1
                continue
            return path

    def prepare_amendment(self, candidate: Path, actor: Actor, date: str) -> PreparedAmendment:
        """Everything promoting an amendment will write, computed and written
        nowhere (#528): the merged scar (AMENDABLE from the candidate, the rest
        from the target), the note that says who did it and from what, and the
        diff. The note is in the same text as the rewrite, or the write gate
        refuses it (scar 36). Name and authors come from a file an agent wrote,
        so they pass note_safe: a stamp-shaped suffix cannot pass for ours."""
        candidate = self.candidate_path(candidate)
        cand = self._parse_candidate_file(candidate)
        targets = self.amendment_target(cand.amends) if cand.amends is not None else []
        if len(targets) != 1:
            raise ValueError(f"{candidate.name}: no single scar to amend")
        target_path = targets[0][0]
        # ONE read of the target: it is parsed from the same bytes the diff, the
        # merge and the re-read guard are made from, so a change landing between
        # two reads cannot make them disagree (a lost update). The verdict is
        # taken on that parse, so an amendable field that moved is refused.
        original = read_scar_text(target_path, keep_newlines=True)
        target = parse_scar_text(_to_lf(original))
        if target.id != cand.amends:
            raise ValueError(f"scar {cand.amends} changed after the diff was built; "
                             "nothing written")
        try:
            verdict = amendment_verdict(cand, [target], self.signing_org())
        except config.ConfigError as exc:
            raise ValueError(f"{candidate.name}: {exc}") from None
        if verdict.errors or verdict.stale:
            raise ValueError(f"{candidate.name}: " + ("; ".join(verdict.errors) or
                             f"scar {cand.amends} changed after the diff was built; "
                             "nothing written"))
        merged = apply_amendment(target, cand)
        authors = note_safe(", ".join(cand.authors)) or "unknown"
        merged.evidence.append(stamp_note(
            f"note: amended {date}: from candidates/{note_safe(candidate.name)}, "
            f"drafted by {authors}", actor))
        new_text = merged.to_text()
        # The diff is the file's own bytes against the bytes that will be
        # written, so a key or comment the rewrite drops, and a line it moves,
        # show up. Never two reserialized texts.
        diff = amendment_diff(original, _as_written(original, new_text),
                              self.rel(target_path))
        return PreparedAmendment(candidate=candidate, target=target_path,
                                 target_scar=target, original=original,
                                 new_text=new_text, diff=diff)

    def commit_amendment(self, prepared: PreparedAmendment) -> Path:
        """Write the amended scar, then remove its candidate. A person may have
        sat at the prompt for minutes: the target is read again and a change
        since the diff was built refuses the write (as resign_one does). A stop
        between the write and the unlink leaves a stale candidate, which lint
        reports and promote refuses."""
        self.ensure_unchanged(prepared)
        write_active_scar(prepared.target, prepared.new_text)
        self.consume_written(prepared.candidate)
        return prepared.target

    def ensure_unchanged(self, prepared: PreparedAmendment) -> None:
        """Raise ValueError when the target's bytes are no longer those the diff
        was built from. A batch asks this of every target before its first write
        (#377); commit_amendment asks it again just before its own."""
        if read_scar_text(prepared.target, keep_newlines=True) != prepared.original:
            raise ValueError(f"scar {prepared.target_scar.id} changed after the diff was "
                             "shown; nothing written")

    def consume_written(self, candidate: Path) -> None:
        """consume_candidate for a candidate whose scar is ALREADY written. A
        failure here is not a failed amendment: the scar changed, only the
        leftover file remains, so it is raised as its own error that says so
        and the caller can report the write as done."""
        try:
            self.consume_candidate(candidate)
        except OSError as exc:
            raise CandidateNotRemoved(candidate, exc) from exc

    def consume_candidate(self, candidate: Path) -> None:
        """The one step that removes a candidate once it has been promoted or
        has amended its scar."""
        candidate.unlink()

    def scars_for_path(self, rel: str) -> list[tuple[Path, Scar]]:
        """History of pain for a repo-relative path, any status. Bidirectional:
        query under an anchor (editing inside a protected dir) OR anchor under
        the query (asking a parent dir for its history)."""
        rel = rel.rstrip("/")
        return [(f, s) for f, s in self.parsed()
                if any(rel.startswith(p.rstrip("/")) or p.rstrip("/").startswith(rel)
                       for p in s.path_anchors)]

    def transition(self, scar_id: int, new_status: str, reason: str, date: str,
                   *, actor: Actor) -> Path:
        """Flip a scar's status in place, appending the reason as an evidence
        note stamped with who did it (#442). The file keeps its name and id: archived/challenged scars stay
        findable (`scar why`); orphaned != deleted, ever."""
        for f, s in self.parsed():
            if s.id == scar_id:
                if s.status == new_status:
                    raise ValueError(f"scar #{scar_id} is already {new_status}")
                try:
                    _check_transition(s.status, new_status)
                except ValueError as exc:
                    raise ValueError(f"scar #{scar_id}: {exc}") from None
                s.status = new_status
                s.evidence.append(lifecycle_note(new_status, date, reason, actor))
                write_active_scar(f, s.to_text())
                return f
        raise ValueError(f"no scar with id {scar_id}")

    def append_evidence_note(self, scar_id: int, note: str, actor: Actor) -> Path:
        """Append *note* as a new evidence entry on a scar, leaving status
        and every other field untouched. Same parse -> append -> reserialize
        mechanism transition() uses for its own note (#296): an existing
        evidence: list gains an entry and keeps the ones it already had, a
        scar with no evidence: block gets one, both via Scar.to_text()'s own
        rendering (nothing here special-cases either shape)."""
        for f, s in self.parsed():
            if s.id == scar_id:
                write_active_scar(f, with_evidence_note(read_scar_text(f), note, actor))
                return f
        raise ValueError(f"no scar with id {scar_id}")

    def check_promotable(self, candidate: Path) -> None:
        """Raise ValueError unless *candidate* may be promoted. Touches
        nothing: no write, no unlink, no id allocated (#377). The CLI runs it
        over a whole batch before promoting any file of it."""
        try:
            current = self._parse_candidate_file(candidate)
        except UnparseableCandidate:
            current = None  # unparseable: lint below reports it as an error
        if current is not None and not current.is_amendment:
            # An amendment is not a move to active: promote consumes it into its
            # target, judged by the verdict below. Everything else must be a
            # candidate, which is also what a CLI without amendments enforces.
            try:
                _check_transition(current.status, "active", via_promote=True)
            except ValueError:
                raise ValueError(
                    f"refusing to promote {candidate.name}: status is "
                    f"{current.status}, only candidate can be promoted") from None
        try:
            findings = lint_text(read_scar_text(candidate))
        except ParseError as exc:
            raise ValueError(f"refusing to promote {candidate.name}: {exc}") from None
        except OSError as exc:  # #501: an unopenable candidate is a refusal, not a traceback
            raise ValueError(f"refusing to promote {candidate.name}: cannot read the file: "
                             f"{exc.strerror or type(exc).__name__}") from None
        errors = [f for f in findings if f.level == "error"]
        if errors:
            raise ValueError(f"refusing to promote, lint errors: {'; '.join(f.message for f in errors)}")
        if current is not None and current.is_amendment and current.amends is not None:
            try:
                verdict = self.verdict_for(current)
            except config.ConfigError as exc:
                raise ValueError(f"refusing to promote {candidate.name}: {exc}") from None
            if verdict.errors:
                raise ValueError(f"refusing to promote {candidate.name}: "
                                 f"{'; '.join(verdict.errors)}")
            if verdict.stale:
                raise ValueError(
                    f"refusing to promote {candidate.name}: scar {current.amends} changed "
                    "since the amendment was drafted; delete it and run "
                    f"scar amend {current.amends}")

    def _destination(self, candidate: Path, scar: Scar, scar_id: int) -> Path:
        """Where promoting *candidate* as *scar_id* will land. Raises if that
        name is taken (#352: never clobber an existing active scar)."""
        slug = active_slug(candidate.stem, scar.type)
        new_path = self.scars_dir / f"{scar_id:04d}-{slug}.{scar.type}.md"
        if new_path.exists():
            raise ValueError(
                f"refusing to promote {candidate.name}, active file already "
                f"exists: {new_path.name}")
        return new_path

    def plan_promotions(self, candidates: list[Path]) -> tuple[list[Path], list[str]]:
        """Destinations for a batch, in order, computed with the ids promote
        will hand out (allocate_ids) and without writing anything.
        Returns (destinations, errors); a non-empty errors list means the
        batch must not run. Callers validate each file with check_promotable
        first. Ids in a batch are distinct, so only an existing file can collide."""
        dests: list[Path] = []
        errors: list[str] = []
        try:
            ids = self.allocate_ids(candidates)
        except UnparseableCandidate as exc:
            return dests, [str(exc)]
        for cand, scar_id in zip(candidates, ids):
            if scar_id is None:
                continue  # an amendment has no destination of its own
            try:
                dest = self._destination(cand, self._parse_candidate_file(cand), scar_id)
            except ValueError as exc:
                errors.append(str(exc))
                continue
            dests.append(dest)
        return dests, errors

    def prepare_promotion(self, candidate: Path, reviewer: str,
                          reviewer_source: str | None = None,
                          scar_id: int | None = None) -> "PreparedPromotion":
        """Everything promote will write, computed and written nowhere: no
        file, no unlink, no id used up (#392). A signing step can sit between
        this and commit_promotion without a half-promoted state to undo."""
        # #377: gate on the lifecycle table BEFORE anything is allocated or
        # written, so a refusal changes no file and burns no id.
        self.check_promotable(candidate)
        candidate = self.candidate_path(candidate)
        if scar_id is None:
            scar_id = self.allocate_ids([candidate])[0]
        if scar_id is None:
            amends = self._parse_candidate_file(candidate).amends
            raise ValueError(f"{candidate.name} amends scar {amends}; "
                             "it is promoted as an amendment")
        text = read_scar_text(candidate)
        scar = self.as_promoted(candidate, parse_scar_text(text), scar_id)
        scar.status = "active"
        # #287: the reviewer is who VOUCHED, its own key. Never appended to
        # authors (that was #182's dedup, which an agent could turn into a
        # silent no-op by pre-seeding the reviewer's handle), and always
        # OVERWRITTEN: a candidate cannot have been promoted, so whatever it
        # carried here was a claim nobody made. Empty reviewer stays empty
        # rather than guessing.
        scar.promoted_by = reviewer or ""
        # #295: reviewer_source ("explicit" | "git-config") records whether
        # the CLI got the name from --reviewer or from git config user.name.
        # Only meaningful next to an actual reviewer, and always overwritten
        # like promoted_by itself: whatever the candidate carried here was
        # never a real vouch either.
        scar.promoted_by_source = reviewer_source if reviewer else None
        # Like promoted_by, cleared: a candidate cannot have been signed, so an
        # act or receipt it carries is a claim nobody made (an agent can write
        # one). Only the signing step sets them, on the prepared scar.
        scar.promotion_act = ""
        scar.promotion_receipt = ""
        return PreparedPromotion(
            candidate=candidate, scar=scar,
            destination=self._destination(candidate, scar, scar.id))

    def as_promoted(self, candidate: Path, scar: Scar, scar_id: int) -> Scar:
        """`scar` with the two record fields promotion decides: the id it is
        given (from allocate_ids) and promoted_from. The one place they are set, so lint can measure
        the record a candidate will sign without promoting it (#419).
        promoted_from is always overwritten, like promoted_by: only promote
        knows the real source. `candidate` must be resolved and inside
        candidates/, so this is the same string however the path was typed."""
        scar.id = scar_id
        scar.promoted_from = candidate.relative_to(
            self.scars_dir.resolve()).as_posix()
        return scar

    def commit_promotion(self, prepared: "PreparedPromotion") -> Path:
        """Write the prepared scar, then remove its candidate. The write is an
        exclusive create: a file that appeared since prepare_promotion is never
        overwritten (#352), and a refusal leaves the candidate in place."""
        try:
            with open(prepared.destination, "x", encoding="utf-8") as fh:
                fh.write(prepared.scar.to_text())
        except FileExistsError:
            raise ValueError(
                f"refusing to promote {prepared.candidate.name}, active file already "
                f"exists: {prepared.destination.name}") from None
        self.consume_candidate(prepared.candidate)
        return prepared.destination

    def promote(self, candidate: Path, reviewer: str,
                reviewer_source: str | None = None) -> Path:
        return self.commit_promotion(
            self.prepare_promotion(candidate, reviewer, reviewer_source))
