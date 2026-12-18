"""One function chooses the store (#535).

A static check, so a command added later cannot pick its own store again: the
CLI calls `ScarStore.discover` only inside `_store_for` (the owner) and
`_resolve_repo_key` (it names repositories a log row belongs to, it does not
pick this invocation's store), and `_require_store` takes the args and nothing
else. The adapters below answer from a payload, not from argv, and keep their
own discovery on purpose.
"""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "scar"

CLI_ALLOWED = {"_store_for", "_resolve_repo_key"}

# file -> why it may call ScarStore.discover. Each answers from the payload an
# agent host sends (a file being edited, a cwd), never from this CLI's argv.
ADAPTERS = {
    "hooks.py": "hook payloads carry the edited file or the host's cwd",
    "cascade.py": "Windsurf payloads carry the target file or cwd",
    "codex.py": "Codex payloads carry the cwd",
    "mcp.py": "MCP tools receive an explicit repo argument",
}


def _discover_calls(tree: ast.AST):
    """(enclosing function name, line) for every ScarStore.discover call."""
    found = []

    def walk(node, enclosing):
        for child in ast.iter_child_nodes(node):
            name = enclosing
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = child.name
            if (isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
                    and child.func.attr == "discover"
                    and isinstance(child.func.value, ast.Name)
                    and child.func.value.id == "ScarStore"):
                found.append((enclosing, child.lineno))
            walk(child, name)

    walk(tree, "<module>")
    return found


def test_discover_only_in_owner():
    tree = ast.parse((SRC / "cli.py").read_text(encoding="utf-8"))
    stray = [(fn, line) for fn, line in _discover_calls(tree) if fn not in CLI_ALLOWED]
    assert stray == [], f"cli.py chooses a store outside _store_for: {stray}"
    owners = {fn for fn, _ in _discover_calls(tree)}
    assert "_store_for" in owners


def test_no_other_module_discovers_a_store_unlisted():
    """store.py defines it; the adapters are the listed, reasoned exceptions."""
    stray = {}
    for path in sorted(SRC.glob("*.py")):
        if path.name in {"cli.py", "store.py"} or path.name in ADAPTERS:
            continue
        calls = _discover_calls(ast.parse(path.read_text(encoding="utf-8")))
        if calls:
            stray[path.name] = calls
    assert stray == {}, f"unlisted module chooses a store: {stray}"


def test_require_store_takes_no_path():
    tree = ast.parse((SRC / "cli.py").read_text(encoding="utf-8"))
    defs = [n for n in ast.walk(tree)
            if isinstance(n, ast.FunctionDef) and n.name == "_require_store"]
    assert len(defs) == 1
    assert [a.arg for a in defs[0].args.args] == ["args"]
    assert not defs[0].args.kwonlyargs and not defs[0].args.vararg

    bad = [n.lineno for n in ast.walk(tree)
           if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
           and n.func.id == "_require_store" and (len(n.args) != 1 or n.keywords)]
    assert bad == [], f"_require_store called with more than args at lines {bad}"
