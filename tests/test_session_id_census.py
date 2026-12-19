"""One reader of the host's raw session id (#547, slice 1b of injection-holdout).

Claude Code and Codex send `session_id`, Windsurf sends `trajectory_id`. The raw
id names a transcript on the user's machine, so it must reach disk only as the
hashed `session_key`, and only `CallSignals` (`from_payload`, `from_cascade`)
may read it. A second reader is a second place to forget the hash.

In the style of tests/test_disposition_census.py: the decision has a CLOSED set
of inputs (the two field names), so this checks the inputs, not the shapes a
reader might take. Any string the source can fold to one of the two names, by
literal, concatenation, f-string, join or `getattr`, is a read, whatever the
dict is called and however it was aliased. Dynamic key building the folder
cannot resolve (`payload[name]` with a runtime `name`) is out of reach of any
static check and is not claimed.
"""

import ast
import re
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "scar"

FIELDS = {"session_id", "trajectory_id"}

# A scope is (module, class or None, function or declaration). Keyed on all three
# so a same-named method in another class, or a module-level function that
# borrows an allowed name, is not allowed. Module and class level statements are
# charged to `<module:TARGET>` / `<body:TARGET>` (their assignment target), so
# one specific declaration is allowed and nothing else at that level.
OWNER = {
    ("hooks.py", "CallSignals", "from_payload"): "the one reader of session_id",
    ("hooks.py", "CallSignals", "from_cascade"): "the one reader of trajectory_id",
    ("hooks.py", "CallSignals", "<body:NEEDS>"):
        "names the field for a hook's payload-boundary `needs`; reads no value",
}
ALLOWED = {
    ("hooks.py", None, "<module:TOOL_INPUT_SHAPE>"):
        "the PayloadShape declaration lists the field so the boundary can type-check "
        "it; it reads nothing",
}
_HOLE = "\x00"


def _target_name(stmt: ast.AST) -> str | None:
    targets = (stmt.targets if isinstance(stmt, ast.Assign)
               else [stmt.target] if isinstance(stmt, (ast.AnnAssign, ast.AugAssign))
               else [])
    for t in targets:
        if isinstance(t, ast.Name):
            return t.id
    return None


def _scopes(tree: ast.Module):
    """Yield ((class or None, function or `<module:T>` / `<body:T>`), node) for
    every node. A closure is charged to the function that defines it."""
    def under(scope, root):
        for node in ast.walk(root):
            yield scope, node

    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield from under((None, stmt.name), stmt)
        elif isinstance(stmt, ast.ClassDef):
            yield (None, f"<module:{stmt.name}>"), stmt
            for inner in stmt.body:
                if isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    yield from under((stmt.name, inner.name), inner)
                else:
                    yield from under((stmt.name, f"<body:{_target_name(inner) or ''}>"), inner)
        else:
            name = _target_name(stmt)
            yield from under((None, f"<module:{name}>" if name else "<module>"), stmt)


def _fold(node: ast.AST) -> str | None:
    """The string a node builds, with a hole where a part is not constant; None
    when the node is not string building at all."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        parts = []
        for piece in node.values:
            if isinstance(piece, ast.FormattedValue):
                folded = _fold(piece.value)
                parts.append(_HOLE if folded is None else folded)
            else:
                parts.append(_fold(piece) or "")
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _fold(node.left), _fold(node.right)
        if left is not None or right is not None:
            return (_HOLE if left is None else left) + (_HOLE if right is None else right)
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "join" and len(node.args) == 1
            and isinstance(node.args[0], (ast.List, ast.Tuple))):
        sep = _fold(node.func.value)
        items = [_fold(e) for e in node.args[0].elts]
        if sep is not None and all(i is not None for i in items):
            return sep.join(items)
    return None


def _names_a_field(folded: str) -> bool:
    if folded in FIELDS:
        return True
    if _HOLE in folded and folded.replace(_HOLE, ""):
        # `f"session_{x}"`: a partly dynamic key that could be a field. Needs
        # at least one literal character, or every `f"{a}{b}"` would match.
        rx = re.compile("".join(".+" if c == _HOLE else re.escape(c) for c in folded))
        return any(rx.fullmatch(f) for f in FIELDS)
    return False


def find_offenders(modname: str, tree: ast.AST) -> list[str]:
    out = []
    for (cls, fn), node in _scopes(tree):
        scope = f"{cls}.{fn}" if cls else fn
        if (modname, cls, fn) in OWNER or (modname, cls, fn) in ALLOWED:
            continue
        if isinstance(node, (ast.Constant, ast.JoinedStr, ast.BinOp, ast.Call)):
            folded = _fold(node)
            if folded is not None and _names_a_field(folded):
                out.append(f"{modname}:{scope}:{getattr(node, 'lineno', 0)} "
                           f"reads {folded.replace(_HOLE, '*')!r}")
    return out


def test_session_id_has_one_reader():
    offenders = []
    for path in sorted(SRC.glob("*.py")):
        offenders += find_offenders(path.name, ast.parse(path.read_text(encoding="utf-8")))
    assert not offenders, "\n".join(offenders)


def test_the_allow_list_names_things_that_exist():
    """An allow-list entry for something renamed would quietly stop guarding
    anything."""
    for modname, cls, scope in list(OWNER) + list(ALLOWED):
        tree = ast.parse((SRC / modname).read_text(encoding="utf-8"))
        found = {(c, f) for (c, f), _ in _scopes(tree)}
        assert (cls, scope) in found, f"{modname}:{cls}.{scope} no longer exists"


# --- the census must itself be able to fail ----------------------------------

MUTATIONS = {
    "subscript": "def f(p):\n    return p['session_id']\n",
    "subscript trajectory_id": "def f(p):\n    return p['trajectory_id']\n",
    ".get": "def f(p):\n    return p.get('session_id')\n",
    ".get with default": "def f(p):\n    return p.get('session_id', 'unknown')\n",
    "getattr": "def f(p):\n    return getattr(p, 'session_id')\n",
    "concatenation": "def f(p):\n    return p['session_' + 'id']\n",
    "f-string with constant parts": "def f(p):\n    return p[f'{\"session\"}_id']\n",
    "f-string with a dynamic part": "def f(p, k):\n    return p[f'session_{k}']\n",
    "join": "def f(p):\n    return p[''.join(['traj', 'ectory_id'])]\n",
    "key held in a module constant": "KEY = 'session_id'\ndef f(p):\n    return p[KEY]\n",
    "dict aliased first": "def f(p):\n    q = p\n    r = q\n    return r.get('session_id')\n",
    "in a method": "class C:\n    def m(self, p):\n        return p['session_id']\n",
    "in a closure": "def f(p):\n    def g():\n        return p['trajectory_id']\n    return g\n",
    "in a comprehension": "def f(ps):\n    return [p['session_id'] for p in ps]\n",
    "listed for a boundary check": "def f(r):\n    return r(needs=frozenset({'cwd', 'session_id'}))\n",
    "inside the allow-listed module but another function": (
        "def other(p):\n    return p['session_id']\n", "hooks.py"),
    "inside CallSignals' module, a different method": (
        "class CallSignals:\n    def other(self, p):\n        return p['session_id']\n",
        "hooks.py"),
    # F4: the allow-list is keyed on (file, class, function), not a name
    "a module-level read in hooks.py": (
        "X = payload.get('session_id')\n", "hooks.py"),
    "a module-level dict declaration in hooks.py": (
        "KEYS = {'a': 'trajectory_id'}\n", "hooks.py"),
    "a same-named method in another class": (
        "class Other:\n    def from_payload(cls, p):\n        return p['session_id']\n",
        "hooks.py"),
    "a module-level function borrowing an allowed name": (
        "def from_payload(p):\n    return p['session_id']\n", "hooks.py"),
    "a second PayloadShape declaration": (
        "OTHER_SHAPE = PayloadShape(strings=('cwd', 'session_id'))\n", "hooks.py"),
    "another attribute in CallSignals' body": (
        "class CallSignals:\n    LEAK = 'session_id'\n", "hooks.py"),
    "a helper elsewhere that returns the raw id": (
        "def raw_session(p):\n    return p['session_id']\n", "cli.py"),
    "stop_drafter reading the id again": (
        "def stop_drafter():\n    return payload.get('session_id', 'unknown')\n",
        "hooks.py"),
    "the old fire-state helper": (
        "def _trajectory(p):\n    return str(p.get('trajectory_id') or 'unknown')\n",
        "cascade.py"),
}

CLEAN = {
    "unrelated keys": "def f(p):\n    return p['tool_use_id'], p.get('cwd')\n",
    "a session_key mention": "def f(r):\n    return r['session_key']\n",
    "prose that merely contains the word": "def f():\n    return 'the session_id is hashed'\n",
    "an f-string of only dynamic parts": "def f(p, a, b):\n    return p[f'{a}{b}']\n",
    "a dynamic key with no session prefix": "def f(p, k):\n    return p[f'{k}_name']\n",
    "the owner reading in from_payload": (
        "class CallSignals:\n    def from_payload(cls, p):\n        return p.get('session_id')\n",
        "hooks.py"),
    "a hook naming the boundary field through the owner": (
        "def stop_drafter():\n"
        "    return read(needs=frozenset({'cwd'}) | CallSignals.NEEDS)\n", "hooks.py"),
    "the declared PayloadShape": (
        "TOOL_INPUT_SHAPE = PayloadShape(strings=('cwd', 'session_id'))\n", "hooks.py"),
    "the owner reading in from_cascade": (
        "class CallSignals:\n    def from_cascade(cls, p):\n"
        "        return p.get('trajectory_id')\n", "hooks.py"),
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
