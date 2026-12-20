"""Session-based holdout counts from the selected firing-log rows (#563).

An experiment counts a suppressed match even though it was never shown.
Its unit of assignment is a session. Existing compliance uses the history
of showings on a target, so the two joins deliberately remain independent.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from . import clock
from .firing_log import holdout_entries


_LIMITS = (
    "With a small number of sessions, violation rates are descriptive only. "
    "A study of one-line hints may find a large, fast checking response or "
    "no large effect. A smaller effect can go undetected. Not measurable is a "
    "valid result. Conclusions do not extend to full-body reminders, other "
    "scars, manual lookups or Windsurf."
)
_VERDICT = object()


@dataclass
class _Plan:
    """All scars in one experiment must agree on the pin and assignment rule."""
    pins: set[str] = field(default_factory=set)
    shares: set[float] = field(default_factory=set)
    versions: set[str] = field(default_factory=set)
    missing_pin: bool = False

    def record(self, entry: dict) -> None:
        self.shares.add(entry["share"])
        self.versions.add(entry["assign"])
        pin = entry["prereg_sha256"]
        if pin is None:
            self.missing_pin = True
        else:
            self.pins.add(pin)

    def report(self, digest: str | None) -> dict:
        ok = None
        if self.missing_pin or len(self.pins) != 1:
            ok = False
        elif digest is not None:
            ok = digest in self.pins
        return {"assign": next(iter(self.versions)) if len(self.versions) == 1 else None,
                "share": next(iter(self.shares)) if len(self.shares) == 1 else None,
                "prereg_sha256": sorted(self.pins), "prereg_ok": ok}


def _ids(value: object) -> set[int]:
    return {i for i in value if type(i) is int and i > 0} if isinstance(value, list) else set()


def _actor(row: dict) -> tuple | None:
    runtime, session = row.get("runtime"), row.get("session_key")
    if not isinstance(runtime, str) or not runtime:
        return None
    if "session_key" in row and not (
            isinstance(session, str) and re.fullmatch("[0-9a-f]{64}", session)):
        return None
    return runtime, session


def _call(row: dict) -> tuple | None:
    """Host call ids are reusable across sessions. Demotions can change on retry."""
    edit, target = row.get("edit_id"), row.get("target")
    actor = _actor(row)
    if actor and isinstance(target, str) and target and isinstance(edit, str) and edit:
        return row["repo"], actor, edit, target, row.get("verdict_observed") is True
    return None


def _receipts(row: dict) -> Iterator[tuple[tuple | None, dict]]:
    """Windsurf has no call id. Only a repeated suppression of the same
    scar and target is a retry. A fresh match can share its row."""
    if row.get("runtime") == "windsurf" and "verdict_observed" not in row:
        actor = _actor(row)
        target = row.get("target")
        entries = holdout_entries(row, allow_missing_pin=True)
        if actor and actor[1] and isinstance(target, str) and target and entries:
            for sid, entry in entries.items():
                key = None
                if entry and entry["arm"] == "held_out":
                    key = (row["repo"], actor, target, sid, entry["experiment"])
                yield key, {**row, "holdout": {str(sid): entry}}
            return
    yield _call(row), row


def holdout_deliveries(
        records: list[dict], in_window: Callable[[dict], bool],
) -> dict[str, list[list[dict]]]:
    """Apply the report window to the first receipt of each experimental call.

    Retain every copy to detect disagreement, even if a retry landed outside
    the window. This also covers a repeated Windsurf suppression after its
    bounded on-disk retry state expired.
    """
    # Avoid indexing the entire history of repositories without an experiment.
    studied = {row["repo"] for row in records if isinstance(row.get("repo"), str)
               and row["repo"] and holdout_entries(row)}
    if not studied:
        return {}
    by_repo = defaultdict(list)
    seen = {}
    for row in records:
        if not isinstance(row.get("repo"), str) or row["repo"] not in studied:
            continue
        for key, receipt in _receipts(row):
            if key is not None and key in seen:
                seen[key].append(receipt)
                continue
            copies = [receipt]
            if key is not None:
                seen[key] = copies
            if in_window(receipt):
                by_repo[receipt["repo"]].append(copies)
    return by_repo


def _scope(actor: tuple, row: dict, sid: int) -> tuple | None:
    runtime, session = actor
    if session:
        return runtime, session, sid
    # An unassigned observation can join only its own exact edit.
    if _call(row):
        return runtime, (row["edit_id"], row["target"]), sid
    return None


def _precheck(copies: list[dict]):
    """Distinguish an absent map, an explicit empty one and a bad entry."""
    measured = 0
    assignments = defaultdict(list)
    legacy = set()
    shown = set()
    conflicts = set()
    for row in copies:
        if "verdict_observed" in row or "violation_ids" in row:
            continue
        # A second hook on an older version can still show a reminder
        # the experimental hook withheld. It cannot be a control.
        visible = _ids(row.get("scar_ids"))
        shown.update(visible)
        entries = holdout_entries(row, allow_missing_pin=True)
        if entries is None:
            # Recording armed firings predates recording anchor_kind.
            legacy.update(_ids(row.get("armed_ids")))
        elif row.get("anchor_kind") in ("edit", "command"):
            measured += 1
            armed = _ids(row.get("armed_ids"))
            for sid, entry in entries.items():
                assignments[sid].append(entry)
                if entry:
                    delivered = entry["arm"] != "held_out"
                    if ((sid in visible) != delivered
                            or (sid in armed) != (delivered and entry["armed"])):
                        conflicts.add(sid)
    for sid in shown:
        if any(e and e["arm"] == "held_out" for e in assignments.get(sid, ())):
            conflicts.add(sid)
    return measured, assignments, legacy, conflicts


def _join_violations(timeline: list, counts: dict) -> None:
    """Attribute once to an earlier unambiguous exposure in this session.

    Log order breaks same-second ties. Conflicting arms, studies or deliveries
    make subsequent verdicts ambiguous without erasing earlier observations.
    """
    earlier = {}
    for _, key, exposure in sorted(timeline, key=lambda event: event[0]):
        if exposure is _VERDICT:
            if earlier.get(key):
                study, arm = earlier[key]
                counts[study, key[-1]][arm, "V"] += 1
        elif earlier.setdefault(key, exposure) != exposure:
            earlier[key] = None


def _repo_counts(repo: str, deliveries: list[list[dict]], digest: str | None):
    plans = defaultdict(_Plan)
    counts = defaultdict(Counter)
    unknown = Counter()
    timeline = []

    for index, copies in enumerate(deliveries):
        first = copies[0]
        actor = _actor(first)
        ts = clock.parse_timestamp(first.get("ts"))
        when = (ts, index) if ts is not None else None
        if first.get("verdict_observed") is True:
            if when and actor:
                for sid in {i for row in copies for i in _ids(row.get("violation_ids"))}:
                    key = _scope(actor, first, sid)
                    if key:
                        timeline.append((when, key, _VERDICT))
            continue

        measured, assignments, legacy, conflicts = _precheck(copies)
        if not measured:
            unknown.update(legacy)
        for sid, entries in assignments.items():
            for entry in entries:
                if entry is not None:
                    plans[entry["experiment"]].record(entry)
                    counts[entry["experiment"], sid]  # unarmed matches still identify the study
            key = _scope(actor, first, sid) if actor else None
            entry = entries[0]
            if (not actor or entry is None or len(entries) != measured
                    or any(other != entry for other in entries)
                    or entry["prereg_sha256"] is None
                    or sid in conflicts
                    or (entry["arm"] == "unassigned") != (actor[1] is None)):
                if any(other is None or other["armed"] for other in entries):
                    studies = {other["experiment"] for other in entries if other}
                    if not studies:
                        unknown[sid] += 1
                    for study in studies:
                        counts[study, sid]["arm_unknown"] += 1
                    if when and key:
                        timeline.append((when, key, None))
                continue
            if not entry["armed"]:
                continue
            study, arm = entry["experiment"], entry["arm"]
            counts[study, sid][arm, "F"] += 1
            if when and key:
                timeline.append((when, key, (study, arm)))

    _join_violations(timeline, counts)
    for (study, sid), totals in sorted(counts.items()):
        groups = {arm: {name: totals[arm, name] for name in ("F", "V")}
                  for arm in ("treated", "held_out", "unassigned")}
        yield {"repo": repo, "id": sid, "experiment": study, **plans[study].report(digest),
               "unassigned": groups.pop("unassigned"), "arms": groups,
               "arm_unknown": unknown[sid] + totals["arm_unknown"]}


def holdout_block(by_repo: dict, repos: list[str], digest: str | None = None) -> dict:
    per_scar = [item for repo in repos for item in _repo_counts(repo, by_repo.get(repo, ()), digest)]
    block = {"active": bool(per_scar), "per_scar": per_scar}
    if per_scar:
        block["limits"] = _LIMITS
    return block
