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
from pathlib import Path

__all__ = ["CANDIDATE_KIND", "append_candidate_activity", "append_record",
           "read_candidate_activity", "read_firing_log_records"]

# The `kind` a candidate-activity row carries (#536). A row without `kind` is
# never a candidate row: a missing key is not a value.
CANDIDATE_KIND = "candidate"

_FIRING_LOG_NAME = "firing-log.jsonl"


def append_record(path: Path, record: dict) -> None:
    """THE one append for state JSONL files written here (#536): the firing
    log's two writers and the candidate-activity writer all call it, so the
    write census has one site. Creates the parent. Raises on failure; each
    caller owns its own fail-open handling."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


def append_candidate_activity(path: Path, record: dict) -> bool:
    """Append one candidate-activity row, stamped ``kind: candidate``.

    Refuses the firing log's own file: a candidate row in it shortens the
    cooldown and inflates ``stats --all-repos`` (verified on 0.40.0, #536).
    NEVER raises; a refusal or a write failure is recorded through
    ``record_hook_failure`` and reported as False."""
    try:
        if path.name == _FIRING_LOG_NAME:
            raise ValueError(f"candidate activity must not go to {_FIRING_LOG_NAME}")
        append_record(path, {**record, "kind": CANDIDATE_KIND})
        return True
    except Exception as exc:
        from .hooks import record_hook_failure  # lazy: hooks imports this module
        record_hook_failure("candidate-activity", exc)
        return False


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

    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return []

    lines = text.splitlines()
    if tail is not None:
        # Not lines[-tail:], at tail == 0 that is lines[-0:], the whole list.
        lines = lines[-tail:] if tail > 0 else []

    return [rec for rec in _parse_lines(lines) if rec.get("kind") != CANDIDATE_KIND]
