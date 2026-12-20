"""Only the origin classifier evaluates a violation against prior text (#561)."""
import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "scar"
MATCHERS = {"search", "match", "fullmatch", "finditer", "findall",
            "_violation_details", "_violation_lines", "_pattern_anchor_matches"}


def _prior_matches(source):
    """Look for direct regex calls and Scar's own wrappers. Follow local
    aliases from the two prior inputs (host fields and the disk sample)."""
    def name(call):
        return getattr(call.func, "attr", getattr(call.func, "id", None))

    def uses_prior(expr):
        for node in ast.walk(expr):
            if isinstance(node, ast.Name) and node.id in prior_names:
                return True
            if isinstance(node, ast.Constant) and node.value == "old_string":
                return True
            if isinstance(node, ast.Call) and (
                name(node) == "_origin_texts" or
                (name(node) == "_read_source" and any(k.arg == "before_edit" for k in node.keywords))
            ):
                return True
        return False

    for func in ast.walk(ast.parse(source)):
        if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        prior_names = {"prior", "prior_source", "old_string", "old_text"}
        for node in ast.walk(func):
            if isinstance(node, ast.Assign) and uses_prior(node.value):
                prior_names.update(t.id for t in node.targets if isinstance(t, ast.Name))
            elif (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
                  and node.value and uses_prior(node.value)):
                prior_names.add(node.target.id)
        for call in ast.walk(func):
            if isinstance(call, ast.Call) and name(call) in MATCHERS and uses_prior(call):
                yield func.name, name(call)


def test_one_owner_of_regex_matching_on_prior_text():
    found = [(path.name, *hit) for path in sorted(SRC.glob("*.py"))
             for hit in _prior_matches(path.read_text(encoding="utf-8"))]
    assert found == [("match.py", "classify_origin", "finditer")]


@pytest.mark.parametrize("expression", [
    "rx.search(prior)",
    "re.search(pattern, prior_source[:limit])",
    "_violation_details(pattern, payload.get('old_string'))",
    "_violation_lines(pattern, _origin_texts(payload, 'Edit')[1])",
    "source = _read_source(path, before_edit=True)\n    rx.findall(source)",
])
def test_detects_another_owner(expression):
    assert list(_prior_matches(f"def copy():\n    {expression}"))
