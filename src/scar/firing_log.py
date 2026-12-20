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

from .state import NO_STATE, state_dir

_TAIL_BLOCK = 64 * 1024

# The ASCII line separators str.splitlines() honours, with CRLF as ONE
# separator. The multi-byte ones (U+0085, U+2028, U+2029) are left out on
# purpose: counting fewer separators than splitlines() sees can only make the
# tail read take a longer window, never a wrong one.
_ASCII_LINE_END = re.compile(rb"\r\n|[\n\r\x0b\x0c\x1c\x1d\x1e]")

__all__ = ["CANDIDATE_KIND", "append_candidate_activity", "append_record",
           "call_identity", "candidate_activity_measured", "candidate_activity_path",
           "read_candidate_activity", "read_firing_log_records"]

# The `kind` a candidate-activity row carries (#536). A row without `kind` is
# never a candidate row: a missing key is not a value.
CANDIDATE_KIND = "candidate"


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


def _parse_lines(lines: list[str]) -> list[dict]:
    """The one line parser (landmine #12): blanket except per line, non-dict
    shapes dropped."""
    records: list[dict] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if not isinstance(rec, dict):
            continue
        records.append(rec)
    return records


def read_candidate_activity(path: Path) -> list[dict]:
    """Rows of ``kind: candidate`` only, oldest first. Never raises."""
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return []
    return [r for r in _parse_lines(text.splitlines()) if r.get("kind") == CANDIDATE_KIND]




def read_firing_log_records(path: Path, *, tail: int | None = None) -> list[dict]:
    """Every well-formed dict record in the firing log, oldest first.

    Lines that are blank, unparseable, or parse to a non-dict are dropped.
    ``tail`` keeps only the newest N LINES, applied before parsing, so a
    malformed line still consumes one of the N slots exactly as it counts
    toward ``gc.truncate_firing_log``'s total.

    Never raises on log content or on an unreadable log: a missing file, a
    directory in its place, and undecodable bytes all read as "no records".
    That is required, not merely tidy, because one caller runs inside the
    fail-open precheck path.

    A negative ``tail`` IS refused, because it is a caller bug rather than a
    data condition: ``lines[-(-1):]`` silently returns the OLDEST rows, the
    opposite of what every caller wants.
    """
    if tail is not None and tail < 0:
        raise ValueError(f"tail must be non-negative, got {tail}")

    if tail is not None:
        # Not lines[-tail:], at tail == 0 that is lines[-0:], the whole list.
        lines = _tail_lines(path, tail) if tail > 0 else []
    else:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except Exception:
            return []

    return [rec for rec in _parse_lines(lines) if rec.get("kind") != CANDIDATE_KIND]


def _tail_lines(path: Path, tail: int) -> list[str]:
    """The newest ``tail`` lines, reading blocks from the END of the file.

    Returns what ``text.splitlines()[-tail:]`` returns for the whole file, so
    the hook's cap (``NEAR_MISS_TAIL_LINES``, ``tail=200``) no longer costs a
    read of the entire log. The window starts just after the ``tail + 1``-th
    ASCII separator from the end, which is a character boundary and a line
    boundary, and holds at least ``tail`` whole lines. Only that window is
    decoded.

    One difference from the whole-file read: bytes that are not UTF-8 BEFORE
    the window are never seen, so they no longer blank the read. Bytes inside
    the window still read as "no records".
    """
    try:
        with path.open("rb") as f:
            end = f.seek(0, 2)
            pos = end
            data = b""
            start = 0
            while True:
                if pos == 0:
                    start = 0
                    break
                step = min(_TAIL_BLOCK, pos)
                pos -= step
                f.seek(pos)
                data = f.read(step) + data
                cuts = [m.end() for m in _ASCII_LINE_END.finditer(data)]
                if len(cuts) > tail:
                    start = cuts[-(tail + 1)]
                    break
            return data[start:].decode("utf-8").splitlines()[-tail:]
    except Exception:
        return []
