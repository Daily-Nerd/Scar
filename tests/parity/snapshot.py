"""Generate tests/parity/snapshot-0.40.0.jsonl from the RELEASED wheel (#532).

Run ONLY like this, from the repository root:

    uvx --isolated --no-config --from scar-cli==0.40.0 python -I \
        tests/parity/snapshot.py > tests/parity/snapshot-0.40.0.jsonl

`--isolated --no-config` is not optional. Without `--isolated`, uvx resolves
`scar` to the local editable tool install (this checkout) and still reports
version 0.40.0, so the snapshot would describe the branch, not the release.
`python -I` keeps the working directory and user site off sys.path. The
script refuses to write unless the imported `scar` lives outside this repo
and its distribution version is exactly 0.40.0.

Import-safe: importing this module (the tests do) runs nothing.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
VERSION = "0.40.0"
FORMAT = 2


def sibling(name: str):
    """Load tests/parity/<name>.py by path (the script runs under `python -I`,
    where the script directory is not importable)."""
    spec = importlib.util.spec_from_file_location(f"_parity_{name}", HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def assert_provenance(module_file: Path, version: str, repo_root: Path) -> None:
    """Exit non-zero unless `module_file` (scar/model.py as imported) is outside
    `repo_root` and `version` is the pinned release."""
    mod, root = Path(module_file).resolve(), Path(repo_root).resolve()
    if mod == root or root in mod.parents:
        raise SystemExit(f"refusing to snapshot: scar was imported from the repo ({mod}), "
                         "not from the released wheel. Use `uvx --isolated`.")
    if version != VERSION:
        raise SystemExit(f"refusing to snapshot: scar-cli is {version}, expected {VERSION}")


def _dumps(obj) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=True, sort_keys=True)


def encode_snapshot(cases, observed: dict[str, dict], header: dict) -> str:
    """JSONL text: a header line, then one line per case. Lint messages are
    dictionary-encoded (indexes into header["messages"]) and `parsed` is the
    diff against the base case, so a review diff is small and per case."""
    observe = sibling("observe")
    compare = sibling("compare")
    messages = sorted({m for c in cases for m in observed[c.case_id]["lint"]})
    index = {m: i for i, m in enumerate(messages)}
    base = observed["base"]["parsed"]
    head = dict(header, messages=messages, format=FORMAT, base="base", count=len(cases))
    lines = [_dumps(head)]
    for c in cases:
        o = observed[c.case_id]
        parsed = o["parsed"] if c.case_id == "base" else observe.parsed_diff(o["parsed"], base)
        lines.append(_dumps([c.case_id, compare.text_hash(c.text), parsed, o["hash"],
                             [index[m] for m in o["lint"]], o["fires"], o["blocked"],
                             o["rewrite"], o["roundtrip"]]))
    return "\n".join(lines) + "\n"


def decode_snapshot(text: str) -> dict:
    head, *rows = [json.loads(line) for line in text.splitlines()]
    messages = head["messages"]
    cases = {}
    for cid, h, parsed, rhash, lint, fires, blocked, rewrite, roundtrip in rows:
        cases[cid] = {"text_hash": h, "parsed": parsed, "hash": rhash,
                      "lint": sorted(messages[i] for i in lint),
                      "fires": fires, "blocked": blocked, "rewrite": rewrite,
                      "roundtrip": roundtrip}
    return {"header": head, "cases": cases}


def main() -> None:
    import scar.model
    from importlib.metadata import version

    module_file = Path(scar.model.__file__)
    ver = version("scar-cli")
    assert_provenance(module_file, ver, REPO)
    corpus, observe = sibling("corpus"), sibling("observe")
    cases = corpus.build_cases()
    fields = observe.scar_fields()
    with tempfile.TemporaryDirectory() as tmp:
        observed = observe.observe_all(cases, fields, Path(tmp))
    # Location is recorded from `site-packages` on, so the header does not
    # depend on the uv cache path of the machine that ran it.
    parts = module_file.parts
    where = "/".join(parts[parts.index("site-packages"):]) if "site-packages" in parts \
        else module_file.name
    header = {
        "scar_version": ver,
        "module": where,
        "model_sha256": hashlib.sha256(module_file.read_bytes()).hexdigest(),
        "today": observe.TODAY,
        "symbols_available": False,
        "fields": fields,
    }
    sys.stdout.write(encode_snapshot(cases, observed, header))


if __name__ == "__main__":
    main()
