"""Every subcommand declares its output channel once, and the rule follows (#481).

A command's output is for a person or for a machine. That is declared where the
subparser is registered (``_add(..., channel=...)``), and two rules follow from
it, both enforced here over every registered subcommand:

* human output goes through ``scar.output`` (``say`` / ``show``), which falls back
  to plain text when stdout is not a terminal; nothing in cli.py writes to
  stdout with a bare ``print`` or ``sys.stdout``;
* a machine command never reaches rich: the only ``scar.output`` call it may
  make is ``output.machine``, the plain writer (scar 0008).

A command that is human by default and machine under a flag (``--json``,
``--review-queue``, ``hook precheck``) declares ``machine_when``, a predicate
on the parsed arguments. ``main`` binds the resolved channel, and ``scar.output``
refuses to cross it at run time, so the mixed case is checked on the real
path too, not only by reading the source.
"""
import argparse
import ast
from pathlib import Path

import pytest

from scar import cli, output

CLI_SOURCE = Path(cli.__file__).read_text(encoding="utf-8")


def _leaves(parser, path=()):
    """(path, parser) for every runnable subcommand, nested ones included."""
    groups = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    if not groups:
        yield path, parser
        return
    for action in groups:
        for name, sub in action.choices.items():
            yield from _leaves(sub, path + (name,))


_STDOUT_METHODS = {"write", "writelines", "buffer", "flush"}


def _is_stdout(node):
    """sys.stdout, or a bare name imported from sys."""
    return ((isinstance(node, ast.Attribute) and node.attr == "stdout"
             and isinstance(node.value, ast.Name) and node.value.id == "sys")
            or (isinstance(node, ast.Name) and node.id == "stdout"))


def _is_bare_stdout(node):
    """A write to stdout that does not go through scar.output: print() with no
    file= or with file=sys.stdout, sys.stdout.write and friends, or importing
    stdout from sys. Reading the terminal (sys.stdout.isatty) is not a write."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
        file = next((k.value for k in node.keywords if k.arg == "file"), None)
        return file is None or _is_stdout(file)
    if isinstance(node, ast.Attribute) and node.attr in _STDOUT_METHODS:
        return _is_stdout(node.value)
    return isinstance(node, ast.ImportFrom) and node.module == "sys" and any(
        a.name == "stdout" for a in node.names)


def _bare_stdout_writes(source):
    return [(n.lineno, "bare stdout write; use output.say/show or output.machine")
            for n in ast.walk(ast.parse(source)) if _is_bare_stdout(n)]


def _functions(source):
    return {n.name: n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)}


def _reachable(functions, entry):
    """Module-level functions a handler can reach by name (calls, callbacks and
    closures passed along alike)."""
    seen, todo = set(), [entry]
    while todo:
        name = todo.pop()
        if name in seen or name not in functions:
            continue
        seen.add(name)
        todo.extend(n.id for n in ast.walk(functions[name]) if isinstance(n, ast.Name))
    return seen


def _output_aliases(source):
    """How scar.output is spelled in a module: the names bound to the module,
    and the names bound to one of its functions (other than machine)."""
    modules, functions = {"output"}, {}
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, ast.ImportFrom):
            if (n.module or "").split(".")[-1] == "output":
                for a in n.names:
                    if a.name != "machine":
                        functions[a.asname or a.name] = a.name
            else:
                modules.update(a.asname or a.name for a in n.names if a.name == "output")
        elif isinstance(n, ast.Import):
            modules.update(a.asname or a.name for a in n.names if a.name.endswith("output"))
    return modules, functions


def _rich_reached(functions, entry, source=CLI_SOURCE):
    """Lines where a handler reaches rich: any scar.output call but machine(),
    however output was imported."""
    modules, direct = _output_aliases(source)
    found = []
    for name in sorted(_reachable(functions, entry)):
        for n in ast.walk(functions[name]):
            if (isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
                    and n.value.id in modules and n.attr != "machine"):
                found.append((n.lineno, f"{name} reaches output.{n.attr}"))
            elif isinstance(n, ast.Name) and n.id in direct:
                found.append((n.lineno, f"{name} reaches output.{direct[n.id]}"))
    return found


def test_the_parser_has_subcommands():
    assert len(list(_leaves(cli.build_parser()))) >= 20


def test_every_subcommand_declares_its_channel():
    missing = []
    for path, p in _leaves(cli.build_parser()):
        if not isinstance(p.get_default("channel"), cli.Channel):
            missing.append(" ".join(path))
    assert not missing, f"no declared channel: {missing}"


def test_only_a_human_command_declares_machine_when():
    bad = []
    for path, p in _leaves(cli.build_parser()):
        when = p.get_default("machine_when")
        if when is not None and not (p.get_default("channel") is cli.Channel.HUMAN
                                     and callable(when)):
            bad.append(" ".join(path))
    assert not bad, f"machine_when belongs to a human command, as a predicate: {bad}"


def test_cli_never_writes_stdout_bare():
    offences = _bare_stdout_writes(CLI_SOURCE)
    assert not offences, "\n".join(f"cli.py:{n}: {why}" for n, why in offences)


def test_a_machine_command_never_reaches_rich():
    functions = _functions(CLI_SOURCE)
    offences = []
    for path, p in _leaves(cli.build_parser()):
        if p.get_default("channel") is not cli.Channel.MACHINE:
            continue
        handler = p.get_default("func").__name__
        offences += [f"scar {' '.join(path)}: line {n}: {why}"
                     for n, why in _rich_reached(functions, handler)]
    assert not offences, "\n".join(offences)


# --- a mixed command refuses through one owner (#494) ---------------------------
#
# A handler with ``machine_when`` runs on either channel, so a message it writes
# on its own, whatever the way, raises ChannelError or leaves a machine reader
# with an empty stdout the day a flag flips the channel. Only code that runs on
# the human branch may write: the closures a handler hands to ``output.render``
# as ``tty=`` / ``plain=`` (picked by that ROLE, not by being a def or a lambda),
# and, for ``hook``, the branch guarded by ``if not <machine_when predicate>``.
# Everything else, refusals above all, goes through ``_refuse``.
#
# What this guard enforces: starting from each ``machine_when`` handler and
# following every module-level function it names (called, passed as an argument
# or reached as ``mod.fn``), outside those two human-only roles it fails on any
# ``print(...)``, any ``sys.stdout`` / ``sys.stderr`` write, ``sys.exit``, and
# any ``say`` / ``show`` / ``_console`` / ``console`` reached through
# ``scar.output`` however it was imported or aliased (``o = output``), and
# ``raise SystemExit``. ``output.diagnostic`` (advisory stderr) is the one
# allowed writer. Not caught, left to the runtime matrix: ``getattr(output,
# "say")``, ``p = print``, ``builtins.print``, ``os.write(2, ...)``, methods.
# What stays runtime-only: it cannot know whether ``_refuse`` itself is given a
# sensible message, whether a handler returns the human path's exit code, or
# writes through a helper in another module; tests/test_channel_no_store.py runs
# every refusal the parser lets through, in three repo states, for those.

_HUMAN_WRITERS = {"say", "show", "_console", "console"}


def _render_roles(fn, aliases):
    """Names and lambda nodes the function hands to ``output.render`` as tty= or
    plain=: the closures that run only on the human branch."""
    names, lambdas = set(), set()
    for n in ast.walk(fn):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr == "render" and isinstance(n.func.value, ast.Name)
                and n.func.value.id in aliases):
            for k in n.keywords:
                if k.arg in ("tty", "plain"):
                    if isinstance(k.value, ast.Name):
                        names.add(k.value.id)
                    elif isinstance(k.value, ast.Lambda):
                        lambdas.add(id(k.value))
    return names, lambdas


def _output_names(fn, modules):
    """The names bound to scar.output inside fn: its imports plus ``o = output``."""
    names = set(modules)
    for n in ast.walk(fn):
        if (isinstance(n, ast.Assign) and isinstance(n.value, ast.Name)
                and n.value.id in names):
            names.update(t.id for t in n.targets if isinstance(t, ast.Name))
    return names


def _machine_branch_writes(functions, entry, predicate="", source=CLI_SOURCE):
    modules, direct = _output_aliases(source)
    found, seen, todo = [], set(), [entry]
    while todo:
        name = todo.pop()
        if name in seen or name == "_refuse" or name not in functions:
            continue
        seen.add(name)
        fn = functions[name]
        aliases = _output_names(fn, modules)
        role_names, role_lambdas = _render_roles(fn, aliases)
        streams = {t.id for n in ast.walk(fn) if isinstance(n, ast.Assign)
                   and isinstance(n.value, ast.Attribute) and n.value.attr in ("stdout", "stderr")
                   for t in n.targets if isinstance(t, ast.Name)}

        def visit(node):
            if isinstance(node, ast.Lambda) and id(node) in role_lambdas:
                return
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node is not fn \
                    and node.name in role_names:
                return
            if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Lambda)
                    and any(isinstance(t, ast.Name) and t.id in role_names for t in node.targets)):
                return
            if (isinstance(node, ast.If) and isinstance(node.test, ast.UnaryOp)
                    and isinstance(node.test.op, ast.Not)
                    and isinstance(node.test.operand, ast.Call)
                    and getattr(node.test.operand.func, "id", None) == predicate):
                for child in node.orelse:
                    visit(child)
                return
            line = getattr(node, "lineno", 0)
            if isinstance(node, ast.Call):
                f = node.func
                if isinstance(f, ast.Name) and f.id == "print":
                    found.append((line, f"{name}: print outside the human branch"))
                elif (isinstance(f, ast.Attribute) and f.attr == "exit"
                      and getattr(f.value, "id", "") == "sys"):
                    found.append((line, f"{name}: sys.exit"))
                elif (isinstance(f, ast.Attribute) and f.attr in ("write", "writelines")
                      and ((isinstance(f.value, ast.Attribute)
                            and f.value.attr in ("stdout", "stderr"))
                           or (isinstance(f.value, ast.Name) and f.value.id in streams))):
                    found.append((line, f"{name}: direct stream write"))
            if (isinstance(node, ast.Raise) and isinstance(node.exc, (ast.Name, ast.Call))
                    and getattr(getattr(node.exc, "func", node.exc), "id", "") == "SystemExit"):
                found.append((line, f"{name}: raise SystemExit"))
            if (isinstance(node, ast.Attribute) and node.attr in _HUMAN_WRITERS
                    and isinstance(node.value, ast.Name) and node.value.id in aliases):
                found.append((line, f"{name}: output.{node.attr} outside the human branch"))
            if isinstance(node, ast.Name) and node.id in direct and direct[node.id] in _HUMAN_WRITERS:
                found.append((line, f"{name}: output.{direct[node.id]} outside the human branch"))
            ref = node.id if isinstance(node, ast.Name) else (
                node.attr if isinstance(node, ast.Attribute) else None)
            if ref in functions:
                todo.append(ref)
            for child in ast.iter_child_nodes(node):
                visit(child)

        for stmt in fn.body:
            visit(stmt)
    return found


def test_a_mixed_command_refuses_only_through_the_channel_aware_helper():
    functions = _functions(CLI_SOURCE)
    offences = []
    for path, p in _leaves(cli.build_parser()):
        when = p.get_default("machine_when")
        if when is None:
            continue
        offences += [f"scar {' '.join(path)}: line {n}: {why}"
                     for n, why in _machine_branch_writes(
                         functions, p.get_default("func").__name__, when.__name__)]
    assert not offences, (
        "a machine_when command must not write on its own; use _refuse(args, msg) for a "
        "refusal, output.diagnostic(text) for an advisory line on stderr, and output.say/"
        "show only inside the tty=/plain= closures given to output.render:\n"
        + "\n".join(offences))


def _mixed(src, predicate=""):
    return _machine_branch_writes(_functions(src), "h", predicate, source=src)


@pytest.mark.parametrize("src", [
    # an inline refusal
    "def h(args):\n    if not args.path:\n        output.say('no')\n        return 1\n",
    # moved into a nested def that is called, not handed to render
    "def h(args):\n    def _fail():\n        output.say('no')\n        return 1\n    return _fail()\n",
    # stderr, with a variable return, with a statement in between, with a negative code
    "def h(args):\n    print('no', file=sys.stderr)\n    return rc\n",
    "def h(args):\n    print('no', file=sys.stderr)\n    log = 1\n    return 1\n",
    "def h(args):\n    print('no', file=sys.stderr)\n    return -1\n",
    # stdout through print
    "def h(args):\n    print('no')\n    return 1\n",
    # an alias of the module
    "def h(args):\n    o = output\n    o.say('no')\n    return 1\n",
    # direct stream writes and exits
    "def h(args):\n    sys.stderr.write('no')\n    return 1\n",
    "def h(args):\n    sys.stdout.write('no')\n    return 1\n",
    "def h(args):\n    sys.exit(1)\n",
    "def h(args):\n    raise SystemExit(1)\n",
    "def h(args):\n    err = sys.stderr\n    err.write('no')\n    return 1\n",
    # draft-check is no longer a name the guard knows: a raw stderr line fails there too
    "def _cmd_draft_check(args):\n    print('e', file=sys.stderr)\n    return 1\n",
    # the shared console, bypassing say
    "def h(args):\n    output._console().print('no')\n    return 1\n",
    # a helper reached as an attribute, as a callback argument, or by a nested call
    "def h(args):\n    return mod.helper()\ndef helper():\n    output.say('x')\n",
    "def h(args):\n    return run(helper)\ndef helper():\n    output.say('x')\n",
    "def h(args):\n    return helper()\ndef helper():\n    return inner()\ndef inner():\n    print('x')\n",
    # a render closure that also writes outside its role: only tty=/plain= are exempt
    "def h(args):\n    def other():\n        output.say('x')\n"
    "    output.render(data={}, tty=lambda: None, plain=lambda: None)\n    return other()\n",
    # from-imported say
    "from .output import say\ndef h(args):\n    say('x')\n    return 1\n",
])
def test_the_mixed_guard_catches(src):
    entry = "_cmd_draft_check" if "_cmd_draft_check" in src else "h"
    assert _machine_branch_writes(_functions(src), entry, source=src)


@pytest.mark.parametrize("src", [
    # the render closures, as defs, lambdas and a top-level lambda assignment
    "def h(args):\n    def plain():\n        output.say('x')\n"
    "    output.render(data={}, tty=plain, plain=lambda: output.say('y'))\n"
    "    return _refuse(args, 'no')\n",
    "def h(args):\n    plain = lambda: output.say('x')\n"
    "    output.render(data={}, tty=plain, plain=plain)\n    return 0\n",
    # the machine writer and the refusal owner
    "def h(args):\n    output.machine('{}')\n    return _refuse(args, 'no')\n",
    # the one owner of an advisory line on stderr
    "def h(args):\n    output.diagnostic('e')\n    return 0\n",
    # the branch a predicate keeps human
    "def h(args):\n    if not when(args):\n        return life(args)\n    return 0\n"
    "def life(args):\n    output.say('x')\n    return 1\n",
])
def test_the_mixed_guard_leaves_the_human_roles_alone(src):
    assert not _machine_branch_writes(_functions(src), "h", "when", source=src)


def test_every_handler_is_found_in_cli():
    functions = _functions(CLI_SOURCE)
    for path, p in _leaves(cli.build_parser()):
        assert p.get_default("func").__name__ in functions, " ".join(path)


# --- the checks themselves ------------------------------------------------------


@pytest.mark.parametrize("src", [
    'def h(args):\n    print("done")\n',
    'def h(args):\n    print(f"{x}", end="")\n',
    'def h(args):\n    sys.stdout.write("done")\n',
])
def test_the_guard_catches_a_bare_stdout_write(src):
    assert _bare_stdout_writes(src)


@pytest.mark.parametrize("src", [
    'def h(args):\n    print("e", file=sys.stderr)\n',
    'def h(args):\n    output.say("done")\n',
    'def h(args):\n    output.machine("{}")\n',
])
def test_the_guard_leaves_declared_channels_alone(src):
    assert not _bare_stdout_writes(src)


def test_the_guard_follows_a_machine_handler_into_its_helpers():
    src = ("def h(args):\n    return helper()\n"
           "def helper():\n    output.say('x')\n")
    assert _rich_reached(_functions(src), "h")


def test_the_guard_lets_a_machine_handler_use_the_plain_writer():
    src = "def h(args):\n    output.machine('{}')\n"
    assert not _rich_reached(_functions(src), "h")


# --- the declaration is live: output refuses to cross it ------------------------


@pytest.fixture(autouse=True)
def _unbound():
    output.bind(None)
    yield
    output.bind(None)


def test_human_output_is_refused_on_a_machine_channel():
    output.bind("machine")
    with pytest.raises(output.ChannelError):
        output.say("x")


def test_machine_output_is_refused_on_a_human_channel(capsys):
    output.bind("human")
    with pytest.raises(output.ChannelError):
        output.machine("{}")


def test_an_unbound_caller_may_use_either(capsys):
    output.say("a")
    output.machine("b")
    assert capsys.readouterr().out == "a\nb\n"


def test_main_binds_the_declared_channel(capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    seen = []
    monkeypatch.setattr(cli, "_cmd_init", lambda args: seen.append(output.bound()) or 0)
    assert cli.main(["init"]) == 0
    assert seen == ["human"]
    assert output.bound() is None


@pytest.mark.parametrize("argv,expected", [
    (["status"], "human"),
    (["status", "--json"], "machine"),
    (["lint", "--review-queue"], "machine"),
    (["hook", "install"], "human"),
    (["hook", "precheck"], "machine"),
    (["inject"], "machine"),
    (["brief"], "machine"),
])
def test_the_resolved_channel_of_a_mixed_command(argv, expected):
    args = cli.build_parser().parse_args(argv)
    assert cli.resolve_channel(args) == expected


# --- the guard covers the package, not only cli.py (#481) -----------------------

PACKAGE = Path(cli.__file__).parent
# Hot-path modules print the machine output themselves and must never import
# rich, directly or through scar.output (AGENTS.md: the hook path is stdlib-only).
MACHINE_MODULES = {"hooks", "cascade", "codex", "mcp"}
# The one place stdout is written on purpose.
OUTPUT_MODULE = "output"


@pytest.mark.parametrize("src", [
    'def h(a):\n    print("x", file=sys.stdout)\n',
    'def h(a):\n    sys.stdout.write("x")\n',
    'def h(a):\n    sys.stdout.buffer.write(b"x")\n',
    'from sys import stdout\n',
    'def h(a):\n    print("x", file=stdout)\n',
])
def test_the_guard_catches_every_way_to_write_stdout_bare(src):
    assert _bare_stdout_writes(src)


@pytest.mark.parametrize("src", [
    'def h(a):\n    return sys.stdout.isatty()\n',
    'def h(a):\n    print("e", file=sys.stderr)\n',
])
def test_the_guard_leaves_reading_the_terminal_and_stderr_alone(src):
    assert not _bare_stdout_writes(src)


@pytest.mark.parametrize("src", [
    'from .output import say\ndef h(a):\n    say("x")\n',
    'from . import output as o\ndef h(a):\n    o.say("x")\n',
    'from .output import say as s\ndef h(a):\n    s("x")\n',
    'import scar.output as o\ndef h(a):\n    o.show(1)\n',
])
def test_the_guard_resolves_how_output_was_imported(src):
    assert _rich_reached(_functions(src), "h", source=src)


def _modules():
    return sorted(p for p in PACKAGE.glob("*.py") if p.stem != OUTPUT_MODULE)


def test_no_human_module_writes_stdout_bare():
    offences = []
    for path in _modules():
        if path.stem in MACHINE_MODULES:
            continue
        offences += [f"{path.name}:{n}: {why}"
                     for n, why in _bare_stdout_writes(path.read_text(encoding="utf-8"))]
    assert not offences, "\n".join(offences)


def _imports_output_or_rich(source):
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, ast.ImportFrom):
            names = {a.name for a in n.names}
            if (n.module or "").split(".")[-1] == OUTPUT_MODULE or OUTPUT_MODULE in names:
                return True
            if (n.module or "").split(".")[0] == "rich":
                return True
        if isinstance(n, ast.Import) and any(
                a.name.split(".")[0] == "rich" or a.name.endswith(OUTPUT_MODULE) for a in n.names):
            return True
    return False


def test_a_machine_module_never_imports_output_or_rich():
    offenders = [p.name for p in _modules() if p.stem in MACHINE_MODULES
                 and _imports_output_or_rich(p.read_text(encoding="utf-8"))]
    assert not offenders, offenders


def test_only_the_human_modules_import_output():
    allowed = {"cli", "installer"}
    offenders = [p.name for p in _modules() if p.stem not in allowed
                 and _imports_output_or_rich(p.read_text(encoding="utf-8"))]
    assert not offenders, offenders


def test_the_machine_module_list_is_real():
    assert {p.stem for p in _modules()} >= MACHINE_MODULES


# --- scar 0008 end to end: FORCE_COLOR must not reach a pipe (#481) ---------------


@pytest.mark.parametrize("argv", [["status"], ["lint"], ["gc"], ["hook", "status"],
                                  ["skill", "status"], ["agent", "doctor"], ["orphan"]])
def test_a_human_command_piped_through_a_colouring_console_prints_no_escape(
        argv, tmp_path, monkeypatch, capsys):
    import subprocess
    from rich.console import Console
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("HOME", str(tmp_path))
    cli.main(["init"])
    capsys.readouterr()
    monkeypatch.setattr(output, "console", Console(force_terminal=True, color_system="standard"))
    monkeypatch.setattr(output, "is_tty", lambda: False)
    cli.main(argv)
    out = capsys.readouterr().out
    assert out.strip()
    assert "\x1b" not in out


# --- a scar whose text looks like emoji codes reaches a pipe as written (#481) -----


def test_why_and_check_pipe_a_scar_with_emoji_like_text_unchanged(tmp_path, monkeypatch, capsys):
    import subprocess
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "a.py").write_text("x = 1\n")
    cli.main(["init"])
    (tmp_path / ".scars" / "0001-a.deadend.md").write_text(
        "---\nid: 1\ntype: deadend\ntitle: keep :fire: path alive\nseverity: medium\n"
        "confidence: 0.8\ncreated: 2026-06-10\nauthors: [\"claude-code\"]\nanchors:\n"
        "  - path: a.py\nevidence:\n  - commit: abc1234\nstatus: active\n---\n\n"
        "body :fire: and :smile:\n")
    capsys.readouterr()
    for argv in (["why", "a.py"], ["check", "a.py"], ["status"]):
        assert cli.main(argv) == 0
        out = capsys.readouterr().out
        assert ":fire:" in out, argv
        assert "\U0001f525" not in out and "\U0001f604" not in out, argv


# --- output.diagnostic: advisory text for stderr, on either channel (#494) ----------


@pytest.mark.parametrize("channel", [None, "human", "machine"])
def test_a_diagnostic_goes_to_stderr_only_on_any_channel(channel, capsys):
    output.bind(channel)
    output.diagnostic("careful")
    out, err = capsys.readouterr()
    assert (out, err) == ("", "careful\n")


def test_a_diagnostic_is_dropped_when_there_is_no_stderr(monkeypatch, capsys):
    monkeypatch.setattr("sys.stderr", None)
    output.diagnostic("careful")
    assert capsys.readouterr().out == ""
