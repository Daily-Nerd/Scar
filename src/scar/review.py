"""Firing-count review triggers (#274).

A scar firing once is a reminder. A scar firing repeatedly is a different
fact: the guarded code is not being protected, it is being stepped around.
`scar stats` already counts firings; this module is the layer that turns a
count into a flag on the scar itself, where a maintainer actually looks.

Scope, deliberately narrow: this reports. It never archives, challenges or
rewrites a scar, and never moves a status (ADR-4).
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

# Per-type defaults, applied when a scar carries no explicit
# `expires.review_after_firings`.
#
# landmine (10): a landmine fires because you are touching coupled code. Ten
#   firings without a revision means the coupling is live and load-bearing,
#   either fix it or write down why it stays.
# fence (15): a fence fires because a file is being edited, and a hot file
#   trips it for reasons that say nothing about the fence itself. Higher bar.
# deadend (0): disabled. A deadend is history. Being reminded of history
#   carries no obligation, so an accumulating count would be pure noise.
DEFAULT_THRESHOLDS = {"landmine": 10, "fence": 15, "deadend": 0}


@dataclass
class FiringReview:
    """One scar whose firing count has crossed its review threshold."""
    scar_id: int
    type: str
    title: str
    file: str                # repo-relative path
    count: int
    threshold: int
    since: str | None        # last-revision ts; None = count is LIFETIME
    undated: int = 0         # firings excluded because the row carried no ts
    folded_unplaced: int = 0  # gc rollup firings on both sides of `since`

    def reason(self) -> str:
        window = (f"since its last revision ({self.since[:10]})"
                  if self.since else "over its whole recorded history")
        text = (f"fired {self.count} times {window}, threshold {self.threshold}"
                ", either the guarded code merits the fix, or the scar merits"
                " revision or archive")
        if self.since is None:
            text += " (no revision point found, so this is a lifetime count)"
        if self.undated:
            text += f"; {self.undated} undated firing(s) could not be placed"
        if self.folded_unplaced:
            text += (f"; up to {self.folded_unplaced} more trimmed by scar gc could "
                     "not be placed, so the count is a floor")
        return text


def threshold_for(scar) -> int:
    """The firing threshold in force for one scar. 0 disables escalation.

    An explicit field always wins, including an explicit 0, that is how an
    author opts a specific landmine out without touching the defaults.
    """
    explicit = getattr(scar, "review_after_firings", None)
    if explicit is not None:
        return explicit
    return DEFAULT_THRESHOLDS.get(scar.type, 0)


def last_revised(repo: Path, rel_paths: list[str]) -> dict[str, str]:
    """repo-relative path -> timestamp of the last commit touching it.

    Timestamps are rendered in LOCAL time with no offset, matching exactly the
    `%Y-%m-%dT%H:%M:%S` shape the firing-log writer produces. This is the whole
    reason for `--date=format-local:` rather than `%cI`: the log writes naive
    local time, so comparing it against an offset-bearing ISO string is a
    string comparison between two different clocks, and it silently shifts the
    window by the UTC offset.

    A path missing from the result has no known revision point (untracked, or
    no git history). Callers MUST treat that as unknown, never as epoch zero:
    a scar whose reset point cannot be found should report a lifetime count
    and say so, not report a since-revision count it did not compute.
    """
    if not rel_paths:
        return {}
    proc = subprocess.run(
        ["git", "-C", str(repo), "log", "--format=%x01%cd",
         "--date=format-local:%Y-%m-%dT%H:%M:%S", "--name-only", "--"] + rel_paths,
        capture_output=True, text=True)
    if proc.returncode != 0:
        return {}
    wanted = set(rel_paths)
    out: dict[str, str] = {}
    current = ""
    for line in proc.stdout.splitlines():
        if line.startswith("\x01"):
            current = line[1:].strip()
            continue
        path = line.strip()
        # git log walks newest-first, so the FIRST sighting of a path is its
        # most recent commit. Later (older) sightings must not overwrite it.
        if path and current and path in wanted and path not in out:
            out[path] = current
    return out


def firing_timestamps(records: list[dict], repo_key: str) -> tuple[dict[int, list[str]], dict[int, int]]:
    """(scar id -> firing timestamps, scar id -> undated firing count).

    Counts the SAME rows `scar stats` counts, precheck injection rows, keyed
    on `scar_ids`, so the two surfaces can never disagree about what the word
    "firing" means. Violation rows are not firings and are not counted here.

    Records are tolerated in any shape: this log is written best-effort from a
    fail-open hook and any JSON value can appear on a line (landmine #12).
    """
    dated: dict[int, list[str]] = {}
    undated: dict[int, int] = {}
    for rec in records:
        if not isinstance(rec, dict) or rec.get("repo") != repo_key:
            continue
        sids = rec.get("scar_ids")
        if not isinstance(sids, list):
            continue
        ts = rec.get("ts")
        for sid in sids:
            if not isinstance(sid, int):
                continue
            if isinstance(ts, str) and ts:
                dated.setdefault(sid, []).append(ts)
            else:
                undated[sid] = undated.get(sid, 0) + 1
    return dated, undated


def _folded_since(rolled, sid: int, since: str) -> tuple[int, int]:
    """(rollup firings dated at or after `since`, ones that cannot be split).
    The rollup holds only the first and last time per scar."""
    dated = rolled.counts.get(sid, 0) - rolled.undated.get(sid, 0)
    if not dated or rolled.last.get(sid, "") < since:
        return 0, 0
    if rolled.since.get(sid, "") >= since:
        return dated, 0
    return 0, dated


def firing_reviews(store, records: list[dict], rolled=None) -> list[FiringReview]:
    """Every firing scar whose count has crossed its threshold, worst first.

    Only firing scars are considered: an archived scar does not inject, so
    archiving is how a maintainer clears one of these without editing it.

    `rolled` (tally.Rolled) holds what scar gc trimmed (#544). It joins a
    lifetime count. Since a revision it joins only when it falls entirely on
    one side; otherwise the count is a floor and the review says so.
    """
    repo_key = str(store.root)
    dated, undated = firing_timestamps(records, repo_key)
    folded = rolled.repos.get(repo_key) if rolled else None
    if not dated and not undated and not folded:
        return []

    scars = [(f, s) for f, s in store.firing() if s.id is not None]
    rels = [str(f.relative_to(store.root)) for f, _s in scars]
    revised = last_revised(store.root, rels)

    out: list[FiringReview] = []
    for (f, scar), rel in zip(scars, rels):
        threshold = threshold_for(scar)
        if threshold <= 0:
            continue
        since = revised.get(rel)
        stamps = dated.get(scar.id, [])
        if since is None:
            # No reset point: report the lifetime count, INCLUDING undated
            # rows, with no cutoff to place them against, they are not
            # ambiguous, they simply count.
            count = len(stamps) + undated.get(scar.id, 0)
            unplaced = unsplit = 0
            if folded:
                count += folded.counts.get(scar.id, 0)
        else:
            # Naive-local on both sides, so plain string comparison is a
            # chronological comparison. See last_revised.
            count = sum(1 for t in stamps if t >= since)
            unplaced = undated.get(scar.id, 0)
            unsplit = 0
            if folded:
                after, unsplit = _folded_since(folded, scar.id, since)
                count += after
                unplaced += folded.undated.get(scar.id, 0)
        if count >= threshold:
            out.append(FiringReview(
                scar_id=scar.id, type=scar.type, title=scar.title, file=rel,
                count=count, threshold=threshold, since=since, undated=unplaced,
                folded_unplaced=unsplit))
    out.sort(key=lambda r: (-(r.count - r.threshold), r.scar_id))
    return out


def candidate_activity(store, rows: list[dict], pending: list, cfg,
                       breadth_of=None, *, measured: bool = True) -> list[dict]:
    """One entry per pending candidate, zero included (#536).

    `matched` is the number of shared-matcher matches recorded for the
    candidate's CURRENT anchors on this machine: a floor (older hooks and
    gc'd rows are missing), and a match on any runtime, never a firing
    (Windsurf logs an active scar only when it blocks). Rows recorded
    against earlier anchors are reported apart as `earlier_anchor_rows`, so
    narrowing an anchor restarts the count. A candidate without rows is a
    real zero when `measured`. `measured` is decided by the caller that reads
    the log (False when Scar writes no state on this machine) and passed in:
    then `matched` and `over_threshold` are null and `not_measured` says why,
    because a zero there would be indistinguishable from a quiet candidate.
    The key is absent when measured.

    Only status `candidate` files are listed: amendments, archived and
    unparseable ones are not. Rows for another repo, or for a removed
    candidate, are ignored. `cfg` None (unreadable config) gives a null
    threshold, not a guess. `breadth_of(scar, rel)` supplies the coverage
    list or None; this module does no git. Rows are tolerated in any shape
    (landmine #12)."""
    from .match import anchor_fingerprint
    from .model import ParseError
    from .store import read_scar

    repo_key = str(store.root)
    from .firing_log import call_identity

    seen: dict[tuple[str, str], list[str]] = {}    # (file, fingerprint) -> ts list
    one_call: set[tuple] = set()
    for rec in rows:
        if not isinstance(rec, dict) or rec.get("repo") != repo_key:
            continue
        # One tool call reaching Scar through two hook channels (#250) is one
        # match; a row with no call identity is never merged.
        ident = call_identity(rec)
        if ident is not None:
            if ident in one_call:
                continue
            one_call.add(ident)
        entries = rec.get("candidates")
        if not isinstance(entries, list):
            continue
        ts = rec.get("ts")
        for ent in entries:
            if not isinstance(ent, dict):
                continue
            file, fp = ent.get("file"), ent.get("anchors")
            if isinstance(file, str) and isinstance(fp, str):
                seen.setdefault((file, fp), []).append(ts if isinstance(ts, str) else "")

    threshold = None if cfg is None else cfg.candidate_review_after_matches
    out = []
    for path in pending:
        try:
            scar = read_scar(path)
        except (ParseError, OSError):
            continue
        if scar.status != "candidate":
            continue
        file = f"candidates/{path.name}"
        fp = anchor_fingerprint(scar)
        current = [t for t in seen.get((file, fp), []) if t]
        earlier = sum(len(v) for (f, a), v in seen.items() if f == file and a != fp)
        matched = len(seen.get((file, fp), []))
        entry = {
            "file": file,
            "matched": matched,
            "first_seen": min(current) if current else None,
            "last_seen": max(current) if current else None,
            "earlier_anchor_rows": earlier,
            "threshold": threshold,
            "over_threshold": (None if threshold is None
                               else threshold > 0 and matched >= threshold),
            "breadth": (None if breadth_of is None
                        else breadth_of(scar, store.rel(path))),
        }
        if not measured:
            entry.update(matched=None, first_seen=None, last_seen=None,
                         earlier_anchor_rows=None, over_threshold=None,
                         not_measured="no_state")
        out.append(entry)
    return out
