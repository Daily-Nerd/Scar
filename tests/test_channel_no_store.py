"""A machine invocation with no .scars/ store reports it as machine output (#481).

The channel declared at registration is the only source of the human-or-machine
decision, so an early exit such as "no store" has to read it rather than guess
from a flag. The invocations are derived from the registry: every way a
command's ``machine_when`` can come true, so a command added later is covered.
"""
import argparse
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
