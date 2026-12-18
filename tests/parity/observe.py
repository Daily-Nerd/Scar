"""What the parity harness observes about one scar text (#532).

One function owns the observation, and it runs unchanged against the released
0.40.0 wheel (to make the snapshot) and against this checkout (to judge it).
It may only use API that both have. Aspects:

  parsed   every Scar field the 0.40.0 dataclass has, as a JSON value
  hash     record_hash, None without an id, "EXC:<class>" if it raises
  lint     sorted "level:message" strings from lint_text (symbols pinned off)
  fires    whether the scar would be injected
  rewrite  with_evidence_note + check_active_rewrite: "ok:<hash>" or "EXC:<class>"
"""
from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
from pathlib import Path

TODAY = "2026-12-17"
ASPECTS = ("parsed", "hash", "lint", "fires", "rewrite")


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


def _fires(scar) -> bool:
    from scar.model import policy

    fires = getattr(scar, "fires", None)  # the one firing rule, once it exists
    return bool(policy(scar.status).fires if fires is None else fires)


def observe(text: str, workdir: Path, fields: list[str]) -> dict:
    from scar.actor import Actor
    from scar.lint import lint_text
    from scar.model import ParseError, parse_scar_text
    from scar.record import record_hash
    from scar.store import check_active_rewrite, with_evidence_note

    out: dict = {}
    try:
        scar = parse_scar_text(text)
    except ParseError:
        scar = None
    if scar is None:
        out["parsed"], out["hash"], out["fires"] = "ParseError", None, False
    else:
        # through JSON, so a tuple and a list read the same as in the snapshot
        out["parsed"] = json.loads(json.dumps({n: getattr(scar, n) for n in fields},
                                              default=str))
        try:
            out["hash"] = record_hash(scar) if scar.id is not None else None
        except Exception as exc:
            out["hash"] = "EXC:" + type(exc).__name__
        out["fires"] = _fires(scar)
    out["lint"] = sorted(f"{f.level}:{f.message}" for f in lint_text(text, today=TODAY))
    try:
        new = with_evidence_note(text, "parity note", Actor("Parity", "explicit"))
        target = workdir / "case.md"
        target.write_bytes(text.encode("utf-8"))
        check_active_rewrite(target, new)
        out["rewrite"] = "ok:" + hashlib.sha256(new.encode("utf-8")).hexdigest()[:12]
    except Exception as exc:
        out["rewrite"] = "EXC:" + type(exc).__name__
    return out


def observe_all(cases, fields: list[str], workdir: Path) -> dict[str, dict]:
    with pinned():
        return {c.case_id: observe(c.text, workdir, fields) for c in cases}


def parsed_diff(parsed, base_parsed):
    """The fields of `parsed` that differ from the base case (compact form)."""
    if not isinstance(parsed, dict) or not isinstance(base_parsed, dict):
        return parsed
    return {k: v for k, v in parsed.items() if base_parsed.get(k) != v}
