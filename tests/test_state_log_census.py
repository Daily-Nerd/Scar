"""One owner for reading a state JSONL log as lines (#550).

`firing_log.read_state_lines` reads a state log as BYTE lines; each caller
decodes a line on its own. Before it existed five places decoded a whole log
with three policies, and one undecodable byte blinded the readers or crashed
`scar gc`. This is the structural guard, in the style of
tests/test_disposition_census.py: it checks the CLOSED set of inputs (the names
of the state logs and of the functions that locate them), not the shapes a
bypass might take.

Rules, per function (module level counts as `<module>`):

* A  a function that names a state log (a path function, a file-name literal
     folded through `+` and f-strings, or `getattr` with a function name) and
     also performs a whole-file read (`read_text`, `read_bytes`, `readlines`,
     `open` in read mode) is an offender.
* B  a read-capable `open` (including update modes) anywhere in src/scar is
     an offender unless listed. This covers functions handed a path
     (`def f(path)`) that name no state log and therefore escape A.
* C  the owner has a closed set of callers; a new one is named here, with a
     reason a reviewer accepts.
* D  importing a path function under another name hides it from A.
* G  a listed caller of the owner (the functions that are handed a state-log
     path) performs no read of its own: it reads through the owner. The
     functions that used to decode a whole log each took a plain `path`, so
     they named no state log and A could not see them.

`read_text` and `read_bytes` calls are additionally gated by NON_SCAR_READS in
tests/test_scar_reader.py, which this file does not repeat.
"""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "scar"
OWNER = "firing_log.py"
OWNER_FN = "read_state_lines"

# Where the state logs live: the functions that locate them and the files.
PATH_NAMES = {"firing_log_path", "candidate_activity_path", "near_miss_path",
              "hook_failures_path", "malformed_payloads_path", "fp_log_path",
              "DRAFTER_LOG"}
FILE_NAMES = ("firing-log.jsonl", "candidate-activity.jsonl", "near-miss.jsonl",
              "hook-failures.jsonl", "malformed-payloads.jsonl",
              "drafter-log.jsonl", "fp-log-")

# A names a state log and reads whole-file: only these, each with its reason.
NAMES_AND_READS = {
    ("hooks.py", "_migrate_drafter_state"):
        "one-shot migration: reads the drafter log as BYTES, edits rows, writes back "
        "with surrogateescape; decodes nothing for meaning",
}

# B: read-mode opens in src/scar that are not on a state log.
OPEN_READS = {
    ("firing_log.py", OWNER_FN): "the owner",
    ("cli.py", "_prereg_digest"): "streams the explicit --prereg-file study plan (#563)",
    ("match.py", "_read_source"): "bounded prior text of the edit destination (#561)",
    ("hooks.py", "_analyze_transcript"): "a host transcript the user's agent wrote, not a state log",
}

# C: the only callers of the owner. A new one is added here with its reason.
OWNER_CALLERS = {
    ("firing_log.py", "read_firing_log_records"): "parses the firing log, per line",
    ("firing_log.py", "read_candidate_activity"): "parses candidate activity, per line",
    ("firing_log.py", "read_near_misses"): "parses the near-miss file, per line",
    ("gc.py", "truncate_firing_log"): "keeps the last N byte lines, rewrites unchanged",
    ("gc.py", "_count_lines"): "counts byte lines",
    ("gc.py", "compact_firing_log"):
        "hands byte lines to tally.fold, which parses per line; kept lines go back unchanged",
    ("firing_log.py", "read_firing_log_and_rollups"):
        "parses the firing log per line, rollup rows apart",
    ("hooks.py", "_read_log_rows"): "hook logs: per-line decode with replacement",
    ("hooks.py", "_append_capped_row"): "hook logs: halving, per-line decode with replacement",
}

READ_ATTRS = {"read_text", "read_bytes", "readlines"}
# Only a known write-only mode is exempt. Every '+' mode permits reads.
WRITE_ONLY_MODES = {mode for action in "wax" for kind in ("", "b", "t")
                    for mode in (action + kind, kind + action)}
HOLE = "\x00"


def _fold(node):
    """The string a constant expression builds, with HOLE for the dynamic parts,
    or None when the node is not a string expression."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        parts = []
        for v in node.values:
            parts.append(v.value if isinstance(v, ast.Constant) else HOLE)
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _fold(node.left), _fold(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _scopes(tree):
    """{scope name: [nodes directly in it]}; a nested def is its own scope."""
    scopes: dict[str, list] = {"<module>": []}

    def visit(node, name):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                scopes.setdefault(child.name, [])
                visit(child, child.name)
            else:
                scopes[name].append(child)
                visit(child, name)

    visit(tree, "<module>")
    return scopes


def _docstrings(tree):
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(
                    body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
                ids.add(id(body[0].value))
    return ids


def _names_a_state_log(nodes, docs):
    for n in nodes:
        if isinstance(n, ast.Name) and n.id in PATH_NAMES:
            return True
        if isinstance(n, ast.Attribute) and n.attr in PATH_NAMES:
            return True
        if isinstance(n, (ast.Constant, ast.JoinedStr, ast.BinOp)) and id(n) not in docs:
            text = _fold(n)
            if text is not None and (text in PATH_NAMES
                                     or any(f in text for f in FILE_NAMES)):
                return True
    return False


def _is_function(node, name, *modules):
    """A bare name or a function on one of the given modules."""
    return (isinstance(node, ast.Name) and node.id == name) or (
        isinstance(node, ast.Attribute) and node.attr == name
        and isinstance(node.value, ast.Name) and node.value.id in modules)


def _is_read_open(call: ast.Call) -> bool:
    f = call.func
    if _is_function(f, "open", "builtins", "io"):
        pos = 1  # open(path, mode)
    elif isinstance(f, ast.Attribute) and f.attr == "open":
        if isinstance(f.value, ast.Name) and f.value.id == "os":
            return False  # os.open(path, flags)
        pos = 0  # path.open(mode)
    else:
        return False
    mode = call.args[pos] if len(call.args) > pos else None
    for kw in call.keywords:
        if kw.arg == "mode":
            mode = kw.value
    return _fold(mode) not in WRITE_ONLY_MODES


def _uses_owner(nodes):
    for n in nodes:
        if isinstance(n, ast.Name) and n.id == OWNER_FN:
            return True
        if isinstance(n, ast.Attribute) and n.attr == OWNER_FN:
            return True
        if (isinstance(n, ast.Call) and _is_function(n.func, "getattr", "builtins")
                and len(n.args) >= 2 and _fold(n.args[1]) == OWNER_FN):
            return True
    return False


def _reads_whole_file(nodes):
    for n in nodes:
        if isinstance(n, ast.Call):
            if isinstance(n.func, ast.Attribute) and n.func.attr in READ_ATTRS:
                return True
            if _is_read_open(n):
                return True
    return False


def violations(source: str, module: str) -> list[str]:
    """Every breach of the rules above in one module's source."""
    tree = ast.parse(source)
    docs = _docstrings(tree)
    found = []
    for scope, nodes in _scopes(tree).items():
        key = (module, scope)
        for n in nodes:
            if isinstance(n, ast.ImportFrom):
                for a in n.names:
                    if a.asname and a.name in PATH_NAMES | {OWNER_FN}:
                        found.append(f"{module}:{scope} imports {a.name} as {a.asname} (D)")
        if module != OWNER:
            if (_names_a_state_log(nodes, docs) and _reads_whole_file(nodes)
                    and key not in NAMES_AND_READS):
                found.append(f"{module}:{scope} names a state log and reads a whole file (A)")
            if any(isinstance(n, ast.Call) and _is_read_open(n) for n in nodes) and (
                    key not in OPEN_READS):
                found.append(f"{module}:{scope} opens a file for reading (B)")
        if key in OWNER_CALLERS and _reads_whole_file(nodes):
            found.append(f"{module}:{scope} is a listed caller of {OWNER_FN} and still "
                         f"reads a whole file itself (G)")
        if _uses_owner(nodes) and key not in OWNER_CALLERS and not (
                module == OWNER and scope == OWNER_FN):
            found.append(f"{module}:{scope} calls {OWNER_FN} and is not a listed caller (C)")
    return found


# ---------------------------------------------------------------------------
# The census over src/scar
# ---------------------------------------------------------------------------

def _all_modules():
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(SRC.glob("*.py"))}


def test_no_module_reads_a_state_log_outside_the_owner():
    offenders = [v for name, text in _all_modules().items() for v in violations(text, name)]
    assert offenders == []


def test_the_owner_has_one_read_mode_open():
    tree = ast.parse((SRC / OWNER).read_text(encoding="utf-8"))
    opens = [scope for scope, nodes in _scopes(tree).items()
             if any(isinstance(n, ast.Call) and _is_read_open(n) for n in nodes)]
    assert opens == [OWNER_FN]


def test_the_allow_lists_hold_no_stale_entry():
    modules = _all_modules()
    scopes = {name: set(_scopes(ast.parse(text))) for name, text in modules.items()}
    for table in (NAMES_AND_READS, OPEN_READS, OWNER_CALLERS):
        stale = [k for k in table if k[1] not in scopes.get(k[0], set())]
        assert stale == []
    # and each entry still does what its row says
    for (module, scope), _why in NAMES_AND_READS.items():
        nodes = _scopes(ast.parse(modules[module]))[scope]
        assert _names_a_state_log(nodes, set()) and _reads_whole_file(nodes), (module, scope)
    for (module, scope), _why in OWNER_CALLERS.items():
        nodes = _scopes(ast.parse(modules[module]))[scope]
        assert _uses_owner(nodes), (module, scope)


# ---------------------------------------------------------------------------
# The census sees what it claims to: mutations flagged, clean code left alone
# ---------------------------------------------------------------------------

MUTATIONS = {
    "read_text on the firing-log path": (
        "def f():\n    return firing_log_path().read_text()\n", "A"),
    "read_bytes decoded, via a path function attribute": (
        "def f():\n    return hooks.hook_failures_path().read_bytes().decode()\n", "A"),
    "file name literal then read_text": (
        "def f(d):\n    return (d / 'firing-log.jsonl').read_text()\n", "A"),
    "file name built by concatenation": (
        "def f(d):\n    return (d / ('firing-' + 'log.jsonl')).read_text()\n", "A"),
    "file name built by an f-string": (
        "def f(d):\n    return (d / f'{d}-near-miss.jsonl').read_text()\n", "A"),
    "per-repo fp log by prefix": (
        "def f(d, k):\n    return (d / f'fp-log-{k}.txt').read_text()\n", "A"),
    "open() in read mode on candidate activity": (
        "def f():\n    with open(candidate_activity_path()) as fh:\n        return fh.read()\n", "A"),
    "path.open() with an explicit read mode": (
        "def f():\n    return near_miss_path().open('r').readlines()\n", "A"),
    "open for reading and updating": (
        "def f():\n    return open(firing_log_path(), 'r+').read()\n", "A"),
    "path.open for binary updating": (
        "def f():\n    return near_miss_path().open('rb+').read()\n", "A"),
    "write and update by keyword": (
        "def f(p):\n    return open(p, mode='w+b').read()\n", "B"),
    "append and update": (
        "def f(p):\n    return p.open('a+').read()\n", "B"),
    "exclusive create and update": (
        "def f(p):\n    return open(p, 'x' + '+').read()\n", "B"),
    "io.open takes a file before the update mode": (
        "def f():\n    return io.open('data', 'a+b').read()\n", "B"),
    "a partially dynamic mode can include an update flag": (
        "def f(p, suffix):\n    return p.open(f'a{suffix}').read()\n", "B"),
    "a mode that is not a literal": (
        "def f(m):\n    return malformed_payloads_path().open(m).read()\n", "A"),
    "getattr with the function name": (
        "def f(h):\n    return getattr(h, 'firing_log_path')().read_text()\n", "A"),
    "drafter log by constant": (
        "def f(s):\n    return (s / DRAFTER_LOG).read_bytes()\n", "A"),
    "module level read": (
        "ROWS = firing_log_path().read_text()\n", "A"),
    "readlines of a state log": (
        "def f():\n    return firing_log_path().open('rb').readlines()\n", "A"),
    "a path handed in, read mode open (no state log named)": (
        "def f(path):\n    with open(path, encoding='utf-8') as fh:\n        return fh.read()\n", "B"),
    "a path handed in, path.open default mode": (
        "def f(path):\n    return path.open().readlines()\n", "B"),
    "a path handed in, mode keyword": (
        "def f(path):\n    return open(path, mode='rb').read()\n", "B"),
    "a listed caller that still decodes the whole file": (
        "def _count_lines(path):\n    return len(path.read_text(encoding='utf-8').splitlines())\n", "G"),
    "a new caller of the owner": (
        "def g(p):\n    return b'\\n'.join(read_state_lines(p)).decode()\n", "C"),
    "a new caller through the module": (
        "def g(p):\n    return firing_log.read_state_lines(p)\n", "C"),
    "a new caller through getattr": (
        "def g():\n    return getattr(firing_log, 'read_state_lines')(near_miss_path())\n", "C"),
    "a new caller through a folded getattr name": (
        "def g(p):\n    return getattr(firing_log, 'read_state_' + 'lines')(p)\n", "C"),
    "a new caller through builtins.getattr": (
        "def g(p):\n    return builtins.getattr(firing_log, 'read_state_lines')(p)\n", "C"),
    "a path function imported under another name": (
        "from .hooks import firing_log_path as flp\n", "D"),
    "the owner imported under another name": (
        "from .firing_log import read_state_lines as rsl\n", "D"),
}

CLEAN = {
    "writing a state log": (
        "def f():\n    with open(firing_log_path(), 'a') as fh:\n        fh.write('x')\n"),
    "appending through io.open": (
        "def f():\n    return io.open(near_miss_path(), 'ab')\n"),
    "writing through the qualified builtin": (
        "def f(p):\n    return builtins.open(p, 'wt')\n"),
    "exclusive creation through path.open": (
        "def f(p):\n    return p.open('xb')\n"),
    "low-level os.open uses flags": (
        "def f(p):\n    return os.open(p, os.O_WRONLY)\n"),
    "the owner name in prose or a getattr default": (
        "def f(o):\n    return getattr(o, 'label', 'read_state_lines')\n"),
    "a method named getattr": (
        "def f(o):\n    return o.getattr(o, 'read_state_lines')\n"),
    "writing a state log with write_text": (
        "def f():\n    firing_log_path().write_text('x')\n"),
    "reading through the reader": (
        "def f():\n    return read_firing_log_records(firing_log_path(), tail=5)\n"),
    "a file that is not a state log, read with read_text": (
        "def f(p):\n    return p.read_text()\n"),
    "prose that names a log in a docstring": (
        "def f(p):\n    '''Reads firing-log.jsonl lines.'''\n    return p.read_text()\n"),
    "unrelated literal": (
        "def f(d):\n    return (d / 'settings.json').read_text()\n"),
    "importing the path function under its own name": (
        "from .hooks import firing_log_path\n"),
    "importing the owner under its own name": (
        "from .firing_log import read_state_lines\n"),
}


def test_every_mutation_is_flagged_by_its_rule():
    missed = {}
    for label, (source, rule) in MUTATIONS.items():
        module = "gc.py" if rule == "G" else "x.py"
        got = violations(source, module)
        if not any(f"({rule})" in v for v in got):
            missed[label] = got
    assert missed == {}


def test_clean_code_is_not_flagged():
    flagged = {label: violations(source, "x.py") for label, source in CLEAN.items()}
    assert {k: v for k, v in flagged.items() if v} == {}
