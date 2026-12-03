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
# straight to the human writer raises ChannelError the day a flag flips the
# channel. Only the code that runs on the human branch may use say / show: the
# closures handed to ``output.render`` (``plain`` / ``tty``) and, for ``hook``,
# the branch guarded by the predicate itself. Everything else, refusals above
# all, goes through ``_refuse``, which reads the bound channel. A refusal that
# is written to stderr leaves a machine reader with an empty stdout, so it
# counts too. tests/test_channel_no_store.py runs the refusals for real.


def _is_output_call(node):
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name) and node.func.value.id == "output"
            and node.func.attr in ("say", "show"))


def _is_stderr_print(node):
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == "print"):
        return False
    file = next((k.value for k in node.keywords if k.arg == "file"), None)
    return (isinstance(file, ast.Attribute) and file.attr == "stderr")


def _returns_nonzero(stmt):
    return (isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.Constant)
            and stmt.value.value not in (0, None))


def _machine_branch_writes(functions, entry, predicate="", refusal="_refuse"):
    """Writes to the human channel (say / show) or refusals on stderr that a
    mixed handler makes outside its human-only code: nested defs and lambdas
    (the render closures) are skipped, as is the body of ``if not <predicate>``;
    module-level functions it calls directly are followed."""
    found, seen, todo = [], set(), [entry]
    while todo:
        name = todo.pop()
        if name in seen or name == refusal or name not in functions:
            continue
        seen.add(name)

        def walk(stmts):
            for i, stmt in enumerate(stmts):
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if (isinstance(stmt, ast.If) and isinstance(stmt.test, ast.UnaryOp)
                        and isinstance(stmt.test.op, ast.Not)
                        and isinstance(stmt.test.operand, ast.Call)
                        and getattr(stmt.test.operand.func, "id", None) == predicate):
                    walk(stmt.orelse)
                    continue
                blocks = [getattr(stmt, f) for f in ("body", "orelse", "finalbody")
                          if isinstance(getattr(stmt, f, None), list)]
                blocks += [h.body for h in getattr(stmt, "handlers", [])]
                shallow = [n for f, v in ast.iter_fields(stmt)
                           if not isinstance(v, list) or f not in ("body", "orelse", "finalbody", "handlers")
                           for n in (v if isinstance(v, list) else [v]) if isinstance(n, ast.AST)]
                for top in shallow:
                    for n in _walk_no_closures(top):
                        if _is_output_call(n):
                            found.append((n.lineno, f"{name}: output.{n.func.attr} outside the human branch"))
                        elif (_is_stderr_print(n) and i + 1 < len(stmts)
                              and _returns_nonzero(stmts[i + 1])):
                            found.append((n.lineno, f"{name}: refusal on stderr"))
                        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
                            todo.append(n.func.id)
                for b in blocks:
                    walk(b)

        walk(functions[name].body)
    return found


def _walk_no_closures(node):
    yield node
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.Lambda, ast.FunctionDef)):
            continue
        yield from _walk_no_closures(child)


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
    assert not offences, "\n".join(offences)


def test_the_mixed_guard_catches_an_inline_refusal():
    src = ("def h(args):\n    if not args.path:\n        output.say('no')\n        return 1\n")
    assert _machine_branch_writes(_functions(src), "h")


def test_the_mixed_guard_catches_a_refusal_on_stderr():
    src = ("def h(args):\n    print('no', file=sys.stderr)\n    return 1\n")
    assert _machine_branch_writes(_functions(src), "h")


def test_the_mixed_guard_follows_a_helper_the_handler_calls_directly():
    src = ("def h(args):\n    return helper()\n"
           "def helper():\n    output.say('x')\n    return 1\n")
    assert _machine_branch_writes(_functions(src), "h")


def test_the_mixed_guard_leaves_the_human_branch_alone():
    src = ("def h(args):\n    def plain():\n        output.say('x')\n"
           "    output.render(data={}, tty=plain, plain=lambda: output.say('y'))\n"
           "    return _refuse(args, 'no')\n")
    assert not _machine_branch_writes(_functions(src), "h")


def test_the_mixed_guard_skips_the_branch_a_predicate_keeps_human():
    src = ("def h(args):\n    if not when(args):\n        return life(args)\n    return 0\n"
           "def life(args):\n    output.say('x')\n    return 1\n")
    assert not _machine_branch_writes(_functions(src), "h", "when")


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
