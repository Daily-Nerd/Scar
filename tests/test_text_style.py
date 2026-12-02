"""Shipped text carries no em-dash (U+2014): owner rule for public surfaces."""
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "scar"
EM_DASH = "—"


def test_no_em_dash_anywhere_under_src_scar():
    offenders = []
    for path in sorted(SRC.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if EM_DASH in line:
                offenders.append(f"{path.relative_to(SRC)}:{n}")
    assert not offenders, f"{len(offenders)} em-dash lines: {offenders[:10]}"
