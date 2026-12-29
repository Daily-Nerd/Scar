"""The one counter of firing-log rows, and the rollup `scar gc` keeps (#544).

`scar stats` and `scar gc` both count through `Tally`, so a row counts the same
whether it is still in the log or was trimmed. gc folds the rows it drops into
one `kind: rollup` row per repo, at the head of the same file, so a single
atomic replace moves a firing from one place to the other. SPEC.md documents
the row. Hooks never import this module: to them a rollup row is just a row
the firing-log reader drops.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime
from typing import NamedTuple

from .firing_log import (ROLLUP_KIND, call_identity, can_be_judged,
                         parse_firing_lines, split_rollup_lines)

ROLLUP_VERSION = 1
UNKNOWN_REPO = "(unknown)"

_SCAR_COUNTS = ("count", "command_count", "undated", "armed_firings",
                "armed_unknown", "violations", "violations_unmatched")
_SCAR_TIMES = ("counted_since", "last_fired")
_ROW_KEYS = frozenset({"kind", "version", "repo", "counted_since", "through",
                       "undated_rows", "last_fired", "scars", "targets", "seen"})


def repo_key(rec: dict) -> str:
    """The group a row belongs to; `--all-repos` and the rollup share it."""
    repo = rec.get("repo")
    return repo if isinstance(repo, str) and repo else UNKNOWN_REPO


def placed(ts: object) -> datetime | None:
    """When a row happened, or None when no window bound can place it."""
    if not isinstance(ts, str):
        return None
    try:
        when = datetime.fromisoformat(ts)
    except ValueError:
        return None
    return None if when.tzinfo else when


def _digest(identity: tuple) -> str:
    return hashlib.sha256(json.dumps(identity).encode("ascii")).hexdigest()


def collapse(records: list[dict], seen: set[str] = frozenset(), *,
             duplicates: dict[tuple, list[dict]] | None = None,
             deliveries: list[dict] | None = None) -> list[dict]:
    """One row per tool call (#250, firing_log.call_identity). `seen` names
    calls a rollup already counted whose later delivery is still in the log."""
    kept = []
    calls: set[tuple] = set()
    for rec in records:
        if deliveries is not None:
            deliveries.append(rec)
        key = call_identity(rec)
        if key is not None:
            if key in calls or (seen and _digest(key) in seen):
                if duplicates is not None:
                    duplicates.setdefault(key, []).append(rec)
                continue
            calls.add(key)
        kept.append(rec)
    return kept


def _add(into: dict, key, n: int) -> None:
    if n:
        into[key] = into.get(key, 0) + n


def _earliest(into: dict, key, value) -> None:
    if value is not None and (key not in into or value < into[key]):
        into[key] = value


def _may_be_a_path(rec: dict, target: str) -> bool:
    """A command firing's target is the command text, which no violation can
    join and the rollup must not keep. Rows without `anchor_kind` predate the
    field: keep what has no whitespace or sits inside the repo."""
    kind = rec.get("anchor_kind")
    if kind in ("edit", "command"):
        return kind == "edit"
    repo = rec.get("repo")
    return (not any(c.isspace() for c in target)
            or (isinstance(repo, str) and target.startswith(repo + os.sep)))


class Tally:
    """Counts for ONE repo: scar ids are per-repo integers (#137).

    Judgeability belongs to each firing, so armed counts come from the row's
    own `armed_ids`, never from today's .scars/ (#266), and a row that
    `can_be_judged` refuses is neither armed nor unknown (#571). Ids are stored
    as int: a JSON `true` has always counted as scar 1."""

    def __init__(self) -> None:
        self.counts: dict[int, int] = {}
        self.commands: dict[int, int] = {}    # of those, never judgeable (#571)
        self.undated: dict[int, int] = {}
        self.armed: dict[int, int] = {}
        self.unknown: dict[int, int] = {}
        self.violations: dict[int, int] = {}
        self.joined: dict[int, int] = {}      # violations already judged as joined
        self.since: dict[int, str] = {}
        self.last: dict[int, str] = {}
        self.fired_on: dict[tuple[int, str], str] = {}
        self.armed_first: dict[tuple[int, str], str] = {}
        self.paths: set[tuple[int, str]] = set()
        self.pending: list[tuple[int, str, str]] = []
        self.last_fired: str | None = None
        # The span of every row counted here, for windows.
        self.counted_since: str | None = None
        self.through: str | None = None
        self.undated_rows = 0

    def add(self, rec: dict) -> None:
        target, ts = rec.get("target"), rec.get("ts")
        dated = isinstance(ts, str) and bool(ts)
        sids = rec.get("scar_ids", [])
        ids = [int(s) for s in sids if isinstance(s, int)] if isinstance(sids, list) else []
        judgeable = can_be_judged(rec)
        for sid in ids:
            _add(self.counts, sid, 1)
            if not judgeable:
                _add(self.commands, sid, 1)
            if not dated:
                _add(self.undated, sid, 1)
            elif ts > self.last.get(sid, ""):
                self.last[sid] = ts
            if isinstance(target, str) and isinstance(ts, str):
                _earliest(self.fired_on, (sid, target), ts)
                if _may_be_a_path(rec, target):
                    self.paths.add((sid, target))
        if judgeable and isinstance(sids, list) and sids:
            armed = rec.get("armed_ids")
            if isinstance(armed, list):
                for a in armed:
                    if isinstance(a, int) and not isinstance(a, bool):
                        _add(self.armed, a, 1)
                        if isinstance(target, str) and isinstance(ts, str):
                            _earliest(self.armed_first, (a, target), ts)
                            if _may_be_a_path(rec, target):
                                self.paths.add((a, target))
            else:
                # Missing or malformed: unplaceable, not unarmed.
                for sid in ids:
                    _add(self.unknown, sid, 1)
        # Only a row where a scar fired moves `last_fired` (#237).
        if ids and isinstance(ts, str) and (self.last_fired is None or ts > self.last_fired):
            self.last_fired = ts
        vids = rec.get("violation_ids", [])
        vids = [int(v) for v in vids if isinstance(v, int)] if isinstance(vids, list) else []
        for vid in vids:
            _add(self.violations, vid, 1)
            if isinstance(target, str) and isinstance(ts, str):
                self.pending.append((vid, target, ts))
        if ids or vids:
            if dated:
                for sid in ids + vids:
                    _earliest(self.since, sid, ts)
            self._span(ts)

    def _span(self, ts: object) -> None:
        if placed(ts) is None:
            self.undated_rows += 1
        else:
            self._widen(ts)

    def _widen(self, ts: str) -> None:
        when = placed(ts)
        if self.counted_since is None or when < placed(self.counted_since):
            self.counted_since = ts
        if self.through is None or when > placed(self.through):
            self.through = ts

    def merge(self, other: "Tally") -> "Tally":
        for name in ("counts", "commands", "undated", "armed", "unknown",
                     "violations", "joined"):
            for key, n in getattr(other, name).items():
                _add(getattr(self, name), key, n)
        for name in ("since", "fired_on", "armed_first"):
            for key, value in getattr(other, name).items():
                _earliest(getattr(self, name), key, value)
        for sid, ts in other.last.items():
            self.last[sid] = max(ts, self.last.get(sid, ts))
        if other.last_fired is not None:
            self.last_fired = max(other.last_fired, self.last_fired or other.last_fired)
        self.paths |= other.paths
        self.pending += other.pending
        self.undated_rows += other.undated_rows
        for ts in (other.counted_since, other.through):
            if ts is not None:
                self._widen(ts)
        return self

    def settle(self, armed_first: dict[tuple[int, str], str]) -> None:
        """Judge the pending violations. V is "fired THEN violated" (#373): the
        same scar needs an ARMED firing on the same target at or before it."""
        for vid, target, ts in self.pending:
            first = armed_first.get((vid, target))
            if first is not None and first <= ts:
                _add(self.joined, vid, 1)
        self.pending = []

    def overlaps(self, lo: datetime | None, hi: datetime | None) -> bool:
        """Could a row counted here fall inside the window? When in doubt, yes."""
        if self.undated_rows:
            return True
        if self.counted_since is None:
            return False
        try:
            return not ((lo is not None and placed(self.through) < lo)
                        or (hi is not None and placed(self.counted_since) > hi))
        except TypeError:  # an aware bound against naive rows
            return True

    def to_row(self, repo: str, seen: set[str]) -> dict:
        scars = {}
        for sid in sorted(set(self.counts) | set(self.armed) | set(self.violations)):
            joined = self.joined.get(sid, 0)
            scars[str(sid)] = {
                "count": self.counts.get(sid, 0),
                "command_count": self.commands.get(sid, 0),
                "undated": self.undated.get(sid, 0),
                "armed_firings": self.armed.get(sid, 0),
                "armed_unknown": self.unknown.get(sid, 0),
                "violations": joined,
                "violations_unmatched": self.violations.get(sid, 0) - joined,
                "counted_since": self.since.get(sid), "last_fired": self.last.get(sid)}
        targets: dict[str, dict] = {}
        for sid, target in sorted(self.paths):
            targets.setdefault(target, {})[str(sid)] = [
                self.fired_on.get((sid, target)), self.armed_first.get((sid, target))]
        # "kind" first: the prefix identifies a rollup line that cannot be parsed.
        return {"kind": ROLLUP_KIND, "version": ROLLUP_VERSION, "repo": repo,
                "counted_since": self.counted_since, "through": self.through,
                "undated_rows": self.undated_rows, "last_fired": self.last_fired,
                "scars": scars, "targets": targets, "seen": sorted(seen)}


def _count(value: object) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("not a count")
    return value


def _time(value: object) -> str | None:
    if value is not None and not isinstance(value, str):
        raise ValueError("not a timestamp")
    return value


def _scar_id(text: str) -> int:
    if not re.fullmatch("-?[0-9]+", text):
        raise ValueError("not a scar id")
    return int(text)


def _from_row(row: dict) -> tuple[str, Tally, list[str]]:
    """Strict: anything this version would not have written raises."""
    if type(row["version"]) is not int or row["version"] != ROLLUP_VERSION or row.keys() != _ROW_KEYS:
        raise ValueError("unknown rollup shape")
    repo, seen = row["repo"], row["seen"]
    if not isinstance(repo, str) or not repo:
        raise ValueError("not a repo")
    if not isinstance(seen, list) or not all(isinstance(d, str) for d in seen):
        raise ValueError("not a digest list")
    tally = Tally()
    tally.undated_rows = _count(row["undated_rows"])
    tally.last_fired = _time(row["last_fired"])
    for name in ("counted_since", "through"):
        value = _time(row[name])
        if value is not None and placed(value) is None:
            raise ValueError("unplaceable span")
        setattr(tally, name, value)
    if (tally.counted_since is None) != (tally.through is None):
        raise ValueError("half a span")
    for text, entry in row["scars"].items():
        sid = _scar_id(text)
        if entry.keys() != set(_SCAR_COUNTS) | set(_SCAR_TIMES):
            raise ValueError("unknown scar entry")
        n = {name: _count(entry[name]) for name in _SCAR_COUNTS}
        _add(tally.counts, sid, n["count"])
        _add(tally.commands, sid, n["command_count"])
        _add(tally.undated, sid, n["undated"])
        _add(tally.armed, sid, n["armed_firings"])
        _add(tally.unknown, sid, n["armed_unknown"])
        _add(tally.violations, sid, n["violations"] + n["violations_unmatched"])
        _add(tally.joined, sid, n["violations"])
        _earliest(tally.since, sid, _time(entry["counted_since"]))
        if _time(entry["last_fired"]) is not None:
            tally.last[sid] = entry["last_fired"]
    for target, by_scar in row["targets"].items():
        for text, pair in by_scar.items():
            key = (_scar_id(text), target)
            fired, armed = pair
            _earliest(tally.fired_on, key, _time(fired))
            _earliest(tally.armed_first, key, _time(armed))
            tally.paths.add(key)
    return repo, tally, seen


class Rolled:
    """Every rollup row of one log, merged by repo."""

    def __init__(self, lines: list[bytes] = ()) -> None:
        self.repos: dict[str, Tally] = {}
        self.seen: set[str] = set()
        self.unreadable = 0
        self.load(lines)

    def load(self, lines: list[bytes]) -> None:
        for line in lines:
            try:
                repo, tally, seen = _from_row(json.loads(line.decode("utf-8")))
            except Exception:  # scar 0012: any shape; counted, never guessed
                self.unreadable += 1
                continue
            self.repos.setdefault(repo, Tally()).merge(tally)
            self.seen.update(seen)


class Folded(NamedTuple):
    lines: list[bytes] | None     # the new file, None when nothing changes
    dropped: int
    firings: int                  # scar-firings newly moved into the rollup
    unreadable: int


def fold(lines: list[bytes], keep: int) -> Folded:
    """Trim a firing log to its newest `keep` lines, counting what goes.

    Rollup rows are not lines of the log: they are merged, never trimmed. With
    a rollup row this version cannot read, nothing is trimmed at all, because
    judging violations without its counts would be a guess."""
    rollup_lines, ordinary = split_rollup_lines(lines)
    rolled = Rolled(rollup_lines)
    cut = len(ordinary) - keep
    if rolled.unreadable or cut <= 0:
        return Folded(None, 0, 0, rolled.unreadable)

    old, new = parse_firing_lines(ordinary[:cut]), parse_firing_lines(ordinary[cut:])
    going = collapse(old, rolled.seen)

    def group(records: list[dict]) -> dict[str, Tally]:
        out = {repo: Tally().merge(t) for repo, t in rolled.repos.items()}
        for rec in records:
            out.setdefault(repo_key(rec), Tally()).add(rec)
        return out

    # Judged against the whole log: a firing that stays can precede, in time,
    # a violation that goes.
    context = group(collapse(old + new, rolled.seen))
    tallies = group(going)

    # A later delivery of a folded call stays in the log: remember it.
    folded_calls = rolled.seen | {_digest(k) for r in going if (k := call_identity(r))}
    seen: dict[str, set[str]] = {}
    for rec in new:
        key = call_identity(rec)
        if key is not None and (digest := _digest(key)) in folded_calls:
            seen.setdefault(repo_key(rec), set()).add(digest)

    rows = []
    for repo in sorted(tallies.keys() | seen.keys()):
        tally = tallies.setdefault(repo, Tally())
        tally.settle(context[repo].armed_first if repo in context else {})
        rows.append(json.dumps(tally.to_row(repo, seen.get(repo, set()))).encode("ascii"))
    before = sum(sum(t.counts.values()) for t in rolled.repos.values())
    after = sum(sum(t.counts.values()) for t in tallies.values())
    return Folded(rows + ordinary[cut:], cut, after - before, 0)
