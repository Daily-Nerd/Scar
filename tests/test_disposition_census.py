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

# The decision has a CLOSED set of inputs, so the census checks the inputs, not
# the shapes a copy might take (an open set). Anything that decides show, demote
# or block must read at least one of them:
#   - the content-signal predicate or its constant (`has_content_signal`,
#     `CONTENT_SIGNALS`), bound by any name
#   - a match's `.matched_by`
#   - the "already shown" fact, `_recently_fired`
#   - the reason codes and prose
# Each is confined to its home below. A new way to partition matches still has
# to touch one of these, and is caught there.
CONTENT_SIGNAL_NAMES = {"has_content_signal", "CONTENT_SIGNALS"}
CONTENT_SIGNAL_HOMES = {"match.py", OWNER}

# `.matched_by` readers: the match layer and the owner, plus the log-row writers
# named here, which copy the field into a row and decide nothing.
MATCHED_BY_READERS = {
    ("hooks.py", "_matched_by_of"): "copies the field into the log row, decides nothing",
    ("hooks.py", "record_candidate_matches"):
        "copies the field into the candidate-activity row, decides nothing",
}
MATCHED_BY_HOMES = {"match.py", OWNER}

# `_recently_fired` is the "already shown" fact a hook hands the owner as a
# predicate, so only the hook predicate builders may touch it.
PREDICATE_BUILDERS = {("hooks.py", "precheck"), ("hooks.py", "_precheck_command_payload"),
                      ("codex.py", "pretool")}

_HOLE = "\x00"


def _sorts_by_scar_membership(loop: ast.For) -> bool:
    """The one shape the closed set cannot see: the "already shown" fact arrives
    as a plain collection, so a loop asks `<x>.scar.id in shown` and files the
    match into one of two lists. Kept as a second net behind the input checks."""
    body = ast.Module(body=loop.body, type_ignores=[])
    asks = False
    receivers = set()
    for node in ast.walk(body):
        if isinstance(node, ast.Compare) and any(isinstance(op, (ast.In, ast.NotIn))
                                                 for op in node.ops):
            left = node.left
            if (isinstance(left, ast.Attribute) and left.attr == "id"
                    and isinstance(left.value, ast.Attribute) and left.value.attr == "scar"):
                asks = True
        target = None
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "append"):
            target = node.func.value
        elif isinstance(node, ast.AugAssign):
            target = node.target
        if target is not None:
            for n in ([target.body, target.orelse] if isinstance(target, ast.IfExp)
                      else [target]):
                if isinstance(n, ast.Name):
                    receivers.add(n.id)
    return asks and len(receivers) >= 2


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


def _fold(node: ast.AST) -> str | None:
    """The constant string a node builds, with a hole where a value is not
    constant; None when it is not string building at all."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        parts = []
        for piece in node.values:
            if isinstance(piece, ast.FormattedValue):
                parts.append(_fold(piece.value) or _HOLE)
            else:
                parts.append(_fold(piece) or "")
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _fold(node.left), _fold(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _name_of(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def find_offenders(modname: str, tree: ast.AST) -> list[str]:
    if modname == OWNER:
        return []
    out = []
    for scope, node in _scopes(tree):
        where = f"{modname}:{scope}"
        reader = (modname, scope) in READERS
        line = getattr(node, "lineno", 0)
        name = _name_of(node)

        # reason codes and prose
        if name in OWNED_NAMES and not reader:
            out.append(f"{where}:{line} names {name}")
        if isinstance(node, ast.ImportFrom) and not reader:
            for alias in node.names:
                if alias.name in OWNED_NAMES:
                    out.append(f"{where}:{line} imports {alias.name}")
        if isinstance(node, (ast.Constant, ast.JoinedStr, ast.BinOp)):
            folded = _fold(node)
            if folded is not None:
                if folded in OWNED_LITERALS or folded.replace(_HOLE, "") in OWNED_LITERALS:
                    out.append(f"{where}:{line} spells {folded.replace(_HOLE, '')!r}")
                if folded in OWNED_NAMES and not reader:
                    out.append(f"{where}:{line} looks up {folded}")

        # the content-signal predicate and constant, under any name
        if modname not in CONTENT_SIGNAL_HOMES:
            if name in CONTENT_SIGNAL_NAMES:
                out.append(f"{where}:{line} names {name}")
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name in CONTENT_SIGNAL_NAMES or alias.name == "*" \
                            and (node.module or "").split(".")[-1] == "match":
                        out.append(f"{where}:{line} imports {alias.name} from match")
            if isinstance(node, ast.Constant) and node.value in CONTENT_SIGNAL_NAMES:
                out.append(f"{where}:{line} looks up {node.value}")

        # a match's anchor kinds
        if modname not in MATCHED_BY_HOMES and (modname, scope) not in MATCHED_BY_READERS:
            if isinstance(node, ast.Attribute) and node.attr == "matched_by":
                out.append(f"{where}:{line} reads .matched_by")
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id in ("getattr", "hasattr") and len(node.args) >= 2
                    and _fold(node.args[1]) == "matched_by"):
                out.append(f"{where}:{line} reads matched_by through {node.func.id}")

        # the "already shown" fact
        if (modname, scope) not in PREDICATE_BUILDERS:
            if name == "_recently_fired":
                out.append(f"{where}:{line} touches _recently_fired")
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name == "_recently_fired" and alias.asname:
                        out.append(f"{where}:{line} renames _recently_fired")
        if isinstance(node, ast.For) and _sorts_by_scar_membership(node):
            out.append(f"{where}:{line} loop files matches into two lists by scar-id membership")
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
    # reviewer bypasses (R1): the rules hunted shapes, these are other shapes
    "has_content_signal under an import alias": (
        "from .match import has_content_signal as hcs\n"
        "def pick(ms):\n    return [m for m in ms if hcs(m)]\n"),
    "has_content_signal under a module alias": (
        "from . import match as mm\n"
        "def pick(ms):\n    return [m for m in ms if mm.has_content_signal(m)]\n"),
    "CONTENT_SIGNALS under an import alias": (
        "from .match import CONTENT_SIGNALS as CS\n"
        "def pick(ms):\n    return [m for m in ms if CS & set(m.x)]\n"),
    "two comprehensions on matched_by": (
        "def pick(ms):\n"
        "    return ([m for m in ms if 'content_pattern' in m.matched_by],\n"
        "            [m for m in ms if 'content_pattern' not in m.matched_by])\n"),
    "two lists filled with += []": (
        "def pick(ms):\n    a = []\n    b = []\n    for m in ms:\n"
        "        if 'path' in m.matched_by:\n            a += [m]\n"
        "        else:\n            b += [m]\n    return a, b\n"),
    "two lists filled through self attributes": (
        "class P:\n    def pick(self, ms):\n        for m in ms:\n"
        "            if 'path' in m.matched_by:\n                self.a.append(m)\n"
        "            else:\n                self.b.append(m)\n"),
    "getattr(m, 'matched_by')": (
        "def kinds(m):\n    return getattr(m, 'matched_by')\n"),
    "path-only built in an f-string": (
        "def label():\n    return f'path-only{\"\"}'\n"),
    "path-only match built by concatenation": (
        "def label():\n    return 'path-' + 'only match'\n"),
    "cooldown prose split across an f-string": (
        "def label():\n    return f'already shown {\"in the last 4h\"}'\n"),
    "reason code imported under an alias from the owner": (
        "from .disposition import DEMOTED_COOLDOWN as dc\n"
        "def f(r):\n    return r == dc\n"),
    "reason code fetched by getattr": (
        "from . import disposition\n"
        "def f():\n    return getattr(disposition, 'DEMOTED_COOLDOWN')\n"),
    "_recently_fired bound to another name": (
        "from .hooks import _recently_fired\n"
        "def f():\n    rf = _recently_fired\n    return rf\n"),
}

CLEAN = {
    "a loop that fills two unrelated lists": (
        "def f(rows):\n    a, b = [], []\n    for r in rows:\n"
        "        a.append(r[0])\n        b.append(r[1])\n    return a, b\n"),
    "the stats reader may count reason codes": (
        "def _aggregate_firings(rs):\n"
        "    from .disposition import DEMOTED_COOLDOWN\n"
        "    return sum(r == DEMOTED_COOLDOWN for r in rs)\n",
        "cli.py"),
    "hooks._matched_by_of copies matched_by into the row": (
        "def _matched_by_of(ms):\n    return {str(m.scar.id): list(m.matched_by) for m in ms}\n",
        "hooks.py"),
    "an f-string that merely mentions path-only in prose": (
        "def f(n):\n    return f'{n} path-only share'\n"),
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
