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
    """A loop that sorts matches into two lists is a partition. Matches are
    recognised by what the loop touches (`.scar`, `.matched_by`), not by what
    the iterable is called, so renaming `matches` to `hits` changes nothing.
    A match is touched by reading `.matched_by` or `.anchor_strength`, or by
    asking whether `<x>.scar.id` is in some collection (the cooldown test)."""
    body = ast.Module(body=loop.body, type_ignores=[])
    receivers = set()
    touches_a_match = False
    for node in ast.walk(body):
        if isinstance(node, ast.Attribute) and node.attr in ("matched_by", "anchor_strength"):
            touches_a_match = True
        if isinstance(node, ast.Compare) and any(isinstance(op, (ast.In, ast.NotIn))
                                                 for op in node.ops):
            left = node.left
            if (isinstance(left, ast.Attribute) and left.attr == "id"
                    and isinstance(left.value, ast.Attribute) and left.value.attr == "scar"):
                touches_a_match = True
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "append"):
            target = node.func.value
            names = ([target.body, target.orelse] if isinstance(target, ast.IfExp)
                     else [target])
            receivers.update(n.id for n in names if isinstance(n, ast.Name))
    return touches_a_match and len(receivers) >= 2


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
        elif isinstance(node, (ast.Name, ast.Attribute)) and modname not in CONTENT_SIGNAL_HOMES and \
                getattr(node, "id", getattr(node, "attr", None)) == "CONTENT_SIGNALS":
            out.append(f"{where}:{line} names CONTENT_SIGNALS")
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


# --- the census must itself be able to fail ----------------------------------
# Synthetic modules, each shaped like a way a sixth copy could appear. A shape
# that slips past find_offenders is a hole in the guard, not a clean module.

MUTATIONS = {
    "loop over `hits` partitioning by has_content_signal": (
        "from .match import has_content_signal\n"
        "def pick(hits):\n    full, rest = [], []\n    for h in hits:\n"
        "        if has_content_signal(h):\n            full.append(h)\n"
        "        else:\n            rest.append(h)\n    return full, rest\n"),
    "loop over `found` partitioning by matched_by, no predicate call": (
        "def pick(found):\n    a, b = [], []\n    for f in found:\n"
        "        if 'content_pattern' in f.matched_by:\n            a.append(f.scar)\n"
        "        else:\n            b.append(f.scar)\n    return a, b\n"),
    "loop over `found` partitioning on .scar with no named predicate": (
        "def pick(found, shown):\n    a, b = [], []\n    for f in found:\n"
        "        (a if f.scar.id in shown else b).append(f)\n    return a, b\n"),
    "comprehension split by CONTENT_SIGNALS": (
        "from .match import CONTENT_SIGNALS\n"
        "def pick(found):\n    return [f for f in found if CONTENT_SIGNALS & set(f.matched_by)]\n"),
    "_recently_fired from a module off the allow-list": (
        "from .hooks import _recently_fired\n"
        "def pick(repo, t):\n    return _recently_fired(repo, t)\n"),
    "_recently_fired from a non-builder function in hooks": (
        "def other(repo, t):\n    return _recently_fired(repo, t)\n", "hooks.py"),
    "hard-coded cooldown prose": (
        "def label():\n    return 'already shown in the last 4h'\n"),
    "hard-coded path-only prose": (
        "def label():\n    return 'path-only match'\n"),
    "reason code compared in a non-allow-listed function": (
        "from .disposition import DEMOTED_COOLDOWN\n"
        "def count(reasons):\n    return sum(1 for r in reasons if r == DEMOTED_COOLDOWN)\n"),
    "reason code reached through the module attribute": (
        "from . import disposition\n"
        "def count(r):\n    return r == disposition.DEMOTED_PATH_ONLY\n"),
    "has_content_signal called outside match and the owner": (
        "from .match import has_content_signal\n"
        "def f(m):\n    return has_content_signal(m)\n"),
    "has_content_signal reached through a module alias": (
        "from . import match\n"
        "def f(m):\n    return match.has_content_signal(m)\n"),
}

CLEAN = {
    "a loop that fills two unrelated lists": (
        "def f(rows):\n    a, b = [], []\n    for r in rows:\n"
        "        a.append(r[0])\n        b.append(r[1])\n    return a, b\n"),
    "the stats reader may count reason codes": (
        "from .disposition import DEMOTED_COOLDOWN\n"
        "def _aggregate_firings(rs):\n    return sum(r == DEMOTED_COOLDOWN for r in rs)\n",
        "cli.py"),
    "calling the owner": (
        "from .disposition import dispose, EDIT\n"
        "def f(ms):\n    return dispose(ms, EDIT)\n"),
}


def _flagged(case):
    src, modname = case if isinstance(case, tuple) else (case, "evil.py")
    return find_offenders(modname, ast.parse(src))


def test_every_mutation_shape_is_flagged():
    missed = [name for name, case in MUTATIONS.items() if not _flagged(case)]
    assert not missed, f"census let these through: {missed}"


def test_clean_shapes_are_not_flagged():
    wrongly = {name: _flagged(case) for name, case in CLEAN.items() if _flagged(case)}
    assert not wrongly, wrongly
