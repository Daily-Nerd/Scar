"""One owner for the show/demote/block decision (#545, slice 1a).

`scar.disposition` decides; every other module asks it. This is the structural
guard, in the style of tests/test_state_dir.py: a sixth hand-copied partition,
a second spelling of a reason code or a new caller of `has_content_signal` fails
here and names the module and function, instead of waiting for a bug report.

The five copies this replaced: Claude edit (`hooks.precheck`), Claude command
(`hooks._precheck_command_payload`), Codex (`codex.pretool`), Windsurf
(`cascade._partition`) and `scar inject` (`cli._cmd_inject`).
"""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "scar"
OWNER = "disposition.py"

# Reason codes and prose: owned by the module above.
OWNED_NAMES = {"DEMOTED_PATH_ONLY", "DEMOTED_COOLDOWN", "DEMOTION_PROSE"}
OWNED_LITERALS = {"path-only", "cooldown", "path-only match",
                  "already shown in the last 4h"}

# READERS by name: they count reason codes already on disk, they do not decide.
READERS = {
    ("cli.py", "_aggregate_firings"): "counts reason codes, does not decide",
}

# `has_content_signal` is the match-layer predicate; only match and the owner call it.
CONTENT_SIGNAL_HOMES = {"match.py", OWNER}

# `_recently_fired` is the "already shown" fact a hook hands the owner as a
# predicate, so only the hook predicate builders may call it.
PREDICATE_BUILDERS = {("hooks.py", "precheck"), ("hooks.py", "_precheck_command_payload"),
                      ("codex.py", "pretool")}


def _call_name(node: ast.Call) -> str | None:
    f = node.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return None


def _scopes(tree: ast.AST):
    """Yield (outermost enclosing function name or '<module>', node) for every
    node, so a closure is charged to the function that defines it."""
    def walk(node, scope):
        yield scope, node
        for child in ast.iter_child_nodes(node):
            is_fn = isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
            inner = child.name if is_fn and scope == "<module>" else scope
            yield from walk(child, inner)
    yield from walk(tree, "<module>")


def _appends_to_two_lists(loop: ast.For) -> bool:
    """A loop over matches that sorts them into two lists is a partition."""
    if not (isinstance(loop.iter, ast.Name) and "match" in loop.iter.id.lower()):
        return False
    receivers = set()
    for node in ast.walk(ast.Module(body=loop.body, type_ignores=[])):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "append" and isinstance(node.func.value, ast.Name)):
            receivers.add(node.func.value.id)
    return len(receivers) >= 2


def find_offenders(modname: str, tree: ast.AST) -> list[str]:
    if modname == OWNER:
        return []
    out = []
    for scope, node in _scopes(tree):
        where = f"{modname}:{scope}"
        reader = (modname, scope) in READERS
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Name) and node.id in OWNED_NAMES and not reader:
            out.append(f"{where}:{line} names {node.id}")
        elif isinstance(node, ast.Attribute) and node.attr in OWNED_NAMES and not reader:
            out.append(f"{where}:{line} names {node.attr}")
        elif isinstance(node, ast.ImportFrom) and not reader:
            for alias in node.names:
                if alias.name in OWNED_NAMES and (node.module or "") != "disposition":
                    out.append(f"{where}:{line} imports {alias.name}")
        elif isinstance(node, ast.Constant) and node.value in OWNED_LITERALS:
            out.append(f"{where}:{line} spells {node.value!r}")
        elif isinstance(node, ast.Call):
            name = _call_name(node)
            if name == "has_content_signal" and modname not in CONTENT_SIGNAL_HOMES:
                out.append(f"{where}:{line} calls has_content_signal")
            if name == "_recently_fired" and (modname, scope) not in PREDICATE_BUILDERS:
                out.append(f"{where}:{line} calls _recently_fired")
        elif isinstance(node, ast.For) and _appends_to_two_lists(node):
            out.append(f"{where}:{line} hand loop appends to two lists")
        elif isinstance(node, ast.ListComp) and False:
            pass
    return out


def test_one_disposition_owner():
    offenders = []
    for path in sorted(SRC.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        offenders += find_offenders(path.name, tree)
    assert not offenders, "\n".join(offenders)
