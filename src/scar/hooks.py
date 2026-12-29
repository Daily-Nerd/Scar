"""Agent hook handlers: harness payload on stdin, hook JSON on stdout.

One library code path replaces three standalone scripts (which drifted within
two days of birth, gate 0.4 findings). Contract per handler: silent no-op on
any problem; a hook must NEVER fail or delay the user's action.

State (drafter markers, firing log, per-repo fp-log) lives in the directory
owned by scar.state (overridable via SCAR_STATE_DIR for tests).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import clock, config, firing_log
from .atomic import atomic_write_text
from .disposition import (COMMAND, EDIT, Assignment, assign_arm, dispose, render_inputs,
                          row_fields, visible_matches)
from .firing_log import (append_candidate_activity, append_record, read_firing_log_records,
                         read_state_lines)
from .match import (ORIGIN_SOURCE, MatchCensus, ScarMatch, armed_scar_ids, find_violations,
                    rank_and_census_for_edit, violation_origins)
from .render import injection_context
from .state import state_dir
from .store import ScarStore

REVERT_RE = re.compile(
    r"revert(ing|ed)?\b|roll(ing|ed)? back|undo(ing)? (the|that|my)|"
    r"abandon(ing|ed)? (the|this|that|this approach)|scrap(ping)? (the|this|that)|"
    r"back to the (original|previous)", re.IGNORECASE)
USER_NEG_RE = re.compile(
    r"didn'?t work|doesn'?t work|still (broken|failing|not working)|"
    r"that broke|go back|revert|undo that|no funciona|sigue (roto|fallando)|"
    r"volv[ée] al?", re.IGNORECASE)


# The key precheck stamps to say "a posttool verdict is expected for this
# edit, and the writer of this row was capable of producing one" (#277).
#
# `armed_ids` alone is NOT sufficient and this is the trap the first cut of
# #277 fell into: armed_ids says a verdict was OWED, not that the running
# version could RESOLVE it. Every row written before the verdict mechanism
# existed carries armed_ids and can never be resolved, so treating those as
# unresolved makes an install show a broken-install warning the moment it
# upgrades. Rows without this key are UNPLACEABLE, exactly as rows without
# armed_ids are (#266).
VERDICT_EXPECTED_KEY = "verdict_expected"

# Context pressure at firing time (#279). RECORDING ONLY: nothing reads this
# to make a decision, and the pre-registered analysis that will read it is
# #282, deliberately gated on a real distribution existing first.
#
# The unit is BYTES OF THE HOST'S TRANSCRIPT FILE, not tokens. It is a proxy
# for "how much conversation was already in play", and it is the only such
# signal any supported host actually hands us. Naming it in bytes keeps a
# consumer from reading it as a token count.
#
# The key is OMITTED when the host supplies nothing. Not zero, which would
# claim the context was empty, and not null, which a careless consumer
# coerces to zero anyway. Absent means the host did not say, the same
# convention as armed_ids (#266) and block_capable (#278).
CONTEXT_BYTES_KEY = "context_bytes"


def _context_bytes(payload: dict) -> int | None:
    """Size of the host's transcript file, or None when it cannot be known.

    Never raises: this runs on the injection hot path, where a stat failure
    must degrade to "unknown" rather than cost the user an edit (#91).
    """
    try:
        path = payload.get("transcript_path")
        if not isinstance(path, str) or not path:
            return None
        return os.stat(path).st_size
    except Exception:
        return None


# Which per-call keys the writer looked for and the host did not supply
# (#310). ALWAYS written, `[]` when nothing is absent. `edit_id` and
# `context_bytes` are omitted rather than nulled when unknown, and before this
# key an omitted one meant three different things: the host had nothing to
# give, the adapter never asked, or the row predates the field. Now a key
# listed here is a host fact, and a row without this key predates it (the
# #266 convention). Order is fixed so equal declarations compare equal.
ABSENT_KEYS_KEY = "absent_keys"

# Which conversation a call belongs to (#547), as a hash. The host's raw id
# (Claude Code and Codex `session_id`, Windsurf `trajectory_id`) is never
# written: it names a transcript on the user's machine. The prefix is fixed and
# public and there is no secret salt, on purpose (owner ruling 2026-12-19): the
# key is a join column, not a secret, and anyone holding the raw id can
# recompute it. `runtime` is in the preimage so a Claude id and a Codex id that
# happen to collide never fuse into one session; both Codex channels (#250) use
# the same runtime and so agree. A new preimage needs a new prefix, never a
# silent edit of this one.
SESSION_KEY_KEY = "session_key"
SESSION_KEY_DOMAIN = b"scar-session-v1\0"

# The runtime names. ONE definition per host, used both as the row's `runtime`
# and as the runtime in the session key's preimage, so the two cannot drift
# (`codex.RUNTIME` and `cascade.RUNTIME` are the other two).
CLAUDE_CODE_RUNTIME = "claude-code"

# Where a call with no session key files its per-session state (Windsurf's
# block-once memory, the stop drafter's once-per-session marker). Id-less calls
# share one bucket, as they always did. It is a constant, never the raw id and
# never the hash of a placeholder, and it is not 64 hex, so it can never equal a
# real key.
NO_SESSION_BUCKET = "no-session"


# The format of per-session NAMES that are not log rows: the stop drafter's
# marker (`drafted-s1-<bucket>`) and Windsurf's block-once keys
# (`s1:<bucket>|<scar id>|<target>`). A name carries its version so a sweep can
# tell what it may remove: only what has NO version, which is everything
# <= 0.41 wrote, filed under the raw id. A name with ANY version, including one
# a newer scar writes, is not the sweep's to touch (a plugin install and a
# global install can share one state dir at different versions). One residual:
# a legacy raw id that itself starts with `s<digits>-` or `s<digits>:` reads as
# versioned and survives; the hosts' ids are UUID-like, not that.
SESSION_FORMAT = "s1"


def has_format_version(name: str, sep: str) -> bool:
    """True when `name` starts with a format version (`s1`, `s2`, ...) followed
    by `sep`, whatever the version: the caller must leave it alone."""
    return re.match(rf"s[0-9]+{re.escape(sep)}", name) is not None


# What a migration records instead of an exception's text. `str(exc)` of a
# filesystem error carries the full path, and the path of a legacy file is the
# raw session id the migration exists to remove.
MIGRATION_FAILURE_MESSAGE = "legacy session id cleanup failed (details withheld)"


def hash_session_key(runtime: str, raw: object) -> str | None:
    """sha256 of the domain, the runtime and the host's raw id, as 64 hex, or
    None when the host gave no usable id. Only a non-empty `str` is an id: an
    empty string hashes like any other and would put every id-less call in one
    session, so it is absence, not a value. Never raises (hot path, #91)."""
    if not isinstance(raw, str) or not raw:
        return None
    # "surrogatepass" so a lone surrogate in a JSON string hashes instead of
    # raising: nothing here can throw, so nothing here needs a catch-all.
    return hashlib.sha256(SESSION_KEY_DOMAIN + runtime.encode("utf-8")
                          + b"\0" + raw.encode("utf-8", "surrogatepass")
                          ).hexdigest()


@dataclass(frozen=True)
class CallSignals:
    """What the host told us about ONE call: its correlation id, the size of
    its transcript and a hash of its session id. Every firing-row writer
    requires one (#310).

    The requirement is the point. These used to be optional writer kwargs
    defaulting to "absent", so the Windsurf adapter never passed them and the
    shared command path never passed `context_bytes`, and both wrote rows
    indistinguishable from a host that had nothing to give. A writer that
    cannot be called without a declaration cannot forget one.

    Build it from a payload with `from_payload`, or use `NO_CALL_SIGNALS` for a
    host whose payload carries neither; that choice is then visible at the
    call site and on the row, instead of being the silent default.
    """

    edit_id: str | None
    context_bytes: int | None
    session_key: str | None

    # What a hook that must reject a wrong-typed session id at the payload
    # boundary names in its `needs` (the stop drafter). It reads no value.
    NEEDS = frozenset({"session_id"})

    def bucket(self) -> str:
        """The name this call's per-session state is filed under: the key, or
        `NO_SESSION_BUCKET`. The ONLY way a hook gets a session identity for
        a file name or a state key, so the raw id has no other route to disk."""
        return self.session_key or NO_SESSION_BUCKET

    @classmethod
    def from_payload(cls, payload: dict, runtime: str, *, with_context: bool = True) -> "CallSignals":
        """Claude Code and Codex: `tool_use_id` is per call, `transcript_path`
        is the host's transcript, `session_id` is the conversation. `runtime`
        has no default: it is part of the session key's preimage, and a caller
        that forgets it would silently hash into the wrong namespace. Consumers
        of the ids alone can skip the transcript stat with with_context=False. Never
        raises (hot path, #91)."""
        edit_id = payload.get("tool_use_id")
        return cls(edit_id=edit_id if isinstance(edit_id, str) and edit_id else None,
                   context_bytes=_context_bytes(payload) if with_context else None,
                   session_key=hash_session_key(runtime, payload.get("session_id")))

    @classmethod
    def from_cascade(cls, payload: dict, runtime: str) -> "CallSignals":
        """Windsurf: no per-call id and no transcript (see cascade.py), only
        `trajectory_id` for the conversation. An id-less call has no key and
        files its state under `NO_SESSION_BUCKET`; it never gets a placeholder
        that looks like a session. Never raises (hot path, #91)."""
        return cls(edit_id=None, context_bytes=None,
                   session_key=hash_session_key(runtime, payload.get("trajectory_id")))

    def absent(self, *, with_context: bool = True) -> list[str]:
        """The keys this call could not fill, in a fixed order (`edit_id`,
        `context_bytes`, `session_key`). A verdict row records no context size
        at all, so it never declares that one."""
        out = [] if self.edit_id else ["edit_id"]
        if with_context and self.context_bytes is None:
            out.append(CONTEXT_BYTES_KEY)
        if self.session_key is None:
            out.append(SESSION_KEY_KEY)
        return out


# A host that supplies no per-call id and no transcript path. Named, not
# defaulted, so using it is a decision someone made and a reviewer can see.
NO_CALL_SIGNALS = CallSignals(edit_id=None, context_bytes=None, session_key=None)


def repo_key(repo: Path) -> str:
    """Stable per-repo id for state-dir filenames: sha1 of the resolved repo
    path. draft-check keys its markers with this too (draftcheck.marker_key
    delegates here), so one repo has one key across every per-repo state
    file. The firing log needs no key: it is one shared file with a `repo`
    field per row. Never raises: an unresolvable path hashes as given."""
    try:
        text = str(Path(repo).resolve())
    except Exception:
        text = str(repo)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def fp_log_path(store: ScarStore) -> Path:
    """The false-positive log for this repo (#341): one file per repo in the
    state dir, ``<state dir>/fp-log-<repo_key>.txt``. A flat name rather than
    a subdirectory because both writers already ensure the state dir exists
    before prompting, so an agent's plain append always lands; a subdirectory
    would need creating first. THE one place this path is built: the drafter
    prompt, the draft-check prompt and ``scar gc`` all call this. Pure
    computation, creates nothing."""
    return state_dir() / f"fp-log-{repo_key(store.root)}.txt"


def firing_log_path() -> Path:
    """Path to the firing-observability log (#106), same state dir/override
    (SCAR_STATE_DIR) as the drafter markers, so there is one knob for all
    hook state, not two."""
    return state_dir() / "firing-log.jsonl"


HOOK_FAILURE_MESSAGE_MAX = 300
# Simple size cap, not a retention policy (#420): past this, the oldest half is
# dropped. 64 KiB holds a few hundred rows, far more than doctor shows.
HOOK_FAILURE_LOG_MAX_BYTES = 64 * 1024
# Innermost frames kept per row (#503). Enough to see the call path into the
# raising line, small enough that a few hundred rows stay under the cap.
HOOK_FAILURE_FRAMES_MAX = 5


def _frame_path(filename: str) -> str:
    """Package-relative path for a frame, so a row never carries a home dir
    (#503). Inside this package: `scar/cascade.py`. Anywhere else (stdlib,
    site-packages, tests): the last two path parts."""
    pkg = Path(__file__).resolve().parent
    try:
        return (Path("scar") / Path(filename).resolve().relative_to(pkg)).as_posix()
    except Exception:
        return "/".join(Path(filename).parts[-2:])


def _failure_frames(exc: BaseException) -> dict:
    """The where-it-came-from fields of a failure row (#503): `where` is the
    innermost frame as `file:line in func`, `frames` the last few frames
    outermost first. Empty dict for an exception with no traceback (never
    raised): the keys are then ABSENT, not empty, because an absent key means
    "no frame known" and an empty list would read as data. Source text is
    deliberately not stored (scar 28: excerpts can carry secrets)."""
    frames = traceback.extract_tb(exc.__traceback__)[-HOOK_FAILURE_FRAMES_MAX:]
    if not frames:
        return {}
    out = [{"file": _frame_path(f.filename), "line": f.lineno, "func": f.name}
           for f in frames]
    last = out[-1]
    return {"where": f"{last['file']}:{last['line']} in {last['func']}",
            "frames": out}


def _scar_version() -> str | None:
    try:
        from importlib.metadata import version
        return version("scar-cli")
    except Exception:
        return None


def _append_capped_row(path: Path, row: dict) -> None:
    """Append one JSON line to a machine-local hook log, halving the file when
    it passes the cap. THE one append for the hook-failure and the
    malformed-payload logs, so their guard cannot diverge (#514). Never
    raises: an unwritable or undecodable log drops the row, which must never
    become a new way to break a hook or to count as an internal failure."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
        if path.stat().st_size > HOOK_FAILURE_LOG_MAX_BYTES:
            lines = [ln.decode("utf-8", "replace") for ln in read_state_lines(path)]
            atomic_write_text(path, "\n".join(lines[len(lines) // 2:]) + "\n")
    except Exception:
        pass


def _read_log_rows(path: Path) -> list[dict]:
    """Rows of a machine-local hook log, oldest first. Blanket per line
    (scar 12): a reader that escapes on one bad row, or one undecodable byte,
    would hide every row after it. The log is read as byte lines by the one
    state-log reader and each line is decoded on its own with replacement
    (this log's own policy: a damaged line keeps its readable part).
    Non-object lines are skipped."""
    try:
        lines = read_state_lines(path)
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line.decode("utf-8", "replace"))
        except Exception:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def hook_failures_path() -> Path:
    """Where internal hook failures are recorded (#420): same state dir and
    SCAR_STATE_DIR override as every other piece of hook state."""
    return state_dir() / "hook-failures.jsonl"


def record_hook_failure(hook: str, exc: BaseException,
                        repo: Path | str | None = None, *,
                        message: str | None = None) -> None:
    """THE one place an internal hook failure is recorded (#420).

    Hooks fail open: an unexpected error exits 0 so the user's edit or commit
    is never blocked. That is right, but discarding the error too made a hook
    that crashes on every run look identical to a hook with nothing to say.
    Every fail-open handler calls this before it returns 0; exit codes do not
    change. Appends one JSON line: local timestamp, hook name, exception type,
    truncated message, repo (the working directory when the caller has none).
    `message` replaces `str(exc)` for a failure whose text may carry data the
    log must not hold (a path that is a raw session id); the type is still
    recorded.

    NEVER raises. An unwritable state dir drops the failure, which is today's
    behaviour, never a new way to break the hook. The blanket catch below is
    the one place in the package where swallowing is the whole point: this
    function runs inside handlers that are already handling a failure."""
    try:
        if message is None:
            try:
                message = str(exc)
            except Exception:
                message = "<unprintable exception>"
        row = {"ts": clock.now(), "hook": hook, "exc_type": type(exc).__name__,
               "message": message[:HOOK_FAILURE_MESSAGE_MAX],
               "repo": str(repo) if repo is not None else os.getcwd()}
        # Where it came from (#503); older rows lack these keys.
        row.update(_failure_frames(exc))
        version = _scar_version()
        if version:
            row["scar_version"] = version
        _append_capped_row(hook_failures_path(), row)
    except Exception:
        pass


def run_fail_open(hook: str, entry) -> int:
    """THE one place a hook entrypoint fails open (#428, #445).

    Every hook the CLI exposes (`scar hook <kind>`, `scar cascade-hook`) runs
    through here, so the guarantee is not a thing each new entrypoint has to
    remember to copy. Handlers do not catch for themselves (a test pins
    that), so payload parsing, event lookup, store discovery and state
    writes are covered too. Only exceptions are converted: the
    entrypoint's own return value, including a real block exit code, passes
    through, and KeyboardInterrupt/SystemExit are not Exception subclasses."""
    try:
        return entry()
    except Exception as exc:
        record_hook_failure(hook, exc)
        return 0


def _read_hook_failures() -> list[dict]:
    """Recorded failures, oldest first."""
    return [r for r in _read_log_rows(hook_failures_path())
            if isinstance(r.get("hook"), str)
            and isinstance(r.get("exc_type"), str)]


def hook_failure_summary() -> list[str]:
    """One line per hook that has recorded failures: count, last time, last
    exception type and message. Empty when nothing was recorded."""
    by_hook: dict[str, list[dict]] = {}
    for row in _read_hook_failures():
        by_hook.setdefault(row["hook"], []).append(row)
    lines = []
    for hook, rows in sorted(by_hook.items()):
        last = rows[-1]
        ts = last.get("ts", "?")
        age = clock.age_in_days(ts)
        when = f"{age} day(s) ago, {ts}" if age is not None else ts
        where = last.get("where")
        # Rows from before #503 have no `where`: render nothing extra.
        at = f" (at {where})" if isinstance(where, str) and where else ""
        lines.append(f"{hook}: {len(rows)} internal failure(s), last "
                     f"{when} {last['exc_type']}: "
                     f"{last.get('message', '')}{at}")
    return lines


def malformed_payload_summary() -> list[str]:
    """One line per hook that has rejected payloads (#514): count, last time,
    last field and type. Separate from internal failures on purpose: a host
    sending an odd value is not a defect in a Scar hook. Empty when none."""
    by_hook: dict[str, list[dict]] = {}
    for row in _read_log_rows(malformed_payloads_path()):
        if (isinstance(row.get("hook"), str) and isinstance(row.get("field"), str)
                and isinstance(row.get("got"), str)):
            by_hook.setdefault(row["hook"], []).append(row)
    lines = []
    for hook, rows in sorted(by_hook.items()):
        last = rows[-1]
        ts = last.get("ts", "?")
        age = clock.age_in_days(ts) if isinstance(ts, str) else None
        when = f"{age} day(s) ago, {ts}" if age is not None else str(ts)
        lines.append(f"{hook}: {len(rows)} malformed payload(s) ignored, last "
                     f"{when}: field {last['field']} arrived as {last['got']}")
    return lines


COOLDOWN_SECONDS = 4 * 3600  # fixed constant, deliberately not a config knob


def _recently_fired(repo: str, target: str) -> set[int]:
    """Scar ids shown FULL-BODY for this repo+target within the cooldown.
    One-liner (demoted) showings don't count, a later content-signal match
    still deserves the full body. Best-effort: any failure returns empty set
    (module contract: never fail or delay the edit)."""
    # 200-line tail cap is LINE-COUNT-based, not time-based: on a busy log
    # a recent full-body showing can scroll out past 200 lines before the
    # cooldown window elapses, so the scar re-renders full body early.
    # Under-collapsing fails safe (over-inform), so this is not fixed.
    # Line shape is the shared reader's problem (landmine #12); FIELD shape
    # is still ours, so the per-record blanket guard below stays.
    cutoff = time.time() - COOLDOWN_SECONDS
    recent: set[int] = set()
    for rec in read_firing_log_records(firing_log_path(), tail=200):
        try:
            if rec.get("repo") != repo or rec.get("target") != target:
                continue
            ts = time.mktime(time.strptime(rec["ts"], "%Y-%m-%dT%H:%M:%S"))
            if ts >= cutoff:
                recent.update(set(rec.get("scar_ids", []))
                              - set(rec.get("demoted_ids", [])))
        except Exception:
            continue
    return recent


_TTY_HINT = ("scar hook expects a hook payload on stdin (it is run by the "
             "agent harness, not by hand). Try: echo '{}' | scar hook <kind>")


@dataclass(frozen=True)
class PayloadShape:
    """The field types our code needs from one host's hook payload.

    A field is "wrong" only when it is present, not null, and not the listed
    type. Absent and null are the host's way of saying "none" and every
    handler already treats them that way. `argv_fields` accept either text or
    a list of text (a shell tool's argv). Command anchors see the space-joined
    string. Argument-aware code can still use the validated words. These
    are the types our code needs, not a claim about each host's
    published schema."""
    strings: tuple[str, ...]
    nested: str
    nested_strings: tuple[str, ...]
    argv_fields: tuple[str, ...] = ()


# Claude Code and Codex hand over the same envelope (`tool_input`, `cwd`,
# `session_id`, `transcript_path`), so they share one shape. Codex's shell
# tool commonly sends `command` as an argv list; the old path str()'d it, so
# it is accepted and joined with spaces, which keeps every token (including
# the `-lc` script) matchable by a command anchor.
TOOL_INPUT_SHAPE = PayloadShape(
    strings=("cwd", "session_id", "transcript_path"),
    nested="tool_input",
    nested_strings=("file_path", "notebook_path"),
    argv_fields=("command",))

# A private key that cannot come from JSON. Joining argv for command-anchor
# matching loses the difference between a path and part of a search term.
_ARGV = object()

# Windsurf/Cascade names the same things differently. `trajectory_id` is not
# listed: it is only ever passed through str().
CASCADE_SHAPE = PayloadShape(
    strings=("agent_action_name",),
    nested="tool_info",
    nested_strings=("file_path", "command_line", "cwd"))


def malformed_payloads_path() -> Path:
    """Where payloads rejected at the boundary are recorded (#514): same state
    dir as every other piece of hook state, and a file of its own so a host
    that sends an odd value never inflates the internal-failure count."""
    return state_dir() / "malformed-payloads.jsonl"


def record_malformed_payload(hook: str, field: str, got: str) -> None:
    """One line per malformed field: when, which hook, which field, which
    type arrived. Never the value (it can hold a path or command). Never
    raises."""
    _append_capped_row(malformed_payloads_path(),
                       {"ts": clock.now(), "hook": hook, "field": field,
                        "got": got})


def _type_name(value: object) -> str:
    return type(value).__name__


def validate_payload(payload: object, shape: PayloadShape, hook: str,
                     needs: frozenset[str] | None = None) -> dict | None:
    """THE boundary check for a hook payload (#514).

    `needs` names the fields this hook acts on (`cwd`, `tool_input.file_path`).
    A wrong-typed needed field, or a payload that is not an object at all,
    means 'not an event we act on': None. A wrong-typed field the hook does
    not need is dropped (reads as absent) so telemetry noise never costs the
    event. Every wrong-typed field is recorded either way. None for `needs`
    means every field in the shape is needed."""
    if not isinstance(payload, dict):
        record_malformed_payload(hook, "<payload>", _type_name(payload))
        return None
    nested_prefix = shape.nested + "."

    def needed(field: str) -> bool:
        return needs is None or field in needs

    out = dict(payload)
    for name in shape.strings:
        value = payload.get(name)
        if value is not None and not isinstance(value, str):
            record_malformed_payload(hook, name, _type_name(value))
            if needed(name):
                return None
            out.pop(name)
    inner = payload.get(shape.nested)
    if inner is None:
        inner = {}
    elif not isinstance(inner, dict):
        record_malformed_payload(hook, shape.nested, _type_name(inner))
        if needs is None or any(n.startswith(nested_prefix) for n in needs):
            return None
        inner = {}
    inner = dict(inner)
    for name in shape.nested_strings + shape.argv_fields:
        value = inner.get(name)
        if value is None:
            continue
        if name in shape.argv_fields and isinstance(value, list) \
                and all(isinstance(x, str) for x in value):
            inner[_ARGV, name] = tuple(value)
            inner[name] = " ".join(value)
            continue
        if not isinstance(value, str):
            record_malformed_payload(
                hook, nested_prefix + name, _type_name(value))
            if needed(nested_prefix + name):
                return None
            inner.pop(name)
    out[shape.nested] = inner
    return out


def _read_payload(hint: str = _TTY_HINT):
    """Raw hook payload from stdin: whatever JSON arrived, or None for 'tty,
    hint printed, do nothing'. Handlers do not call this directly; they go
    through `read_payload`, which validates it (#514)."""
    if sys.stdin.isatty():
        # interactive invocation: never hang waiting for a payload that
        # only a hook harness would pipe in, and never mix the human hint
        # with machine JSON (both found live)
        print(hint)
        return None
    try:
        return json.load(sys.stdin)
    except (json.JSONDecodeError, OSError, ValueError):
        return {}


def read_payload(hook: str, shape: PayloadShape = TOOL_INPUT_SHAPE,
                 hint: str | None = None,
                 needs: frozenset[str] | None = None) -> dict | None:
    """THE entry for every hook payload (#514): read, then validate against
    `shape`. None means 'not an event we act on' (tty, or a payload whose
    needed fields are wrong-typed). `needs` is what this hook acts on."""
    raw = _read_payload() if hint is None else _read_payload(hint)
    if raw is None:
        return None
    return validate_payload(raw, shape, hook, needs)


def _extract_edit_content(tool_input: dict) -> str:
    """Best-effort join of all edit content in a tool_input payload.

    Covers Write/Edit (top-level `content`/`new_string`/`new_source`) AND
    MultiEdit, whose payload carries no top-level `new_string` at all, it
    sends `edits: [{old_string, new_string}, ...]` instead. Reading only the
    top-level keys meant MultiEdit content was always empty, so injections
    and violations silently never fired for it. Blanket-tolerant: a
    malformed `edits` (not a list, or elements that aren't dicts) is skipped
    rather than raised, this helper must never fail the caller (module
    contract: a hook must NEVER fail or delay the user's action)."""
    parts = [str(tool_input.get(k, ""))
             for k in ("content", "new_string", "new_source")]
    edits = tool_input.get("edits")
    if isinstance(edits, list):
        for e in edits:
            if isinstance(e, dict):
                parts.append(str(e.get("new_string", "")))
    return " ".join(parts)


def _origin_texts(tool_input: dict, tool_name: str) -> tuple[str | None, str | None]:
    """Only supplied fields contribute to an exact match. The ranking
    buffer includes spaces for absent fields, which a regex can consume."""
    if tool_name in ("MultiEdit", "pre_write_code"):
        edits = tool_input.get("edits")
        if isinstance(edits, list) and edits:
            def joined(key: str) -> str | None:
                if all(isinstance(e, dict) and isinstance(e.get(key), str) for e in edits):
                    return " ".join(e[key] for e in edits)
                return None  # a missing old_string makes the prior incomplete

            return joined("new_string"), joined("old_string") if tool_name == "MultiEdit" else None
        if tool_name == "MultiEdit":
            return None, None
    field = {"Write": "content", "Edit": "new_string", "NotebookEdit": "new_source"}.get(tool_name)
    if not field:
        # Some hosts provide only the payload. Without the tool name we
        # cannot claim a prior, even when one written field is unambiguous.
        fields = [k for k in ("content", "new_string", "new_source") if k in tool_input]
        if len(fields) != 1:
            return None, None
        field = fields[0]
    written = tool_input.get(field)
    old_text = tool_input.get("old_string") if tool_name == "Edit" else None
    return (written if isinstance(written, str) else None,
            old_text if isinstance(old_text, str) else None)


def _edit_origins(store: ScarStore, firing: list, rel_path: str, hits: list,
                  edit: dict | str, tool_name: str, *,
                  new_file: bool = False) -> dict[str, str]:
    """One dispatch for the three hosts. A failure here must never lose the
    firing or change what the host sees. The failure text could contain code."""
    try:
        ids = {s.id for s in hits if s.violation and s.id is not None}
        if not ids:
            return {}
        written, old_text = _origin_texts(edit, tool_name) if isinstance(edit, dict) else (edit, None)
        if written is None:
            return {}
        source = ORIGIN_SOURCE.get(tool_name)
        prior: Path | str | None = None
        if source == "disk":
            prior = "" if new_file else store.root / rel_path
        elif source == "old_string":
            prior = old_text
        # Two files can share an id. A rule outside the top-k must not
        # borrow the identity of a selected one, shown or held out (#561).
        selected = [(path, s) for path, s in firing if any(s is hit for hit in hits)]
        return violation_origins(selected, store.root, rel_path, written, prior, ids)
    except Exception as exc:
        record_hook_failure("violation-origin", exc, store.root,
                            message="could not classify an edit")
        return {}


def _emit(event: str, context: str) -> None:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": event, "additionalContext": context}}))


def _zero_hit_logging() -> bool:
    """Opt-in: log precheck passes that matched nothing (#217).

    Off by default because it is one log line per edit on the hot path, plus
    gc pressure on the state dir. Turning it on buys the retrieval
    DENOMINATOR, 'edits the hook saw', without which the retrieval number
    can only ever be a floor.
    """
    return os.environ.get("SCAR_LOG_ZERO_HITS", "").strip() not in ("", "0")


def _matched_by_of(matches: list) -> dict[str, list[str]]:
    """Per-scar anchor kinds for `_log_firing(matched_by=...)`, from the ranked
    ScarMatch objects the caller already holds. Scars with no recorded kind
    are skipped so the logged keys can never claim a match that is not there."""
    return {str(m.scar.id): list(m.matched_by) for m in matches
            if m.matched_by}


def _log_firing(store: ScarStore, target: str, hits: list,
                demoted_ids: list | None = None,
                runtime: str = CLAUDE_CODE_RUNTIME,
                demotion_reasons: dict | None = None,
                *,
                signals: CallSignals,
                block_capable: bool = False,
                matched: MatchCensus | None = None,
                anchor_kind: str | None = None,
                violation_origin: dict[str, str] | None = None,
                holdout: dict[str, dict] | None = None,
                matched_by: dict[str, list[str]] | None = None) -> dict | None:
    """Append a precheck. Only shown scars belong in hits, even if every
    reminder was withheld. The holdout map carries the separate evidence.
    Best-effort only: this is a hot path (#91) and must NEVER raise or delay
    the caller, so any failure (permissions, disk full, bad SCAR_STATE_DIR,
    whatever) is swallowed here rather than propagated. Scope: FIRING COUNTS
    only, this cannot and does not know whether the agent honored the
    injected scar, only that it was shown to it.

    `runtime` attributes the firing to the surface that produced it (#197):
    the log is machine-global and now has more than one writer, so a count
    that mixes runtimes silently is a count nobody can act on. Return the row
    only after it was written so the same command can exclude its own firing."""
    try:
        log_path = firing_log_path()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "ts": clock.now(),
            "repo": str(store.root),
            "target": target,
            "scar_ids": [s.id for s in hits],
            "count": len(hits),
            "holdout": holdout or {},
            # Which of those scars carried a violation: tripwire AT THIS MOMENT
            # (#266). A scar without one cannot ever be recorded as violated, so
            # a compliance denominator counting its firings pads the numerator
            # with events incapable of failing. The hook already loaded the scar
            # to inject it, so this is free here and unrecoverable later,
            # arming dates are only reconstructible from git history.
            #
            # ALWAYS present, even empty: `[]` means "none of these were armed",
            # a MISSING key means "this row predates the field". Those are
            # different facts, and the second must never be read as the first.
            "armed_ids": [s.id for s in hits if getattr(s, "violation", "")],
            # Empty includes commands and zero-hit edits. Older rows have no key.
            "violation_origin": {},
            # Written by every version that can also RESOLVE the expectation.
            # See VERDICT_EXPECTED_KEY.
            VERDICT_EXPECTED_KEY: any(getattr(s, "violation", "") for s in hits),
            "demoted_ids": demoted_ids or [],
            # #284: WHY each of those was demoted, by str(id). Same absence
            # convention as armed_ids: `{}` means nothing was demoted, a
            # MISSING key means the row predates the field, and a reader must
            # count those as UNKNOWN reason, never as path-only.
            "demotion_reasons": demotion_reasons or {},
            "runtime": runtime,
            # Could THIS firing have refused the action (#278)? Written here,
            # never inferred from `runtime` at read time: inference bakes
            # today's host behavior into the reader, so a host that gains or
            # loses a blocking hook silently rewrites every historical row.
            #
            # Capability is per-firing, not per-runtime. Windsurf can refuse,
            # but only on a content-signal match; a path-proximity match on the
            # same host goes to the UI and refuses nothing.
            #
            # The default is False on purpose. A new adapter that forgets to
            # pass this records ADVISORY, which understates the claim. The
            # opposite default would inflate it, and this metric may only ever
            # fail in the direction that makes it look weaker.
            "block_capable": bool(block_capable),
        }
        if isinstance(violation_origin, dict) and violation_origin:
            # Keep shown order. An unnumbered rule can appear next to an
            # integer id and must not cost that rule its entire precheck.
            hidden = firing_log.held_out_ids(record, armed_only=True)
            for sid in [*record["armed_ids"], *sorted(hidden)]:
                label = violation_origin.get(str(sid))
                if label in firing_log.VIOLATION_ORIGINS:
                    record["violation_origin"][str(sid)] = label
        # Correlation key (#217), omitted rather than nulled when the harness
        # does not supply one, ts is second-resolution and cannot order a
        # same-second precheck/posttool pair on its own.
        if signals.edit_id:
            record["edit_id"] = signals.edit_id
        # Omitted, never zeroed. See CONTEXT_BYTES_KEY.
        if signals.context_bytes is not None:
            record[CONTEXT_BYTES_KEY] = signals.context_bytes
        # Which of the two omissions above are host facts (#310). See
        # ABSENT_KEYS_KEY.
        # Hashed, omitted when the host gave none (listed in absent_keys).
        if signals.session_key is not None:
            record[SESSION_KEY_KEY] = signals.session_key
        record[ABSENT_KEYS_KEY] = signals.absent()
        # #286: what matched BEFORE top_k, split by signal. `count` above is
        # the injected list and has been capped at DEFAULT_TOP_K for as long
        # as the cap existed, so co-fires per edit were unrecordable from
        # this row. Omitted when the writer did not count, never zeroed:
        # zeros claim the edit was observed and matched nothing. Every
        # writer that exists today passes it.
        if matched is not None:
            record["matched"] = matched.to_dict()
        # #294: which runtime path produced this row, "edit" or "command".
        # Both go through this writer with the same shape, and before this
        # field the only difference was free text in `target`, so `scar
        # stats` counted a command firing as an observed edit. That inflated
        # the injection_rate denominator in the flattering direction: the
        # command path returns early on no match, so it can never contribute
        # a zero-hit row and only ever adds to the numerator.
        #
        # OMITTED, never defaulted: a MISSING key means the row predates the
        # field, which is a different fact from "edit" and must never be read
        # as one (the #266 convention).
        if anchor_kind is not None:
            record["anchor_kind"] = anchor_kind
        # No verdict can follow a command (#571). Asked of the finished row so
        # writer and readers share one rule.
        if not firing_log.can_be_judged(record):
            record[VERDICT_EXPECTED_KEY] = False
        # Which anchor kinds matched each fired scar, keyed by str(scar id) in
        # rank order, e.g. {"24": ["path", "symbol"]}. `count` and `scar_ids`
        # say THAT a scar fired; this says on what, which is the only way to
        # tell a path-proximity firing from a content one per scar rather than
        # per edit (`matched` above is edit-wide). The kinds are opaque
        # strings straight from ScarMatch.matched_by, never enumerated here.
        #
        # OMITTED, never emptied: a MISSING key means the row predates the
        # field (the #266 convention), and `{}` would claim the scars that
        # fired matched on nothing. A scar that fired always has a non-empty
        # list, so a writer with no match objects in hand omits the key.
        if matched_by:
            record["matched_by"] = {str(k): list(v) for k, v in matched_by.items()}
        append_record(log_path, record)
        return record
    except Exception as exc:
        record_hook_failure("firing-log", exc)
        return None


def _log_violation_firing(store: ScarStore, target: str, violations: list,
                          runtime: str = CLAUDE_CODE_RUNTIME,
                          *,
                          signals: CallSignals,
                          armed_ids: list | None = None) -> None:
    """Append one line to the firing log when posttool RUNS on a path where a
    violation was possible, whether or not one was found (#277).

    Before #277 this was only called when violations existed, so a clean edit
    left no trace at all. That made a dead posttool hook and genuine total
    compliance byte-identical: both produce firing rows and zero violation
    rows. Writing on the clean path too is what makes the absence of a verdict
    mean something.

    `verdict_observed` is ALWAYS true on rows this writes; its ABSENCE on a row
    means that row predates the field, which is a different fact from "no
    verdict" and must never be read as one (the #266 convention).

    Best-effort only, mirroring _log_firing: this must NEVER raise or delay the
    caller, so any failure (permissions, disk full, bad SCAR_STATE_DIR,
    whatever) is swallowed here rather than propagated."""
    try:
        log_path = firing_log_path()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "ts": clock.now(),
            "repo": str(store.root),
            "target": target,
            "violation_ids": [v.scar.id for v in violations],
            "violation_origin_version": firing_log.VIOLATION_ORIGIN_VERSION,
            "violation_evidence": {str(violation.scar.id): violation.evidence
                                   for violation in violations},
            "count": len(violations),
            "runtime": runtime,
            # The posttool half ran and reached a verdict on this edit.
            "verdict_observed": True,
        }
        # Which scars it was capable of flagging here. Empty would mean a
        # violation was impossible, and this row would not have been written at
        # all, so the key is OMITTED rather than emptied when the caller did
        # not measure (#293, the #266 convention). A `[]` from a writer that
        # never looked states a fact the row's own existence contradicts.
        if armed_ids is not None:
            record["verdict_armed_ids"] = list(armed_ids)
        if signals.edit_id:
            record["edit_id"] = signals.edit_id
        # #310. A verdict row records no context size, so only the join key
        # is declared: an unjoinable verdict is a host fact, not a lost row.
        # The per-session join key for the per-arm verdict count (#547).
        if signals.session_key is not None:
            record[SESSION_KEY_KEY] = signals.session_key
        record[ABSENT_KEYS_KEY] = signals.absent(with_context=False)
        append_record(log_path, record)
    except Exception as exc:
        record_hook_failure("violation-log", exc)


def posttool() -> int:
    payload = read_payload("posttool", needs=frozenset({"tool_input.file_path", "tool_input.notebook_path"}))
    if payload is None:
        return 0
    tool_input = payload.get("tool_input", {})
    target = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not target:
        return 0
    store = ScarStore.discover(Path(target))
    if store is None:
        return 0
    new_content = _extract_edit_content(tool_input)
    try:
        rel_path = str(Path(target).resolve().relative_to(store.root))
    except ValueError:
        return 0
    armed = armed_scar_ids(store, rel_path)
    violations = find_violations(store, rel_path, new_content)
    # Nothing here was capable of producing a violation, so no verdict is
    # owed and the log must not grow on every unrelated edit in the repo.
    if not armed and not violations:
        return 0
    if violations:
        lines = [
            f"[{v.scar.id}] {v.scar.title}: this file now contains code "
            "matching this scar's violation pattern, reconsider before "
            f"proceeding; run `scar why {v.path}` for the full record"
            for v in violations
        ]
        _emit("PostToolUse", "\n".join(lines))
    # Logged on the CLEAN path too (#277). Silence from this hook must be
    # distinguishable from a clean verdict, and it only can be if a clean
    # run leaves a row behind.
    _log_violation_firing(store, target, violations, armed_ids=armed,
                          runtime=CLAUDE_CODE_RUNTIME,
                          signals=CallSignals.from_payload(payload, CLAUDE_CODE_RUNTIME))
    return 0


def record_candidate_matches(store: ScarStore, *, runtime: str,
                             signals: Callable[[], CallSignals],
                             targets: list[tuple[Path | str, str]] = (),
                             command: str | None = None) -> None:
    """Record which of the store's pending candidates match this action (#536).

    Called by every precheck entry point AFTER the agent-facing output and the
    firing-log write, so it can neither change nor delay what the agent sees.
    It prints nothing and never raises: any failure goes to
    ``record_hook_failure("candidate-activity", exc)`` and the edit goes on.
    One row per target (edit) or per command, only when something matched,
    with none of the firing-log keys a reader counts. The candidate's own
    file is never its firing (editing a draft is not it firing, cf. #148).
    `signals` is a builder, not a value: the call's signals (which may stat a
    transcript) are built inside the guard and only when a row is to be
    written, so a zero-match edit pays nothing and a failing builder is a
    recorded failure like any other.
    The matcher is the active scars' own (``match.shadow_match_*``); a
    candidate with an unrunnable regex is skipped before any search().
    A row means a shared-matcher MATCH on every runtime; it is not a firing
    (Windsurf logs an active scar only when it blocks), so rows keep their
    `runtime` for a later per-runtime view."""
    try:
        from .match import anchor_fingerprint, shadow_match_command, shadow_match_target
        shadow = store.shadow_candidates()
        if not shadow:
            return
        pending: list[tuple[str, str, list]] = []   # (target, anchor_kind, matches)
        if command is not None:
            pending.append((command, "command",
                            shadow_match_command(store, command, shadow)))
        for target, content in targets:
            path = Path(target)
            path = path if path.is_absolute() else store.root / path
            try:
                rel = str(path.resolve().relative_to(store.root))
            except ValueError:
                continue
            others = [(p, s) for p, s in shadow if store.rel(p) != rel]
            pending.append((str(path), "edit",
                            shadow_match_target(others, store.root, rel, content)))
        for target, anchor_kind, matches in pending:
            if not matches:
                continue
            record = {"ts": clock.now(), "repo": str(store.root), "target": target,
                      "anchor_kind": anchor_kind, "runtime": runtime,
                      "candidates": [{"file": f"candidates/{m.source.name}",
                                      "anchors": anchor_fingerprint(m.scar),
                                      "matched_by": list(m.matched_by)}
                                     for m in matches]}
            edit_id = signals().edit_id
            if edit_id:
                record["edit_id"] = edit_id
            append_candidate_activity(record)
    except Exception as exc:
        record_hook_failure("candidate-activity", exc, store.root)


def _hook_config(store: ScarStore) -> config.Config:
    """An unreadable opt-in must never take ordinary reminders down with it.
    Lint and signing continue to see config errors through config.load."""
    try:
        return config.load(store.scars_dir)
    except (config.ConfigError, OSError, RecursionError):
        return config.Config()


def arm_resolver(store: ScarStore, signals: CallSignals, *,
                 cfg: config.Config | None = None) -> Callable[[ScarMatch], Assignment | None]:
    """One lazy snapshot per call. Bash can share its observation settings."""
    def resolve(match: ScarMatch) -> Assignment | None:
        nonlocal cfg
        sid = match.scar.id
        if sid is None:
            return None
        if cfg is None:
            cfg = _hook_config(store)
        for study in cfg.holdout:
            if study.enabled and sid in study.scars:
                arm = ("unassigned" if signals.session_key is None else
                       assign_arm(study.id, signals.session_key, sid, study.share))
                return Assignment(study.id, arm, study.share, study.assign, study.prereg_sha256)
        return None
    return resolve


def precheck() -> int:
    payload = read_payload("precheck", needs=frozenset({"tool_input.file_path", "tool_input.notebook_path"}))
    if payload is None:
        return 0
    tool_input = payload.get("tool_input", {})
    target = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not target:
        return 0
    store = ScarStore.discover(Path(target))
    if store is None:
        return 0
    new_content = _extract_edit_content(tool_input)
    firing, broken, has_config = store.scan_with_config()  # one directory pass (#186)
    matches, census = rank_and_census_for_edit(store, Path(target),
                                               new_content, firing=firing)
    recent = _recently_fired(str(store.root), target)
    log = bool(matches) or _zero_hit_logging()
    signals = CallSignals.from_payload(payload, CLAUDE_CODE_RUNTIME) if log else NO_CALL_SIGNALS
    decided = dispose(matches, EDIT, arm_of=arm_resolver(store, signals) if has_config else None,
                      already_shown=lambda m: m.scar.id is not None and m.scar.id in recent)
    shown = render_inputs(decided, census.total if census else None)
    context = injection_context(shown.full, broken, store.scars_dir,
                                demoted=shown.demoted,
                                matched_total=shown.visible_total)
    if context:
        _emit("PreToolUse", context)
    if log:
        visible = visible_matches(decided)
        fields = row_fields(decided)
        tool = payload.get("tool_name")
        if not isinstance(tool, str):
            tool = ""
        origins = (_edit_origins(store, firing, matches[0].path, [m.scar for m in matches],
                                 tool_input, tool) if matches else {})
        _log_firing(store, target, [m.scar for m in visible],
                    holdout=fields["holdout"],
                    violation_origin=origins,
                    demoted_ids=fields["demoted_ids"],
                    demotion_reasons=fields["demotion_reasons"],
                    matched=census,
                    matched_by=_matched_by_of(visible),
                    runtime=CLAUDE_CODE_RUNTIME,
                    signals=signals,
                    # Including the zero-hit row (#217): that row IS the
                    # retrieval denominator, so it has to carry the kind
                    # or the denominator lands in kind-unknown with it.
                    anchor_kind="edit")
    record_candidate_matches(store, runtime=CLAUDE_CODE_RUNTIME,
                             signals=lambda: CallSignals.from_payload(payload, CLAUDE_CODE_RUNTIME),
                             targets=[(target, new_content)])
    return 0


NEAR_MISS_TAIL_LINES = 500


def record_near_miss(store: ScarStore, payload: dict, command: str, signals: CallSignals,
                     *, cfg: config.Config, firing: list, current: dict | None = None) -> None:
    """Observe a Bash check after output and logging, reusing the hook's scan.
    No transcript access, no firing-log read without opt-in, no raw command
    in the observation or in a failure message."""
    try:
        if signals.session_key is None:
            return
        observed = cfg.observed_scar_ids()
        if not observed:
            return
        from .near_miss import classify_command, parse_command, recent_firings
        repo = str(store.root)
        now = clock.now()
        rows = read_firing_log_records(firing_log_path(), tail=NEAR_MISS_TAIL_LINES, strict=True)
        # When no id was supplied, exclude just the row we successfully
        # appended. A different call in this same second is still eligible.
        if current is not None and not signals.edit_id and current in rows:
            rows.remove(current)
        recent = recent_firings(rows, repo=repo, session_key=signals.session_key,
                                edit_id=signals.edit_id, observed=observed, now=now)
        if not recent:
            return
        cwd = Path(payload.get("cwd") or os.getcwd())
        source = payload["tool_input"].get((_ARGV, "command"), command)
        parsed = parse_command(source, root=store.root, cwd=cwd)
        for _, scar in firing:
            prior = recent.pop(scar.id, None)
            if prior is None:
                continue
            check = classify_command(parsed, scar.path_anchors, *scar.pattern_anchors, scar.violation)
            if check.grade is not None:
                firing_log.append_near_miss({
                    "ts": now, "repo": repo, SESSION_KEY_KEY: signals.session_key,
                    "scar_id": scar.id, "seconds_since_firing": prior.seconds,
                    **({"firing_arm": prior.arm} if prior.arm is not None else {}),
                    "grade": check.grade, "command_class": check.command_class,
                    "path_overlap_count": check.path_overlap_count,
                })
    except Exception as exc:
        record_hook_failure("near-miss", exc, store.root, message="could not record a Bash check")


def _precheck_command_payload(payload: dict,
                              runtime: str = CLAUDE_CODE_RUNTIME) -> int:
    """Shared command-anchor path for harnesses that expose `command`."""
    command = str(payload.get("tool_input", {}).get("command", ""))
    if not command:
        return 0
    store = ScarStore.discover(Path(payload.get("cwd") or os.getcwd()))
    if store is None:
        return 0
    from .match import rank_and_census_for_command
    firing, broken, has_config = store.scan_with_config()
    matches, census = rank_and_census_for_command(store, command, firing=firing)
    current = None
    signals = (CallSignals.from_payload(payload, runtime, with_context=bool(matches))
               if matches or has_config else NO_CALL_SIGNALS)
    # A command with no matching anchor can still check an earlier edit.
    cfg = _hook_config(store) if has_config and (matches or signals.session_key) else None
    if matches:
        recent = _recently_fired(str(store.root), command)
        decided = dispose(matches, COMMAND,
                          arm_of=arm_resolver(store, signals, cfg=cfg) if cfg else None,
                          already_shown=lambda m: m.scar.id is not None and m.scar.id in recent)
        shown = render_inputs(decided, census.total)
        context = injection_context(shown.full, broken, store.scars_dir,
                                    demoted=shown.demoted,
                                    matched_total=shown.visible_total)
        if context:
            _emit("PreToolUse", context)
        fields = row_fields(decided)
        visible = visible_matches(decided)
        current = _log_firing(store, command, [m.scar for m in visible],
                              holdout=fields["holdout"],
                              demoted_ids=fields["demoted_ids"], runtime=runtime,
                              demotion_reasons=fields["demotion_reasons"],
                              matched=census, matched_by=_matched_by_of(visible),
                              signals=signals,
                              anchor_kind="command")
    if cfg is not None:
        record_near_miss(store, payload, command, signals, cfg=cfg, firing=firing, current=current)
    record_candidate_matches(store, runtime=runtime, command=command,
                             signals=lambda: CallSignals.from_payload(payload, runtime))
    return 0


def precheck_command() -> int:
    """PreToolUse on Bash (#175): inject command-anchored scars."""
    payload = read_payload("precheck-command", needs=frozenset({"cwd", "tool_input.command"}))
    if payload is None:
        return 0
    return _precheck_command_payload(payload, CLAUDE_CODE_RUNTIME)


def _session_notice_payload(payload: dict, verify_claude_hook: bool = True) -> int:
    """Shared session notice with a runtime-specific installation check."""
    cwd = Path(payload.get("cwd") or os.getcwd())
    store = ScarStore.discover(cwd)
    if store is None:
        return 0
    active = [(f, s) for f, s in store.active() if s.fires]
    broken, cands = store.broken(), store.pending_candidates()
    state = (f"{len(active)} active scar(s)" if active
             else "0 scars yet, the convention is live, be the first to record one")
    amending = len(store.pending_amendments())
    pending = (f", {len(cands)} candidate(s) pending review"
               + (f" ({amending} amending an active scar)" if amending else "")
               if cands else "")
    warn = (f" WARNING: {len(broken)} unparseable or unreadable scar file(s) that can never "
            f"fire: {', '.join(b.name for b in broken)}, fix their frontmatter or permissions."
            if broken else "")
    # #237: the Claude notice promises pre-edit injection, so verify its
    # user-settings hook. A Codex notice only runs after the plugin hook itself
    # fired; checking Claude settings there would manufacture a false warning.
    if verify_claude_hook:
        from .installer import precheck_installed
        if precheck_installed() is False:
            warn += (" WARNING: the scar precheck hook is NOT installed, so NO "
                     "scar will be injected before an edit in this session, the "
                     "automatic injection described below is not actually running. "
                     "Run `scar hook install` to restore it.")
    _emit("SessionStart", (
        f"Scar: this repository records negative knowledge in {store.scars_dir} "
        f"({state}{pending}).{warn} Relevant scars are injected automatically "
        "before you edit anchored code, honor them unless the user overrides. "
        "Reciprocal duty: when you abandon an approach (deadend), keep "
        "intentional-looking weirdness (fence), or discover non-obvious coupling "
        f"(landmine), record it. Contract: COPY {store.scars_dir}/template.md "
        "(YAML frontmatter is mandatory, scars without it never fire), write to "
        f"{store.scars_dir}/candidates/<slug>.md with status: candidate, and "
        "never write directly into .scars/, only a human reviewer promotes."))
    return 0


def session_notice() -> int:
    payload = read_payload("session-notice", needs=frozenset({"cwd"}))
    if payload is None:
        return 0
    return _session_notice_payload(payload)


def _analyze_transcript(path: str) -> dict | None:
    revert_hits = user_neg = errors = 0
    edits_per_file: dict[str, int] = {}
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.readlines()[-4000:]
    except OSError:
        return None
    for raw in lines:
        try:
            entry = json.loads(raw)
        except json.JSONDecodeError:
            continue
        etype = entry.get("type", "")
        content = (entry.get("message") or {}).get("content")
        blocks = ([{"type": "text", "text": content}] if isinstance(content, str)
                  else content if isinstance(content, list) else [])
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                if etype == "assistant" and REVERT_RE.search(b.get("text", "")):
                    revert_hits += 1
                if etype == "user" and USER_NEG_RE.search(b.get("text", "")):
                    user_neg += 1
            elif b.get("type") == "tool_use" and b.get("name") in ("Edit", "Write", "MultiEdit"):
                fp = (b.get("input") or {}).get("file_path", "")
                if fp:
                    edits_per_file[fp] = edits_per_file.get(fp, 0) + 1
            elif b.get("type") == "tool_result" and b.get("is_error"):
                errors += 1
    thrash = max(edits_per_file.values(), default=0)
    signals = {"revert_language": revert_hits, "user_corrections": user_neg,
               "tool_errors": errors, "max_edits_one_file": thrash}
    # Trigger on assistant revert/abandon language only. Field data (gate 0.4,
    # 6 firings): revert_language >= 1 was present in both true positives and
    # absent in all four false positives; the user_corrections and
    # tool_errors+thrash paths went 0/4 (normal debugging, policy denials).
    # The other signals stay in the log so future FN evidence can re-add a path.
    triggered = revert_hits >= 1
    return signals if triggered else None


DRAFTER_LOG = "drafter-log.jsonl"
# "This state dir has been migrated off raw session ids." A versioned
# `drafted-s1-*` name on purpose: no sweep matches it (a version means "not
# legacy"), it needs no new write site (it is touched like any marker), and
# `scar gc` still expires it with the other `drafted-*` markers after 7 days,
# so an old scar-cli that kept writing raw rows is re-swept about weekly.
DRAFTER_MIGRATED = f"drafted-{SESSION_FORMAT}-migrated"


def _touch_marker(path: Path) -> None:
    path.touch()


def _drop_raw_session(text: str) -> str | None:
    """`text` without the `session` field on any row that has one, or None when
    nothing changed. Only a row that carries the field is re-serialized; every
    other line stays byte for byte, and the split is on "\\n" alone (not
    `splitlines`, which also breaks on U+2028, U+0085 and a lone CR). No hash of
    the old id is added."""
    out, changed = [], False
    for line in text.split("\n"):
        if '"session"' in line:
            try:
                row = json.loads(line)
            except ValueError:
                row = None
            if isinstance(row, dict) and "session" in row:
                row.pop("session")
                line = json.dumps(row) + ("\r" if line.endswith("\r") else "")
                changed = True
        out.append(line)
    return "\n".join(out) if changed else None


def _migrate_drafter_state(state: Path) -> None:
    """Remove the raw session ids the stop drafter wrote before #547, once.

    The drafter owns both files, so the cleanup is its job, not `scar gc`'s:
    old `session` fields are dropped from `drafter-log.jsonl`, and `drafted-*`
    markers with no format version (what <= 0.41 wrote, under the raw id) are
    deleted. A versioned marker, ours or a newer scar's, is never touched.

    Cost: two stats per Stop once done (`is_dir`, `DRAFTER_MIGRATED`). Before
    that, one read of a log that holds one row per drafted session, once.

    Best effort, once: each marker is deleted on its own, so one that cannot be
    (read-only, an ACL, a directory) is recorded and the rest still go, and the
    done marker is written even then, so an undeletable file is reported once
    and not on every Stop. A failure never records its exception text, which
    carries the path and so the raw id; only the type and a fixed message.

    Two Stops at once: the other one may append between our read and our
    replace. The size is re-checked right before the replace; if it moved we
    replace nothing and do not mark ourselves done, so the next Stop redoes it
    on the log as it then is. What is left is the microseconds between that
    stat and `os.replace`, the same window `_append_capped_row` has; the cost
    there is one telemetry row nothing reads, and the drafter's real state, the
    once-per-session marker, is untouched. Fail-open: the Stop goes on exactly
    as before."""
    done = state / DRAFTER_MIGRATED
    if not state.is_dir() or done.exists():
        return
    try:
        log = state / DRAFTER_LOG
        # Write through a symlink to its target: replacing the link would
        # silently turn a user's arrangement into a plain file.
        target = log.resolve() if log.is_symlink() else log
        if target.exists():
            raw = target.read_bytes()
            migrated = _drop_raw_session(raw.decode("utf-8", "surrogateescape"))
            if migrated is not None:
                if target.stat().st_size != len(raw):
                    return
                atomic_write_text(target, migrated, copymode_from=target,
                                  errors="surrogateescape")
    except Exception as exc:
        record_hook_failure("drafter-migration", exc,
                            message=MIGRATION_FAILURE_MESSAGE)
    try:
        reported = False
        for marker in state.glob("drafted-*"):
            if has_format_version(marker.name[len("drafted-"):], "-"):
                continue
            try:
                marker.unlink(missing_ok=True)
            except Exception as exc:
                if not reported:
                    record_hook_failure("drafter-migration", exc,
                                        message=MIGRATION_FAILURE_MESSAGE)
                    reported = True
    except Exception as exc:
        record_hook_failure("drafter-migration", exc,
                            message=MIGRATION_FAILURE_MESSAGE)
    try:
        _touch_marker(done)
    except Exception as exc:
        record_hook_failure("drafter-migration", exc,
                            message=MIGRATION_FAILURE_MESSAGE)


def stop_drafter() -> int:
    payload = read_payload("stop-drafter",
                           needs=frozenset({"cwd", "transcript_path"}) | CallSignals.NEEDS)
    if payload is None or payload.get("stop_hook_active"):
        return 0
    signals = CallSignals.from_payload(payload, CLAUDE_CODE_RUNTIME)
    state = state_dir()
    _migrate_drafter_state(state)
    # The marker name is the format version plus the key (64 hex) or the
    # no-session bucket, never text from the payload: no raw id on disk, and no
    # path component the host picks.
    marker = state / f"drafted-{SESSION_FORMAT}-{signals.bucket()}"
    if marker.exists():
        return 0
    store = ScarStore.discover(Path(payload.get("cwd") or os.getcwd()))
    if store is None:
        return 0
    transcript = payload.get("transcript_path")
    if not transcript:
        return 0
    abandonment = _analyze_transcript(transcript)
    if not abandonment:
        return 0

    state.mkdir(parents=True, exist_ok=True)
    _touch_marker(marker)
    row = {"ts": clock.now(), "repo": str(store.root)}
    # Same convention as a firing row: the hashed key, or `absent_keys` saying
    # the host gave none. The raw id is never written.
    if signals.session_key is not None:
        row[SESSION_KEY_KEY] = signals.session_key
    row[ABSENT_KEYS_KEY] = [] if signals.session_key else [SESSION_KEY_KEY]
    row["signals"] = abandonment
    with open(state / DRAFTER_LOG, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    candidates = store.scars_dir / "candidates"
    print(json.dumps({"decision": "block", "reason": (
        "Scar auto-authorship check: this session shows abandonment signals "
        f"({', '.join(f'{k}={v}' for k, v in abandonment.items() if v)}). "
        "Before finishing: review the session. "
        f"(1) If an approach was genuinely tried and abandoned, write a short "
        f"candidate scar (<=15 lines) to {candidates}/<slug>.md, COPY the "
        f"format from {store.scars_dir}/template.md (YAML frontmatter "
        "mandatory, status: candidate); it stays a candidate until a human "
        "reviews it. (2) If nothing was actually abandoned (false trigger), "
        f"append one line, date + one-phrase reason, to "
        f"{fp_log_path(store)}. Then finish normally. Do exactly one of "
        "the two; do not ask the user.")}))
    return 0


HANDLERS = {"precheck": precheck, "precheck-command": precheck_command,
            "posttool": posttool, "session-notice": session_notice,
            "stop-drafter": stop_drafter}
