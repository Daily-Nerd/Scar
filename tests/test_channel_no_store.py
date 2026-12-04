"""A machine invocation with no .scars/ store reports it as machine output (#481).

The channel declared at registration is the only source of the human-or-machine
decision, so an early exit such as "no store" has to read it rather than guess
from a flag. The invocations are derived from the registry: every way a
command's ``machine_when`` can come true, so a command added later is covered.
"""
import argparse
import contextlib
import io
import json
import subprocess

import pytest

from scar import cli


def _leaves(parser, path=()):
    groups = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    if not groups:
        yield path, parser
        return
    for action in groups:
        for name, sub in action.choices.items():
            yield from _leaves(sub, path + (name,))


def _positional_value(action):
    if action.choices:
        return [next(iter(action.choices))]
    if action.nargs == "?":
        return []
    return ["x.py"]


def _required_argv(parser):
    argv = []
    for a in parser._actions:
        if isinstance(a, (argparse._HelpAction, argparse._VersionAction)):
            continue
        if not a.option_strings:
            argv += _positional_value(a)
        elif a.required:
            argv += [a.option_strings[0], "1" if a.type is int else "x"]
    return argv


def machine_invocations():
    """argv for every way a command's machine_when comes true."""
    found = []
    for path, p in _leaves(cli.build_parser()):
        if p.get_default("machine_when") is None:
            continue
        base = list(path) + _required_argv(p)
        variants = [[]]
        for a in p._actions:
            if isinstance(a, argparse._StoreTrueAction) and a.option_strings:
                variants.append([a.option_strings[0]])
            if not a.option_strings and a.choices:
                variants += [("choice", c) for c in a.choices]
        for v in variants:
            argv = list(base)
            if isinstance(v, tuple):
                argv[len(path)] = v[1]
            else:
                argv += v
            try:
                args = cli.build_parser().parse_args(argv)
            except SystemExit:
                continue
            if args.machine_when(args) and argv not in found:
                found.append(argv)
    return found


INVOCATIONS = machine_invocations()


def test_the_registry_yields_every_mixed_command_invocation():
    flat = {" ".join(a) for a in INVOCATIONS}
    for needed in ("status --json", "lint --json", "lint --review-queue", "check x.py --json",
                   "why x.py --json", "stats --json", "gc --json", "sweep --json",
                   "hook precheck"):
        assert needed in flat, needed


@pytest.mark.parametrize("argv", INVOCATIONS, ids=lambda a: " ".join(a))
def test_a_machine_invocation_without_a_store_reports_it_as_machine_output(
        argv, tmp_path, monkeypatch, capsys):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    rc = cli.main(argv)               # a ChannelError would propagate from here
    out = capsys.readouterr().out
    assert rc in (0, 1)
    assert "\x1b" not in out
    if "--review-queue" in argv:
        assert out == cli.NO_STORE_MESSAGE + "\n"
    elif argv[0] == "draft-check":
        # needs no store: it reports on the repo's git state, as JSON here
        assert isinstance(json.loads(out), dict)
    elif out.strip():
        assert json.loads(out) == {"error": cli.NO_STORE_MESSAGE}
    else:
        # a runtime hook has no store to read and says nothing
        assert argv[0] in ("hook", "draft-check"), argv


# --- every refusal of a mixed command is machine output (#494) ---------------------
#
# #481 made the declared channel the only source of the human-or-machine choice,
# and the runtime bind raises ChannelError when a command crosses it. A traceback
# is how that raise shows up for a user, so every outcome of a mixed command has
# to be machine output, argument and precondition errors included: one JSON
# object on stdout (plain markdown for --review-queue), no traceback, and the
# exit code the human path returns.
#
# The argv set is derived from the registry, not listed: every machine
# invocation, widened by (a) each optional positional left out, (b) each other
# flag switched on next to it, (c) each value option given a value no command
# accepts. Each is run against three states a precondition can be in: no store,
# a store outside a git repository, a store inside one. draft-check is left out:
# it is advisory and exits 0 whatever happens (#117), its output paths are #489.

STATES = ("no-store", "store-no-git", "store-and-git")
MACHINE_FLAGS = ("--json", "--review-queue")


def _subparser(argv):
    p = cli.build_parser()
    for tok in argv:
        groups = [a for a in p._actions if isinstance(a, argparse._SubParsersAction)]
        if not groups or tok not in groups[0].choices:
            break
        p = groups[0].choices[tok]
    return p


def _widen(argv):
    """The invocations a mixed command's parser lets through that are one small
    step from the registered one: the cases a handler, not argparse, must judge."""
    p = _subparser(argv)
    out = [argv]
    for a in p._actions:
        if isinstance(a, (argparse._HelpAction, argparse._VersionAction)):
            continue
        if not a.option_strings and a.nargs in ("?", "*"):
            out.append([t for t in argv if t != "x.py"])
        if isinstance(a, argparse._StoreTrueAction) and a.option_strings[0] not in argv:
            out.append(argv + [a.option_strings[0]])
        if (a.option_strings and isinstance(a, argparse._StoreAction)
                and a.option_strings[0] not in argv and a.choices is None):
            # argparse rejects a non-number for an int option, so a number the
            # handler may refuse (zero, negative, an id nothing carries) is tried.
            for value in (("0", "-1", "999999") if a.type is int else ("!bad",)):
                out.append(argv + [a.option_strings[0], value])
    return out


def _canonical(argv):
    """An invocation by its positionals and its option groups (a flag with its
    value), so the same flags in another order count once."""
    head, groups = [], []
    for tok in argv:
        if tok.startswith("--"):
            groups.append([tok])
        elif groups:
            groups[-1].append(tok)
        else:
            head.append(tok)
    return tuple(head), frozenset(tuple(g) for g in groups)


def _refusal_argvs():
    seen = {}
    for argv in INVOCATIONS:
        if argv[0] == "draft-check" or not any(f in argv for f in MACHINE_FLAGS):
            continue
        # two steps, so a flag next to a value (--apply with --id 999999) is reached
        for v in [w for step in _widen(argv) for w in _widen(step)]:
            key = _canonical(v)
            if key not in seen:
                try:
                    with contextlib.redirect_stderr(io.StringIO()):
                        cli.build_parser().parse_args(v)
                except SystemExit:
                    continue    # argparse owns this one: usage on stderr, exit 2
                seen[key] = v
    return list(seen.values())


REFUSAL_ARGVS = _refusal_argvs()


_SYMBOL_SCAR = """---
id: 1
type: landmine
title: symbol only
severity: low
confidence: 0.5
created: 2026-12-03
authors: [test]
anchors:
  - symbol: x.py::gone
evidence:
  - note: t
status: active
---

Body.
"""


def _arrange(state, root, monkeypatch):
    root.mkdir()
    monkeypatch.chdir(root)
    monkeypatch.setenv("SCAR_STATE_DIR", str(root / "state"))
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    if state != "store-no-git":
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    if state != "no-store":
        (root / "x.py").write_text("x = 1\n")
        cli.main(["init"])
        # Symbol-anchored scars the gates cannot judge without the extra
        # (#492): the only way a --fail-* flag refuses, so the matrix reaches it.
        monkeypatch.setattr("scar.symbols.symbols_available", lambda: False)
        if state == "store-and-git":
            subprocess.run(["git", "add", "x.py"], cwd=root, check=True)
        (root / ".scars" / "0001-sym.landmine.md").write_text(_SYMBOL_SCAR)
        (root / ".scars" / "0002-mixed.landmine.md").write_text(
            _SYMBOL_SCAR.replace("id: 1", "id: 2").replace(
                "  - symbol: x.py::gone", "  - path: x.py\n  - symbol: x.py::gone"))


def test_the_refusal_matrix_reaches_the_known_argument_errors():
    flat = {" ".join(a) for a in REFUSAL_ARGVS}
    for needed in ("check --json", "stats --json --since !bad", "orphan --json --apply",
                   "reanchor --json --apply", "sweep --json"):
        assert needed in flat, needed


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("argv", REFUSAL_ARGVS, ids=lambda a: " ".join(a))
def test_a_mixed_command_refusal_is_machine_output_with_the_human_exit_code(
        argv, state, tmp_path, monkeypatch, capsys):
    _arrange(state, tmp_path / "machine", monkeypatch)
    capsys.readouterr()
    rc = cli.main(argv)               # a ChannelError would propagate from here
    out, err = capsys.readouterr()
    assert "Traceback" not in err and "ChannelError" not in err
    assert rc == 0 or err == ""       # SPEC 9.6: a refusal leaves stderr empty
    assert "\x1b" not in out
    if "--review-queue" not in argv:
        json.loads(out)               # exactly one JSON document, refusal or result

    human = [t for t in argv if t not in MACHINE_FLAGS]
    _arrange(state, tmp_path / "human", monkeypatch)
    capsys.readouterr()
    assert cli.main(human) == rc


def test_an_inverted_stats_window_is_json_on_stdout_and_stderr_for_a_person(
        tmp_path, monkeypatch, capsys):
    _arrange("store-and-git", tmp_path / "w", monkeypatch)
    capsys.readouterr()
    window = ["--since", "2030-01-02", "--until", "2030-01-01"]
    message = "--since (2030-01-02) is after --until (2030-01-01)"
    assert cli.main(["stats", "--json", *window]) == 1
    out, err = capsys.readouterr()
    assert json.loads(out) == {"error": message} and err == ""
    assert cli.main(["stats", *window]) == 1
    out, err = capsys.readouterr()
    assert out == "" and err == message + "\n"


@pytest.mark.parametrize("argv", (
    ["lint", "--json", "--fail-orphans"],
    ["lint", "--json", "--fail-partial-rot"],
    ["lint", "--review-queue", "--fail-orphans"]))
def test_a_refused_gate_leaves_stderr_empty_on_the_machine_channel(
        argv, tmp_path, monkeypatch, capsys):
    """#492: the refusal exits 1 with the reason in the output, never stderr."""
    _arrange("store-and-git", tmp_path / "g", monkeypatch)
    capsys.readouterr()
    assert cli.main(argv) == 1
    out, err = capsys.readouterr()
    assert err == ""
    if "--json" in argv:
        assert json.loads(out)["gates_refused"]
