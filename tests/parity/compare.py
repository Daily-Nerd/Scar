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
    # What the difference is made of, for the scope check: for `parsed` the Scar
    # fields that differ plus which unreadable names were added or removed, for
    # `lint` the messages that appear on one side only. Empty for other aspects.
    parts: tuple = ()
    # For `parsed`: every field of the new observation, not only its difference
    # from the base case (the scope check needs the value a field holds).
    full: Any = None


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


_MISSING = object()


def _parsed_parts(old, new) -> tuple:
    """Fields that differ between two stored `parsed` values (each is the diff
    against its own base, so a missing key means "same as the base"; the base
    case itself must match, so both bases agree). Plus `unreadable_fields:name`
    for every name added or removed. A non-dict (ParseError) differs wholesale."""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return ("<parse>",)
    parts = []
    for k in sorted(set(old) | set(new)):
        if old.get(k, _MISSING) != new.get(k, _MISSING):
            parts.append(k)
    on, nn = set(old.get("unreadable_fields", [])), set(new.get("unreadable_fields", []))
    parts += [f"unreadable_fields:{n}" for n in sorted(on ^ nn)]
    return tuple(parts)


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
        full = ({k: v for k, v in new_parsed.items() if k in fields}
                if isinstance(new_parsed, dict) else None)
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
            "blocked": (old["blocked"], new["blocked"]),
            "rewrite": (old["rewrite"], new["rewrite"]),
            "roundtrip": (old["roundtrip"], new["roundtrip"]),
        }
        label = (corpus.DROPPED_ON_REWRITE if corpus.dropped_on_rewrite(old)
                 else corpus.REQUIRED_MISSING if corpus.required_missing(old)
                 else corpus.WRITER_NOT_INVERSE if corpus.writer_not_inverse(old) else "")
        for a, (o, n) in pairs.items():
            if o == n or (a == "rewrite" and rewrite_ok):
                continue
            if a == "parsed":
                parts = _parsed_parts(o, n)
            elif a == "lint":
                parts = tuple(sorted(set(o) ^ set(n)))
            else:
                parts = ()
            out.append(Diff(c.case_id, a, o, n, label if a in ("rewrite", "roundtrip") else "", parts,
                            full if a == "parsed" else None))
    return out


def scope_problems(d: Diff, case) -> list[str]:
    """Why a diff of a `change:*` case is wider than its construction says.
    Targets are the Scar fields the case's mutation aims at (corpus); the
    dependence of each aspect on a target field is the documented one
    (corpus.RECORDED_FIELDS, FIRING_FIELDS, LINT_WORDS). A diff carrying the
    content-rule label (dropped_on_rewrite) is judged by that rule instead."""
    if d.label or not case.cls.startswith("change:"):
        return []
    t = set(case.targets)
    why = f"{d.case_id} [{case.cls}] {d.aspect} outside targets {sorted(t)}"
    if d.aspect == "parsed":
        stray = [p for p in d.parts if p != "unreadable_fields"
                 and not p.startswith("unreadable_fields:") and p not in t]
        stray += [p for p in d.parts if p.startswith("unreadable_fields:")
                  and corpus.UNREADABLE_OF.get(p.split(":", 1)[1], p.split(":", 1)[1]) not in t]
        # a target that changed must have been recorded unreadable (SPEC contract:
        # a present key with nothing readable is recorded, never read as a value),
        # and a plain-text one then holds the empty value
        alias = lambda names: {corpus.UNREADABLE_OF.get(n, n) for n in names}  # noqa: E731
        old_unreadable = alias(d.old.get("unreadable_fields", [])) if isinstance(d.old, dict) else set()
        new_unreadable = alias(d.new.get("unreadable_fields", [])) if isinstance(d.new, dict) else set()
        for f in (p for p in d.parts if p in t):
            if f not in new_unreadable and f not in old_unreadable:
                stray.append(f"{f} changed but is not recorded unreadable")
        for f in new_unreadable & t & set(corpus.EMPTY_TEXT_FIELDS):
            held = (d.full or {}).get(f)
            if f not in old_unreadable and held not in ("", None):
                stray.append(f"{f} unreadable but holds {held!r}")
        return [f"{why}: {stray}"] if stray else []
    if d.aspect == "hash":
        return [] if t & set(corpus.RECORDED_FIELDS) else [why]
    if d.aspect in ("fires", "blocked"):
        return [] if t & set(corpus.FIRING_FIELDS) else [why]
    if d.aspect == "lint":
        words = [w.lower() for f in t for w in corpus.lint_words(f)]
        stray = [m for m in d.parts if not any(w in m.lower() for w in words)]
        return [f"{why}: {stray}"] if stray else []
    return []  # rewrite, roundtrip: refused or not, any target field is enough


def check(diffs, allow, cases) -> list[str]:
    """Problems with a diff set under an allow-list ([] means it passes)."""
    problems = []
    classes = {c.case_id: c.cls for c in cases}
    by_id = {c.case_id: c for c in cases}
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
        else:
            problems += scope_problems(d, by_id[d.case_id])
    for i, (glob, aspect, _r) in enumerate(allow):
        if not used[i]:
            problems.append(f"allow entry unused: ({glob!r}, {aspect!r})")
    return problems


def invariant_problems(cases, loaded, current: dict[str, dict]) -> list[str]:
    """Fail-closed rules that hold for EVERY case, whatever its class or allow
    entry (SPEC, "Reading the frontmatter"). Hand-written, from corpus.FIRING_FIELDS:

    * a scar with a field a person vouched for unreadable (id, type, title,
      severity, promoted_from, an anchor kind, the status) never fires, and when
      0.40.0 fired it the scar is listed as blocked, not silently skipped;
    * nothing fires that did not fire in 0.40.0 (a newly firing scar is the one
      outcome fail-closed exists to prevent);
    * a rewrite that is written reads back as the scar it came from, field for
      field (the writer is the exact inverse of the reader);
    * a field recorded unreadable is never held as a default or as the next
      line: that is checked per class by scope_problems, here only for firing."""
    problems = []
    snap = loaded["cases"]
    for c in cases:
        old, new = snap[c.case_id], current[c.case_id]
        parsed = new["parsed"]
        if new["fires"] and not old["fires"]:
            problems.append(f"{c.case_id}: fires now but did not in 0.40.0")
        if new["rewrite"].startswith("ok:") and new["roundtrip"]:
            problems.append(f"{c.case_id}: the written text reads back as another "
                            f"{new['roundtrip']} (the writer is not the inverse of the reader)")
        if not isinstance(parsed, dict):
            continue
        hit = sorted(set(parsed.get("unreadable_fields", [])) & set(corpus.FIRING_FIELDS))
        if not hit:
            continue
        if new["fires"]:
            problems.append(f"{c.case_id}: fires with {hit} unreadable")
        if old["fires"] and not new["blocked"]:
            problems.append(f"{c.case_id}: fired in 0.40.0, now held back with {hit} unreadable "
                            "but not listed as blocked")
    return problems
