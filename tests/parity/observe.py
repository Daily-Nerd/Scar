"""What the parity harness observes about one scar text (#532).

One function owns the observation, and it runs unchanged against the released
0.40.0 wheel (to make the snapshot) and against this checkout (to judge it).
It may only use API that both have. Aspects:

  parsed   every Scar field the 0.40.0 dataclass has, as a JSON value
  hash     record_hash, None without an id, "EXC:<class>" if it raises
  lint     sorted "level:message" strings from lint_text (symbols pinned off)
  fires    whether store.scan() would inject the scar
  blocked  whether store.scan() lists a scar that parsed as broken (0.40.0 had no
           such state, so it is always False there)
  rewrite  a stamped `note: ...` appended through with_evidence_note (the real
           note builder, renames.format_rename_note) then check_active_rewrite:
           "ok:<hash>" or "EXC:<class>"
  roundtrip the Scar fields whose value changed between the scar and the text
           written back (None when the write was refused): the writer is the
           exact inverse of the reader when this is []
"""
from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
from pathlib import Path

TODAY = "2026-12-17"
ASPECTS = ("parsed", "hash", "lint", "fires", "blocked", "rewrite", "roundtrip")


@contextlib.contextmanager
def pinned():
    """symbols_available() False: lint output must not depend on the optional
    [symbols] extra, or the same corpus would snapshot differently per machine."""
    from scar import symbols

    real = symbols.symbols_available
    symbols.symbols_available = lambda: False
    try:
        yield
    finally:
        symbols.symbols_available = real


def scar_fields() -> list[str]:
    from scar.model import Scar

    return [f.name for f in dataclasses.fields(Scar)]


def _listing(text: str, workdir: Path) -> tuple[bool, bool]:
    """(fires, held back as broken) as the store the hooks use reports them: one
    `store.scan()` over a store holding just this scar. Judging the listing, not
    a property of the parsed scar, is what makes a reverted `scan()` visible."""
    import shutil

    from scar.store import ScarStore

    root = workdir / "store"
    shutil.rmtree(root, ignore_errors=True)
    (root / ".scars").mkdir(parents=True)
    (root / ".scars" / "0007-x.md").write_bytes(text.encode("utf-8"))
    firing, broken = ScarStore(root=root, scars_dir=root / ".scars").scan()
    return bool(firing), bool(broken)


def _roundtrip(text: str, new: str, fields: list[str]) -> list[str]:
    from scar.model import parse_scar_text

    before, after = parse_scar_text(text), parse_scar_text(new)
    changed = []
    for name in fields:
        if name in ("unreadable_fields", "amends_raw"):
            continue
        x, y = getattr(before, name), getattr(after, name)
        if name == "evidence":
            y = y[:len(x)]  # the appended note is the point of the write
        elif name == "body":
            x, y = x.strip(), y.strip()
        if x != y:
            changed.append(name)
    return sorted(changed)


def _without_note(written: str) -> str:
    """The rewritten text without the line the rewrite appended. 0.40.0 wrote that
    note wrapped in a quote pair and the writer now holds evidence as the value
    and spells it like every other field, so the line differs by its quotes while
    the record around it must not: the hash is of everything else."""
    import re

    kept = [ln for ln in written.split("\n") if not re.fullmatch(
        r'  - note: "?fix-renames 2026-12-17: path old/path\.py -> new/path\.py \(git -M\) '
        r'\(by Parity, explicit\)"?', ln)]
    return "\n".join(kept)


def observe(text: str, workdir: Path, fields: list[str]) -> dict:
    from scar.actor import Actor
    from scar.lint import lint_text
    from scar.model import ParseError, parse_scar_text
    from scar.record import record_hash
    from scar.renames import format_rename_note
    from scar.store import check_active_rewrite, with_evidence_note

    out: dict = {}
    try:
        scar = parse_scar_text(text)
    except ParseError:
        scar = None
    if scar is None:
        out["parsed"], out["hash"], out["fires"] = "ParseError", None, False
        out["blocked"] = False
    else:
        # through JSON, so a tuple and a list read the same as in the snapshot
        out["parsed"] = json.loads(json.dumps({n: getattr(scar, n) for n in fields},
                                              default=str))
        try:
            out["hash"] = record_hash(scar) if scar.id is not None else None
        except Exception as exc:
            out["hash"] = "EXC:" + type(exc).__name__
        out["fires"], out["blocked"] = _listing(text, workdir)
    out["lint"] = sorted(f"{f.level}:{f.message}" for f in lint_text(text, today=TODAY))
    try:
        note = format_rename_note(TODAY, "old/path.py", "new/path.py")
        new = with_evidence_note(text, note, Actor("Parity", "explicit"))
        target = workdir / "case.md"
        target.write_bytes(text.encode("utf-8"))
        check_active_rewrite(target, new)
        out["rewrite"] = "ok:" + hashlib.sha256(_without_note(new).encode("utf-8")).hexdigest()[:12]
        out["roundtrip"] = _roundtrip(text, new, fields)
    except Exception as exc:
        out["rewrite"] = "EXC:" + type(exc).__name__
        out["roundtrip"] = None
    return out


def observe_all(cases, fields: list[str], workdir: Path) -> dict[str, dict]:
    with pinned():
        return {c.case_id: observe(c.text, workdir, fields) for c in cases}


def parsed_diff(parsed, base_parsed):
    """The fields of `parsed` that differ from the base case (compact form)."""
    if not isinstance(parsed, dict) or not isinstance(base_parsed, dict):
        return parsed
    return {k: v for k, v in parsed.items() if base_parsed.get(k) != v}
