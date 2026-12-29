"""The one reader for ``firing-log.jsonl``.

The log is append-only JSONL written best-effort from a hook that must never
fail or delay an edit, so any line shape can and does appear: ``null``, ``[]``,
numbers, truncated JSON, non-string ``ts``. Landmine #12 records three separate
bugs shipped from that fact in two days (PR #122, issue #124), and prescribes
two rules that every reader has to follow identically:

* guard every line with a BLANKET ``except Exception``, never a narrow tuple,
  because a reader that escapes into precheck's outer fail-open kills injection
  permanently and silently;
* distrust slice math, because ``lines[-0:]`` is the whole list rather than
  nothing.

Both rules used to be re-implemented per reader. They live here instead. This
module deliberately imports nothing from ``hooks`` or ``cli`` so either can
call it: the caller supplies the path (``hooks.firing_log_path()`` still owns
where the log lives, including the ``SCAR_STATE_DIR`` override).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import clock, config
from .state import NO_STATE, state_dir

_TAIL_BLOCK = 64 * 1024

__all__ = ["CANDIDATE_KIND", "append_candidate_activity", "append_record",
           "VIOLATION_ORIGIN_VERSION", "VIOLATION_ORIGINS",
           "call_identity", "can_be_judged", "held_out_ids", "holdout_entries",
           "candidate_activity_measured", "candidate_activity_path",
           "read_candidate_activity", "read_firing_log_records", "read_state_lines",
           "NEAR_MISS_KIND", "append_near_miss", "near_miss_path", "read_near_misses",
           "ROLLUP_KIND", "parse_firing_lines", "read_firing_log_and_rollups",
           "split_rollup_lines"]

# The `kind` a candidate-activity row carries (#536). A row without `kind` is
# never a candidate row: a missing key is not a value.
CANDIDATE_KIND = "candidate"

# A verdict can outlive its precheck (gc, reporting windows). Its own
# marker distinguishes a missing link from an older, unmeasured row.
VIOLATION_ORIGIN_VERSION = 1
# Only these labels may cross the log boundary. A tuple also tolerates
# malformed JSON values such as a list during a membership check.
VIOLATION_ORIGINS = ("introduced", "inherited", "unknown")

# The `kind` a near-miss row carries (#550). Near misses live in their own file
# (`near_miss_path()`), and the firing-log reader drops these rows too, so a
# near-miss row can never be counted as a firing even if the files are mixed.
NEAR_MISS_KIND = "near_miss"
# The `kind` of the row `scar gc` keeps at the head of the firing log with the
# counts of what it trimmed (#544, tally.py). It is not a firing.
ROLLUP_KIND = "rollup"
_ROLLUP_PREFIX = b'{"kind": "rollup"'
# The field comes from untrusted JSON. A set lookup would raise on a list
# or object, hiding the other rows from every reader (scar 0012).
_NOT_FIRINGS = (CANDIDATE_KIND, NEAR_MISS_KIND, ROLLUP_KIND)

# A near-miss row has a CLOSED set of fields and closed enumerations.
# No command text, no hash of one, no argv, no checked path: a field
# outside this set is refused, so a later edit cannot add one without changing
# this module (and the SPEC that documents it).
_REQUIRED_CHECK_FIELDS = frozenset({
    "ts", "repo", "session_key", "scar_id", "grade", "seconds_since_firing",
    "command_class", "path_overlap_count"})
NEAR_MISS_FIELDS = _REQUIRED_CHECK_FIELDS | {"kind", "absent_keys", "firing_arm"}
NEAR_MISS_GRADES = frozenset({"area_check", "echo"})
NEAR_MISS_COMMAND_CLASSES = frozenset({"search", "read", "scar", "other", "unparsed"})
_FIRING_ARMS = frozenset({"treated", "held_out", "unassigned", "none"})


def append_record(path: Path, record: dict) -> None:
    """THE one append for state JSONL files written here (#536): the firing
    log's two writers and the candidate-activity writer all call it, so the
    write census has one site. Creates the parent. Raises on failure; each
    caller owns its own fail-open handling."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


def candidate_activity_path() -> Path:
    """THE one owner of where candidate activity lives (#536), built only from
    ``state_dir()``. Pure computation, creates nothing. Under ``NO_STATE`` the
    result is not writable; ``append_candidate_activity`` checks that."""
    return state_dir() / "candidate-activity.jsonl"


def candidate_activity_measured() -> bool:
    """False when Scar has nowhere to write state on this machine
    (``state_dir()`` is ``NO_STATE``). The ONE owner of that question: the
    writer refuses to write, and reports read the answer as "not measured",
    never as a zero."""
    return state_dir() != NO_STATE


def append_candidate_activity(record: dict) -> bool:
    """Append one candidate-activity row, stamped ``kind: candidate``, to
    ``candidate_activity_path()``. It takes no path, so it cannot be pointed
    at the firing log.

    Returns False and writes and creates nothing when there is nowhere Scar
    may write (``state_dir()`` is ``NO_STATE``, spec R6). Any other write
    failure raises, exactly as ``append_record`` does: the caller in hooks
    owns fail-open handling and ``record_hook_failure``."""
    if not candidate_activity_measured():
        return False
    append_record(candidate_activity_path(), {**record, "kind": CANDIDATE_KIND})
    return True


def near_miss_path() -> Path:
    """THE one owner of where near misses live (#550), built only from
    ``state_dir()``. Pure computation, creates nothing."""
    return state_dir() / "near-miss.jsonl"


def _validate_near_miss(record: dict) -> None:
    """Keep free text out of the metadata too. Only the writer can stamp
    kind and absent_keys. Never put a rejected value into a diagnostic."""
    if record.keys() - _REQUIRED_CHECK_FIELDS - {"firing_arm"}:
        raise ValueError("not a near-miss field")
    if _REQUIRED_CHECK_FIELDS - record.keys():
        raise ValueError("missing near-miss field")
    if clock.parse_timestamp(record["ts"]) is None:
        raise ValueError("invalid near-miss timestamp")
    repo, key = record["repo"], record["session_key"]
    if not isinstance(repo, str) or not Path(repo).is_absolute():
        raise ValueError("near-miss repo must be an absolute path")
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{64}", key):
        raise ValueError("invalid near-miss session key")
    for name in ("scar_id", "seconds_since_firing", "path_overlap_count"):
        if type(record[name]) is not int or record[name] < (1 if name == "scar_id" else 0):
            raise ValueError(f"invalid near-miss {name}")
    for name, choices in (("grade", NEAR_MISS_GRADES), ("command_class", NEAR_MISS_COMMAND_CLASSES),
                          ("firing_arm", _FIRING_ARMS)):
        if name in record and (not isinstance(record[name], str) or record[name] not in choices):
            raise ValueError(f"invalid near-miss {name}")


def append_near_miss(record: dict) -> bool:
    """Append one near-miss row, stamped ``kind: near_miss``, to
    ``near_miss_path()``. It takes no path, so it cannot be pointed at the
    firing log.

    The row is a closed set of fields (``NEAR_MISS_FIELDS``) and ``grade`` and
    ``command_class`` come from closed sets; anything else raises ``ValueError``
    and nothing is written. An unknown prior arm is declared absent in
    ``absent_keys``. The value "none" requires a measured nonexperimental row.

    Returns False and writes and creates nothing under ``NO_STATE``. Any other
    failure raises, exactly as ``append_record`` does: the caller in hooks owns
    fail-open handling and ``record_hook_failure``."""
    _validate_near_miss(record)
    if not candidate_activity_measured():
        return False
    absent = [] if "firing_arm" in record else ["firing_arm"]
    append_record(near_miss_path(), {**record, "kind": NEAR_MISS_KIND, "absent_keys": absent})
    return True


def read_near_misses(path: Path) -> list[dict]:
    """Rows of ``kind: near_miss`` only, oldest first. Never raises on content
    or on an unreadable file."""
    try:
        lines = read_state_lines(path)
    except OSError:
        return []
    return [r for r in _parse_lines(lines) if r.get("kind") == NEAR_MISS_KIND]


def holdout_entries(rec: dict, *, allow_missing_pin: bool = False) -> dict[int, dict | None] | None:
    """Decode precheck assignments once, without consulting today's config.

    None means unknown (legacy or malformed), {} a measured nonexperiment.
    Preserve an identifiable scar with bad metadata as unknown. Only reporting
    may recover a study with a broken pin, to flag it and exclude that event.
    """
    raw = rec.get("holdout")
    if not isinstance(raw, dict):
        return None
    entries = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not re.fullmatch(r"[1-9][0-9]*", key):
            continue
        try:
            sid = int(key)
        except ValueError:
            # Even an all-digit id can exceed the interpreter's conversion limit.
            continue
        entries[sid] = None
        if (not isinstance(value, dict)
                or not config.valid_experiment_id(value.get("experiment"))
                or value.get("arm") not in ("treated", "held_out", "unassigned")
                or not config.valid_share(value.get("share"))
                or value.get("assign") != "v1"
                or type(value.get("armed")) is not bool):
            continue
        pin = value.get("prereg_sha256")
        if not config.valid_prereg_sha256(pin):
            if not allow_missing_pin:
                continue
            pin = None
        entries[sid] = {"experiment": value["experiment"], "arm": value["arm"],
                        "share": value["share"], "assign": value["assign"],
                        "prereg_sha256": pin, "armed": value["armed"]}
    return entries


def held_out_ids(rec: dict, *, armed_only: bool = False) -> set[int]:
    """Hidden matches never appear in the shown or shown-and-armed lists."""
    return {sid for sid, entry in (holdout_entries(rec) or {}).items()
            if entry and entry["arm"] == "held_out" and (entry["armed"] or not armed_only)}


def can_be_judged(rec: dict) -> bool:
    """Whether a tripwire could ever have been checked against this firing row
    (#571). THE one rule: every reader of armed firings and expected verdicts
    asks here. Tripwires run after edits only, so a firing shown before a
    command cannot be judged, whatever its `armed_ids` (which records that the
    scar carried a tripwire) or `verdict_expected` say. Only the exact value
    "command" is excluded: a missing or unrecognised `anchor_kind` is an
    unknown kind and is treated as before."""
    return rec.get("anchor_kind") != "command"


def call_identity(rec: dict) -> tuple | None:
    """Identity of one recorded tool call, or None when the record cannot be
    identified and must therefore never be merged.

    #250: Scar can be wired into Codex through BOTH ~/.codex/hooks.json and
    the plugin's hooks/hooks.json. Both are separate processes appending to
    the same log, so one apply_patch writes two rows sharing an `edit_id` and
    every Codex firing is counted twice. Write-time dedup cannot work across
    two racing processes; collapsing on read also repairs data already on
    disk. It lives beside the readers so every reader, the firing log's and
    the candidate activity's, applies the same rule (#536).

    `ts` is deliberately NOT in the key, the two channels can land in
    different seconds. The id lists ARE, so a PreToolUse firing and its
    PostToolUse violation row (same edit_id, different ids) stay distinct. A
    candidate row's identity includes WHICH candidates (file and anchors) it
    names.

    Bails out to None unless `edit_id` is a non-empty string: rows written
    before that field existed carry no call identity, and merging them would
    silently delete real independent firings.
    """
    edit_id = rec.get("edit_id")
    if not isinstance(edit_id, str) or not edit_id:
        return None
    try:
        # scar 0012: any shape can appear here. repr never raises for
        # JSON-derived values, so the key cannot become a new crash site on
        # a path that must stay fail-open.
        return (edit_id, repr(rec.get("repo")), repr(rec.get("target")),
                repr(rec.get("scar_ids")), repr(rec.get("demoted_ids")),
                repr(rec.get("violation_ids")), _candidate_set(rec))
    except Exception:
        return None


def _candidate_set(rec: dict) -> str:
    """The candidates a row names, order-free; the constant 'None' for a
    firing-log row, which has none."""
    entries = rec.get("candidates")
    if not isinstance(entries, list):
        return repr(entries)
    return repr(sorted(repr((e.get("file"), e.get("anchors")) if isinstance(e, dict) else e)
                       for e in entries))


def _parse_lines(lines: list[bytes]) -> list[dict]:
    """The one line parser (landmine #12): each line stands alone. Blanket
    except per line, which covers a line that is not UTF-8 exactly like one
    that is not JSON; non-dict shapes dropped."""
    records: list[dict] = []
    for line in lines:
        try:
            text = line.decode("utf-8").strip()
            if not text:
                continue
            rec = json.loads(text)
        except Exception:
            continue
        if not isinstance(rec, dict):
            continue
        records.append(rec)
    return records


def read_state_lines(path: Path, *, tail: int | None = None) -> list[bytes]:
    """THE one reader of a state JSONL log as lines (firing log, candidate
    activity, near-miss, hook-failure logs, the false-positive log, gc).

    Returns BYTE lines, oldest first, so one undecodable byte is a property of
    one line and never of the file: each caller decodes per line, with its own
    policy. Lines split on ``b"\\n"`` only (a trailing ``b"\\r"`` is dropped),
    not on everything ``str.splitlines`` honours: the files are JSONL and Scar
    writes ``json.dumps`` defaults, so a raw U+2028 or U+0085 is data inside a
    row, not a row boundary. Blank lines are lines.

    ``tail`` keeps only the newest N lines by reading blocks backwards. The
    Nth newline from the end marks the start of the window, skipping the
    optional final newline that terminates the last row. ``tail=0`` returns
    ``[]`` and a negative ``tail`` raises ``ValueError``.

    Raises ``OSError`` only when the file cannot be opened or read (missing,
    a directory, permissions). Callers decide what that means.
    """
    if tail is not None and tail < 0:
        raise ValueError(f"tail must be non-negative, got {tail}")
    with path.open("rb") as f:
        if tail == 0:
            return []
        if tail is None:
            data = f.read()
        else:
            pos = f.seek(0, 2)
            blocks = []
            remaining = tail
            while pos > 0 and remaining > 0:
                step = min(_TAIL_BLOCK, pos)
                pos -= step
                f.seek(pos)
                block = f.read(step)
                if not blocks and block.endswith(b"\n"):
                    remaining += 1  # the terminator does not start another row
                remaining -= block.count(b"\n")
                blocks.append(block)
            data = b"".join(reversed(blocks))
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()  # the final newline ends a line, it does not start one
    if tail is not None:
        lines = lines[-tail:]
    return [ln[:-1] if ln.endswith(b"\r") else ln for ln in lines]


def read_candidate_activity(path: Path) -> list[dict]:
    """Rows of ``kind: candidate`` only, oldest first. Never raises."""
    try:
        lines = read_state_lines(path)
    except OSError:
        return []
    return [r for r in _parse_lines(lines) if r.get("kind") == CANDIDATE_KIND]




def parse_firing_lines(lines: list[bytes]) -> list[dict]:
    """The firing rows among byte lines, as `read_firing_log_records` sees them."""
    return [rec for rec in _parse_lines(lines) if rec.get("kind") not in _NOT_FIRINGS]


def split_rollup_lines(lines: list[bytes]) -> tuple[list[bytes], list[bytes]]:
    """(rollup lines, every other line), both in file order. A rollup line that
    cannot be parsed is still one, by its prefix."""
    rollups, rest = [], []
    for line in lines:
        is_rollup = line.startswith(_ROLLUP_PREFIX) or (
            b'"rollup"' in line
            and any(r.get("kind") == ROLLUP_KIND for r in _parse_lines([line])))
        (rollups if is_rollup else rest).append(line)
    return rollups, rest


def read_firing_log_and_rollups(path: Path) -> tuple[list[dict], list[bytes]]:
    """The firing rows and the rollup lines from ONE read, so a gc running
    between two reads cannot make a row count in both. Never raises on content
    or on an unreadable file."""
    try:
        lines = read_state_lines(path)
    except OSError:
        return [], []
    rollups, rest = split_rollup_lines(lines)
    return parse_firing_lines(rest), rollups


def read_firing_log_records(path: Path, *, tail: int | None = None,
                            strict: bool = False) -> list[dict]:
    """Every well-formed dict record in the firing log, oldest first.

    Lines that are blank, undecodable, unparseable, or parse to a non-dict are
    dropped, each on its own: one bad line never hides another. ``tail`` keeps
    only the newest N LINES, applied before parsing, so a malformed line still
    consumes one of the N slots exactly as it counts toward
    ``gc.truncate_firing_log``'s total. Only the tail is read from disk.

    A missing log always reads as "no records". Other ``OSError``s also read
    as "no records" by default so precheck can fail open. Pass ``strict=True``
    to report those errors to the caller. Malformed lines are still skipped.

    A negative ``tail`` IS refused, because it is a caller bug rather than a
    data condition: ``lines[-(-1):]`` silently returns the OLDEST rows, the
    opposite of what every caller wants.
    """
    try:
        lines = read_state_lines(path, tail=tail)
    except FileNotFoundError:
        return []
    except OSError:
        if strict:
            raise
        return []
    return parse_firing_lines(lines)
