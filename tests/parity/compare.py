"""Judge current observations against the 0.40.0 snapshot (#532). Pure logic."""
from __future__ import annotations

import fnmatch
import hashlib
import sys
from pathlib import Path
from typing import Any, NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import corpus  # noqa: E402  (stdlib-only, beside this file)


class Diff(NamedTuple):
    case_id: str
    aspect: str
    old: Any
    new: Any
    # An allow-list class a content rule gives THIS diff (never the case): see
    # corpus.dropped_on_rewrite. Empty means the case's own class applies.
    label: str = ""


REFUSAL = "EXC:UnreadableValue"


def rewrite_outcome_ok(old: str, new: str) -> bool:
    """The one rule of the `rewrite` aspect (criterion 4): a 0.40.0 rewrite that
    raised may become the documented clean refusal (UnreadableValue); every
    other outcome must match exactly. An exception that becomes `ok`, or an
    `ok` that becomes a refusal, is a diff and needs an allow entry."""
    return old == new or (old.startswith("EXC:") and new == REFUSAL)


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def stale(cases, loaded) -> list[str]:
    """Why the snapshot no longer describes the corpus ([] when it does)."""
    problems = []
    snap = loaded["cases"]
    ids = [c.case_id for c in cases]
    if ids != list(snap):
        problems.append(
            f"case ids differ: only in corpus {sorted(set(ids) - set(snap))[:5]}, "
            f"only in snapshot {sorted(set(snap) - set(ids))[:5]}")
    for c in cases:
        row = snap.get(c.case_id)
        if row is not None and row["text_hash"] != text_hash(c.text):
            problems.append(f"{c.case_id}: text hash changed")
    return problems


def diff(cases, loaded, current: dict[str, dict]) -> list[Diff]:
    """Every aspect of every case where `current` differs from the snapshot.
    `parsed` is compared as a diff against the base case, on the snapshot's
    own field list."""
    snap = loaded["cases"]
    fields = loaded["header"]["fields"]
    base_now = current["base"]["parsed"] if "base" in current else None
    out: list[Diff] = []
    for c in cases:
        old, new = snap[c.case_id], current[c.case_id]
        new_parsed = new["parsed"]
        if isinstance(new_parsed, dict):
            # the base case is stored whole, every other case as its diff
            # against the base (observe.parsed_diff is the one definition)
            keep = {k: v for k, v in new_parsed.items() if k in fields}
            base_keep = ({k: v for k, v in base_now.items() if k in fields}
                         if isinstance(base_now, dict) else None)
            new_parsed = keep if c.case_id == "base" else (
                {k: v for k, v in keep.items() if base_keep is None or base_keep.get(k) != v})
        rewrite_ok = rewrite_outcome_ok(old["rewrite"], new["rewrite"])
        pairs = {
            "parsed": (old["parsed"], new_parsed),
            "hash": (old["hash"], new["hash"]),
            "lint": (old["lint"], new["lint"]),
            "fires": (old["fires"], new["fires"]),
            "rewrite": (old["rewrite"], new["rewrite"]),
        }
        label = corpus.DROPPED_ON_REWRITE if corpus.dropped_on_rewrite(old) else ""
        out += [Diff(c.case_id, a, o, n, label if a == "rewrite" else "")
                for a, (o, n) in pairs.items()
                if o != n and not (a == "rewrite" and rewrite_ok)]
    return out


def check(diffs, allow, cases) -> list[str]:
    """Problems with a diff set under an allow-list ([] means it passes)."""
    problems = []
    classes = {c.case_id: c.cls for c in cases}
    preserve = sorted({c.cls for c in cases if c.cls.startswith("preserve:")})
    used = [False] * len(allow)
    for i, (glob, _aspect, reason) in enumerate(allow):
        if not reason.strip():
            problems.append(f"allow entry {i} ({glob}) has no reason")
        hit = [p for p in preserve if fnmatch.fnmatchcase(p, glob)]
        if hit:
            problems.append(f"allow entry {glob!r} matches preserve class {hit[0]}")
    for d in diffs:
        cls = d.label or classes[d.case_id]
        match = [i for i, (glob, aspect, _r) in enumerate(allow)
                 if aspect == d.aspect and fnmatch.fnmatchcase(cls, glob)]
        for i in match:
            used[i] = True
        if not match:
            problems.append(f"diff not allowed: {d.case_id} [{cls}] {d.aspect}: "
                            f"{d.old!r} -> {d.new!r}")
    for i, (glob, aspect, _r) in enumerate(allow):
        if not used[i]:
            problems.append(f"allow entry unused: ({glob!r}, {aspect!r})")
    return problems
