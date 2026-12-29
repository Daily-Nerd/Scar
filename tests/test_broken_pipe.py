"""A reader of stdout that leaves early ends the command quietly (#551).

The real CLI runs in a child process, because the failures under test happen at
the edges of a process: a write into a closed pipe, and the flush the
interpreter does at shutdown. HOME and SCAR_STATE_DIR are temp directories.
"""

import io
import json
import os
import subprocess
import sys

import pytest

from scar import output
from scar.cli import main

CLOSED = 141  # 128 + SIGPIPE, what a shell reports for head's upstream

RUN = "import sys; from scar.cli import main; sys.exit(main(sys.argv[1:]))"
# The terminal renderers, over a pipe: is_tty is the seam output.py offers.
RUN_RICH = "from scar import output; output.is_tty = lambda: True; " + RUN


def _env(tmp_path, repos=0, **extra):
    home, state = tmp_path / "home", tmp_path / "state"
    home.mkdir(exist_ok=True)
    state.mkdir(exist_ok=True)
    (state / "firing-log.jsonl").write_text("".join(
        json.dumps({"ts": "2026-01-01T00:00:00", "repo": f"/nowhere/repo-{i:05d}",
                    "scars": [1], "path": "a.py"}) + "\n"
        for i in range(repos)))
    return {**os.environ, "HOME": str(home), "SCAR_STATE_DIR": str(state),
            "CODEX_HOME": str(home / ".codex"), **extra}


def _read_one_line_then_close(tmp_path, code, argv, env):
    err = tmp_path / "stderr"
    with err.open("wb") as sink:
        proc = subprocess.Popen([sys.executable, "-c", code, *argv], env=env,
                                cwd=tmp_path, stdout=subprocess.PIPE, stderr=sink)
        first = proc.stdout.readline()
        proc.stdout.close()
        status = proc.wait(timeout=120)
    return first, status, err.read_text()


def _with_no_reader(tmp_path, code, argv, env, stdin=b""):
    """The reader is gone before the command starts, so output small enough to
    stay buffered fails for certain, at the flush."""
    read_end, write_end = os.pipe()
    os.close(read_end)
    try:
        proc = subprocess.run([sys.executable, "-c", code, *argv], env=env, cwd=tmp_path,
                              input=stdin, stdout=write_end, stderr=subprocess.PIPE,
                              timeout=120)
    finally:
        os.close(write_end)
    return proc.returncode, proc.stderr.decode()


@pytest.mark.parametrize("code,repos", [(RUN, 1000), (RUN_RICH, 600)], ids=["plain", "rich"])
def test_large_output_into_a_reader_that_takes_one_line(tmp_path, code, repos):
    env = _env(tmp_path, repos)
    argv = ["stats", "--all-repos"]
    whole = subprocess.run([sys.executable, "-c", code, *argv], env=env, cwd=tmp_path,
                           capture_output=True, timeout=120)
    assert whole.returncode == 0
    assert len(whole.stdout) > 2 * 65536, "output must overflow the pipe buffer"

    first, status, stderr = _read_one_line_then_close(tmp_path, code, argv, env)
    assert first
    assert (status, stderr) == (CLOSED, "")


@pytest.mark.parametrize("unbuffered", ["", "1"], ids=["buffered", "unbuffered"])
@pytest.mark.parametrize("argv", [["stats", "--all-repos"], ["--help"],
                                  ["stats", "--help"], ["--version"]],
                         ids=" ".join)
def test_small_output_and_argparse_output_with_no_reader(tmp_path, argv, unbuffered):
    env = _env(tmp_path, 1, PYTHONUNBUFFERED=unbuffered)
    assert _with_no_reader(tmp_path, RUN, argv, env) == (CLOSED, "")


def test_an_mcp_client_that_stops_reading_ends_the_server_quietly(tmp_path):
    ping = b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n'
    assert _with_no_reader(tmp_path, RUN, ["mcp"], _env(tmp_path), ping) == (CLOSED, "")


@pytest.mark.parametrize("prelude", ["", "print('x' * 10)\n    "],
                         ids=["stdout-untouched", "stdout-pending"])
def test_a_broken_pipe_from_anything_but_stdout_is_still_reported(tmp_path, prelude):
    code = (
        "import sys\nfrom scar import cli\n"
        "def boom(args):\n"
        f"    {prelude}raise BrokenPipeError(32, 'from-a-child-process')\n"
        "cli._cmd_status = boom\n"
        "sys.exit(cli.main(['status']))\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], env=_env(tmp_path), cwd=tmp_path,
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 1
    assert "BrokenPipeError" in proc.stderr and "from-a-child-process" in proc.stderr


def test_an_in_process_caller_gets_its_stdout_back(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(os, "environ", _env(tmp_path, 1))
    before = sys.stdout
    assert main(["stats", "--all-repos"]) == 0
    assert sys.stdout is before
    assert "1 repo(s)" in capsys.readouterr().out
    assert output.bound() is None


# --- The same handling, called directly ------------------------------------------


@pytest.mark.parametrize("command", [
    lambda: print("x"),
    lambda: sys.stdout.writelines(["x\n"]),
    lambda: sys.stdout.buffer.write(b"x"),
    lambda: (print("x"), sys.exit(0)),
], ids=["print", "writelines", "buffer", "sys-exit"])
def test_every_way_to_write_marks_the_closed_reader(monkeypatch, command):
    read_end, write_end = os.pipe()
    os.close(read_end)
    stream = open(write_end, "w")
    monkeypatch.setattr(sys, "stdout", stream)
    assert output.run_until_reader_leaves(command) == CLOSED
    assert sys.stdout is stream
    stream.close()  # flushes what is still buffered: devnull takes it, no error


def _next_free_descriptor():
    fd = os.open(os.devnull, os.O_RDONLY)
    os.close(fd)
    return fd


def test_a_stdout_with_no_descriptor_is_handled_and_leaks_none(monkeypatch):
    class NoReader(io.StringIO):
        def write(self, text):
            raise BrokenPipeError(32, "Broken pipe")

    monkeypatch.setattr(sys, "stdout", NoReader())
    before = _next_free_descriptor()
    assert output.run_until_reader_leaves(lambda: print("x")) == CLOSED
    assert _next_free_descriptor() == before


def test_a_process_with_no_stdout_keeps_the_command_status(monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    assert output.run_until_reader_leaves(lambda: 3) == 3
