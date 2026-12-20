"""The one reader of the wall clock (#380).

"What day is it" has exactly one owner so every surface agrees and a test can
fix the date in a single place. The frame is local time of the machine running
the command: dates written into scars stay in the author's calendar and the
firing log is naive local time (SPEC section on stats windows).

Callers use `clock.today()` / `clock.now()` through the module (not
`from .clock import today`) so a test can monkeypatch the owner once.
Stdlib-only and cheap to import: hooks.py loads this on the hot path.
"""
from __future__ import annotations

import time
from datetime import datetime


def today() -> str:
    """Local date as YYYY-MM-DD."""
    return time.strftime("%Y-%m-%d")


def now() -> str:
    """Firing-log timestamp: local naive YYYY-MM-DDTHH:MM:SS."""
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def seconds_since(ts: object, *, now: str) -> int | None:
    """Signed age at a single sample of now(). Only accept the firing log's
    exact local format, never a bare date, a timezone or a partial time."""
    if not isinstance(ts, str) or len(ts) != 19:
        return None
    try:
        when = datetime.fromisoformat(ts)
    except ValueError:
        return None
    if when.isoformat() != ts:
        return None
    return int((datetime.fromisoformat(now) - when).total_seconds())


def month_index() -> int:
    """Current year*12+month in local time, derived from today()."""
    year, month, _day = today().split("-")
    return int(year) * 12 + int(month)


def age_in_days(ts: str | None) -> int | None:
    """Whole days between a log timestamp and now, or None if it can't be
    read. scar 0012: log readers need blanket guards, a corrupt ts must never
    raise out of a reporting command."""
    if not isinstance(ts, str):
        return None
    try:
        when = datetime.fromisoformat(ts)
    except (ValueError, TypeError):
        return None
    try:
        return max(0, (datetime.now(tz=when.tzinfo) - when).days)
    except (OverflowError, OSError, ValueError):
        return None
