"""Machine-state garbage collection (#115).

Posture is the feature: machine state (``~/.scar/state/``, or
``SCAR_STATE_DIR``, regenerable, one process's local bookkeeping) is
something gc ACTS on. Repo state (``.scars/``, human-gated knowledge) is
something gc REPORTS on and never touches, same ethos as promote/reanchor:
only humans mutate ``.scars/``. Every function below that reads ``.scars/``
opens files with ``read_text`` / ``stat`` only; the structural guarantee test
(``test_gc_never_mutates_scars_dir`` in ``tests/test_gc.py``) hashes the
directory before and after every entry point runs and asserts nothing moved.

Callers resolve the state dir / firing-log / fp-log paths via
``state.state_dir()`` / ``hooks.firing_log_path()`` /
``hooks.fp_log_path()`` (the ``SCAR_STATE_DIR`` override lives there,
once, module docstring's contract) and pass plain ``Path``s in here, this
module has no opinion on where state lives, only on what to do with it.
"""

from __future__ import annotations

import time
from pathlib import Path

from .atomic import atomic_write_text
from .firing_log import read_state_lines
from .store import ScarStore
from .tally import Folded, fold

MARKER_GLOB = "drafted-*"
SECONDS_PER_DAY = 86400


def prune_markers(state_dir: Path, days: int, *, dry_run: bool = False) -> list[Path]:
    """Delete stop-drafter ``drafted-<session>`` markers (hooks.py ~194/208)
    whose mtime is older than ``days``. A marker exactly ``days`` old is kept
    ("older than N days" is exclusive, matching the issue wording). Missing
    state dir is a no-op. ``dry_run`` computes the same removal set without
    deleting anything.
    """
    if not state_dir.is_dir():
        return []
    cutoff = time.time() - days * SECONDS_PER_DAY
    removed = []
    for marker in sorted(state_dir.glob(MARKER_GLOB)):
        try:
            mtime = marker.stat().st_mtime
        except OSError:
            continue
        if mtime < cutoff:
            removed.append(marker)
            if not dry_run:
                try:
                    marker.unlink()
                except OSError:
                    pass
    return removed


def truncate_firing_log(path: Path, max_entries: int, *, dry_run: bool = False) -> int:
    """Keep only the newest ``max_entries`` lines of the firing log (#106),
    dropping the rest. Returns the number of lines dropped (0 if the log is
    absent or already at/under ``max_entries``, pure no-op, nothing is
    opened for writing in that case).

    Tail-by-line, not tail-by-record: lines are never JSON-parsed here, so a
    malformed line still counts toward the total and truncation still works.
    The log is read as BYTE lines (``firing_log.read_state_lines``) and the
    kept lines are written back unchanged, so a line with an undecodable byte
    neither stops the truncation nor gets altered; a raw U+2028 inside a row
    is part of that row, not a line break.

    Atomic: the replacement goes through ``atomic_write_text`` (temp file in
    the same directory, then ``os.replace``), so a reader never observes a
    partially-written file and no temp file lingers. A row appended between
    the read and the replace is lost. The firing log goes through
    ``compact_firing_log``, which also keeps the counts.
    """
    if not path.exists():
        return 0
    lines = read_state_lines(path)
    if len(lines) <= max_entries:
        return 0
    dropped = len(lines) - max_entries
    if dry_run:
        return dropped

    keep = lines[-max_entries:] if max_entries > 0 else []
    # surrogateescape on both ends carries undecodable bytes through unchanged
    text = b"\n".join(keep).decode("utf-8", "surrogateescape") + "\n" if keep else ""
    atomic_write_text(path, text, errors="surrogateescape")
    return dropped


_ATTEMPTS = 5


def compact_firing_log(path: Path, max_entries: int, *,
                       dry_run: bool = False) -> tuple[Folded, bool]:
    """Trim the firing log as ``truncate_firing_log`` does, but first fold the
    dropped rows into the rollup rows at its head (#544, ``tally.fold``). Rows
    and rollup land in one atomic replace, so a crash leaves a firing counted
    exactly once.

    Hooks append without a lock. If the file changed between the read and the
    swap, the pass starts again; a row appended between that last check and the
    swap is still lost. Returns (outcome, busy): busy means the file never held
    still and nothing was written."""
    def stamp() -> tuple[int, int, int]:
        st = path.stat()
        return st.st_ino, st.st_size, st.st_mtime_ns

    for _ in range(_ATTEMPTS):
        if not path.exists():
            break
        before = stamp()
        folded = fold(read_state_lines(path), max_entries)
        if folded.lines is None or dry_run:
            return folded, False
        text = b"".join(line + b"\n" for line in folded.lines)
        if atomic_write_text(path, text.decode("utf-8", "surrogateescape"),
                             errors="surrogateescape",
                             only_if=lambda: stamp() == before):
            return folded, False
    else:
        return Folded(None, 0, 0, 0), True
    return Folded(None, 0, 0, 0), False


def candidate_ages(store: ScarStore) -> list[dict]:
    """Candidate funnel report: name + age in days (from file mtime),
    oldest-first. STRICTLY read-only, never writes to ``.scars/``."""
    now = time.time()
    entries = []
    amending = {p.name for p in store.pending_amendments()}
    for p in store.pending_candidates():
        try:
            age_days = (now - p.stat().st_mtime) / SECONDS_PER_DAY
        except OSError:
            continue
        entries.append({"name": p.name, "age_days": round(age_days, 1),
                        "amendment": p.name in amending})
    entries.sort(key=lambda e: -e["age_days"])
    return entries


def _count_lines(path: Path) -> int:
    return len(read_state_lines(path))


def fp_log_report(store: ScarStore, path: Path) -> dict:
    """Presence/size/line-count of the false-positive log at ``path`` (the
    caller passes ``hooks.fp_log_path(store)``, #341): the drafter-precision
    escape hatch the drafter and draft-check prompts point agents at.
    Instrument data for the drafter-precision watch item: reported, never
    auto-cleaned, never written to here.

    ``legacy`` is the pre-#341 in-repo file, reported so a human can move it
    (gc never moves anything out of ``.scars/``); ``None`` when absent."""
    report = {"present": False, "size": 0, "lines": 0, "path": str(path),
              "legacy": _legacy_fp_log(store)}
    if not path.is_file():
        return report
    report["present"] = True
    try:
        report["size"] = path.stat().st_size
        report["lines"] = _count_lines(path)
    except (OSError, ValueError):
        pass
    return report


# TODO(#341): drop the legacy read one release after 0.25.x. Until then the
# old in-repo location is reported (with a move hint) but never read as the log.
LEGACY_FP_LOG = Path("candidates") / "fp-log.txt"


def _legacy_fp_log(store: ScarStore) -> dict | None:
    old = store.scars_dir / LEGACY_FP_LOG
    if not old.is_file():
        return None
    try:
        lines = _count_lines(old)
    except (OSError, ValueError):
        lines = 0
    return {"path": str(old), "lines": lines}
