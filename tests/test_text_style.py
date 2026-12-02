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


ROOT = SRC.parents[1]


def _pyproject_description() -> str:
    import re
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    return re.search(r'^description = "([^"]*)"', text, re.M).group(1)


def test_package_and_plugin_describe_the_product_the_same_way():
    """PyPI's summary and the plugin manifest are the same sentence, so one
    cannot keep an old name or an em-dash after the other is fixed."""
    import json
    plugin = json.loads((ROOT / "plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert plugin["description"] == _pyproject_description()


def test_shipped_metadata_and_plugin_carry_no_em_dash_or_capitalised_name():
    import re
    texts = {"pyproject.toml description": _pyproject_description()}
    for path in sorted((ROOT / "plugin").rglob("*")):
        if path.is_file():
            texts[str(path.relative_to(ROOT))] = path.read_text(encoding="utf-8")
    bad = [name for name, text in texts.items()
           if EM_DASH in text or re.search(r"\bSCAR\b", text)]
    assert not bad, bad
