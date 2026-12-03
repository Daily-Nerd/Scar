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


def _is_bare_stdout(node):
    """print(...) with no file=, or sys.stdout used directly."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
        return not any(k.arg == "file" for k in node.keywords)
    return (isinstance(node, ast.Attribute) and node.attr == "stdout"
            and isinstance(node.value, ast.Name) and node.value.id == "sys")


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


def _rich_reached(functions, entry):
    """Lines where a handler reaches rich: any scar.output call but machine()."""
    found = []
    for name in sorted(_reachable(functions, entry)):
        for n in ast.walk(functions[name]):
            if (isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
                    and n.value.id == "output" and n.attr != "machine"):
                found.append((n.lineno, f"{name} reaches output.{n.attr}"))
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
