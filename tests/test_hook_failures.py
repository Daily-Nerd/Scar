"""Internal hook failures are recorded, never discarded (#420).

Hooks fail open: an internal error exits 0 so the user's edit or commit is
never blocked. The failure itself used to vanish with it, which made a hook
that crashes on every run look exactly like a hook with nothing to say.
"""
import ast
import io
import json
import subprocess
from pathlib import Path

import pytest

from scar import cascade, codex, hooks
from scar.cli import main
from scar.store import init_scars

SRC = Path(__file__).resolve().parent.parent / "src" / "scar"


def boom(*_a, **_k):
    raise RuntimeError("simulated internal failure")


def _stdin(monkeypatch, payload):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))


def _failures():
    path = hooks.hook_failures_path()
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def _malformed():
    path = hooks.malformed_payloads_path()
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    init_scars(tmp_path)
    return tmp_path


# ---------------------------------------------------------------------------
# Each in-scope hook, driven through the CLI entrypoint users run: exit 0,
# exactly one record with its own name
# ---------------------------------------------------------------------------

EDIT = {"tool_input": {"file_path": "/tmp/x.py", "content": "x"}}
COMMAND = {"tool_input": {"command": "ls"}}


def _precheck(monkeypatch):
    monkeypatch.setattr(hooks.ScarStore, "discover", boom)
    _stdin(monkeypatch, EDIT)
    return main(["hook", "precheck"])


def _posttool(monkeypatch):
    monkeypatch.setattr(hooks.ScarStore, "discover", boom)
    _stdin(monkeypatch, EDIT)
    return main(["hook", "posttool"])


def _precheck_command(monkeypatch):
    monkeypatch.setattr(hooks.ScarStore, "discover", boom)
    _stdin(monkeypatch, COMMAND)
    return main(["hook", "precheck-command"])


def _codex_pretool(monkeypatch):
    monkeypatch.setattr(codex, "_targets", boom)
    _stdin(monkeypatch, {"tool_name": "apply_patch", "tool_input": {}})
    return main(["hook", "codex-pretool"])


def _codex_posttool(monkeypatch):
    monkeypatch.setattr(codex, "_targets", boom)
    _stdin(monkeypatch, {"tool_name": "apply_patch",
                         "tool_response": {"exit_code": 0}})
    return main(["hook", "codex-posttool"])


def _codex_session_notice(monkeypatch):
    monkeypatch.setattr(codex, "_session_notice_payload", boom)
    _stdin(monkeypatch, {})
    return main(["hook", "codex-session-notice"])


def _cascade(monkeypatch):
    monkeypatch.setitem(cascade.EVENTS, "pre_write_code", boom)
    _stdin(monkeypatch, {"agent_action_name": "pre_write_code"})
    return main(["cascade-hook"])


HANDLERS = [
    ("precheck", _precheck),
    ("posttool", _posttool),
    ("precheck-command", _precheck_command),
    ("codex-pretool", _codex_pretool),
    ("codex-posttool", _codex_posttool),
    ("codex-session-notice", _codex_session_notice),
    ("cascade-hook", _cascade),
]


@pytest.mark.parametrize("name,drive", HANDLERS, ids=[n for n, _ in HANDLERS])
def test_handler_fails_open_and_records_one_line(name, drive, repo, monkeypatch, capsys):
    assert drive(monkeypatch) == 0
    rows = _failures()
    assert len(rows) == 1
    assert rows[0]["hook"] == name
    assert rows[0]["exc_type"] == "RuntimeError"
    assert "simulated internal failure" in rows[0]["message"]
    assert rows[0]["ts"]
    assert rows[0]["repo"]
    assert capsys.readouterr().out == ""


OWNERS = [
    (hooks, "precheck"), (hooks, "posttool"), (hooks, "precheck_command"),
    (hooks, "_precheck_command_payload"),
    (codex, "pretool"), (codex, "posttool"), (codex, "session_notice"),
    (cascade, "cascade_hook"),
]


@pytest.mark.parametrize("mod,fn", OWNERS, ids=[f"{m.__name__}.{f}" for m, f in OWNERS])
def test_entrypoint_handlers_do_not_record_failures_themselves(mod, fn):
    # run_fail_open is the one owner of the fail-open rule. A handler that
    # records its own failure is a second copy of it (#473).
    import inspect
    assert "record_hook_failure" not in inspect.getsource(getattr(mod, fn))


def test_firing_log_writer_records_its_own_failure(repo, monkeypatch):
    from scar.store import ScarStore
    monkeypatch.setattr(hooks, "firing_log_path", boom)
    hooks._log_firing(ScarStore(repo, repo / ".scars"), "x.py", [],
                      signals=hooks.NO_CALL_SIGNALS)
    rows = _failures()
    assert [(r["hook"], r["exc_type"]) for r in rows] == [("firing-log", "RuntimeError")]


def test_violation_log_writer_records_its_own_failure(repo, monkeypatch):
    from scar.store import ScarStore
    monkeypatch.setattr(hooks, "firing_log_path", boom)
    hooks._log_violation_firing(ScarStore(repo, repo / ".scars"), "x.py", [],
                                signals=hooks.NO_CALL_SIGNALS)
    rows = _failures()
    assert [(r["hook"], r["exc_type"]) for r in rows] == [("violation-log", "RuntimeError")]


def test_draft_check_fails_open_and_records(repo, monkeypatch):
    import scar.draftcheck as draftcheck
    monkeypatch.setattr(draftcheck, "analyze", boom)
    assert main(["draft-check", "--from-hook"]) == 0
    rows = _failures()
    assert [(r["hook"], r["exc_type"]) for r in rows] == [("draft-check", "RuntimeError")]


# ---------------------------------------------------------------------------
# The recorder itself
# ---------------------------------------------------------------------------

def test_recorder_never_raises_on_an_unusable_state_dir(tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("not a dir")
    monkeypatch.setenv("SCAR_STATE_DIR", str(blocker / "sub"))
    hooks.record_hook_failure("precheck", RuntimeError("x"))  # must not raise


def test_a_failing_handler_still_exits_zero_with_an_unusable_state_dir(
        tmp_path, repo, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("not a dir")
    monkeypatch.setenv("SCAR_STATE_DIR", str(blocker / "sub"))
    assert _precheck(monkeypatch) == 0


def test_recorder_never_raises_on_a_hostile_exception(monkeypatch):
    class Hostile(Exception):
        def __str__(self):
            raise ValueError("str() is broken")

    hooks.record_hook_failure("precheck", Hostile())  # must not raise


def test_message_is_truncated_and_stays_one_line(repo):
    hooks.record_hook_failure("precheck", RuntimeError("a\nb" + "z" * 5000))
    (row,) = _failures()
    assert len(row["message"]) <= hooks.HOOK_FAILURE_MESSAGE_MAX
    assert "\n" not in json.dumps(row)


def test_size_cap_keeps_the_newest_half(repo, monkeypatch):
    monkeypatch.setattr(hooks, "HOOK_FAILURE_LOG_MAX_BYTES", 2000)
    for i in range(60):
        hooks.record_hook_failure("precheck", RuntimeError(f"failure number {i}"))
    path = hooks.hook_failures_path()
    assert path.stat().st_size <= 2000
    rows = _failures()
    assert rows[-1]["message"] == "failure number 59"
    assert 0 < len(rows) < 60
    numbers = [int(r["message"].rsplit(" ", 1)[1]) for r in rows]
    assert numbers == sorted(numbers)
    assert all(isinstance(r, dict) for r in rows)  # no half-cut line survives


def test_below_the_cap_nothing_is_dropped(repo):
    for i in range(5):
        hooks.record_hook_failure("precheck", RuntimeError(f"n {i}"))
    assert len(_failures()) == 5


# ---------------------------------------------------------------------------
# Doctor
# ---------------------------------------------------------------------------

def test_doctor_reports_a_recorded_failure_per_hook(repo, capsys):
    hooks.record_hook_failure("precheck", RuntimeError("first"))
    hooks.record_hook_failure("precheck", KeyError("second"))
    hooks.record_hook_failure("posttool", ValueError("other"))
    assert main(["agent", "doctor"]) == 0
    out = capsys.readouterr().out
    assert "precheck: 2 internal failure(s)" in out
    assert "KeyError" in out and "second" in out
    assert "posttool: 1 internal failure(s)" in out
    assert "ValueError" in out


def test_doctor_prints_nothing_extra_without_a_file(repo, capsys):
    from scar.agent import doctor
    assert not hooks.hook_failures_path().exists()
    assert not any("internal failure" in ln for ln in doctor(repo))


def test_doctor_prints_nothing_extra_for_an_empty_file(repo):
    from scar.agent import doctor
    hooks.hook_failures_path().write_text("")
    assert not any("internal failure" in ln for ln in doctor(repo))


def test_doctor_survives_garbage_lines(repo):
    from scar.agent import doctor
    hooks.hook_failures_path().write_text("not json\n[]\n{\"hook\": 3}\n")
    doctor(repo)  # must not raise


def test_doctor_exit_code_does_not_change(repo, capsys):
    hooks.record_hook_failure("precheck", RuntimeError("x"))
    assert main(["agent", "doctor"]) == 0


def test_doctor_shows_the_age_of_the_last_failure(repo, capsys):
    hooks.record_hook_failure("precheck", RuntimeError("fresh"))
    assert main(["agent", "doctor"]) == 0
    assert "last 0 day(s) ago" in capsys.readouterr().out


def test_doctor_age_counts_days_from_the_last_row(repo):
    from datetime import datetime, timedelta
    from scar.agent import doctor
    old = (datetime.now() - timedelta(days=3, hours=1)).strftime("%Y-%m-%dT%H:%M:%S")
    hooks.hook_failures_path().write_text(json.dumps(
        {"ts": old, "hook": "posttool", "exc_type": "KeyError", "message": "m"}) + "\n")
    (line,) = [ln for ln in doctor(repo) if "internal failure" in ln]
    assert "last 3 day(s) ago" in line
    assert "internal failure(s)" in line  # wording the doctor colouring matches


def test_doctor_without_a_readable_timestamp_still_lists_the_failure(repo):
    from scar.agent import doctor
    hooks.hook_failures_path().write_text(json.dumps(
        {"ts": "garbage", "hook": "posttool", "exc_type": "KeyError", "message": "m"}) + "\n")
    (line,) = [ln for ln in doctor(repo) if "internal failure" in ln]
    assert "day(s) ago" not in line
    assert "KeyError" in line


# ---------------------------------------------------------------------------
# The dispatcher fails open for every kind (#428)
# ---------------------------------------------------------------------------

def _all_kinds():
    return ([(k, hooks.HANDLERS) for k in hooks.HANDLERS]
            + [(k, codex.HANDLERS) for k in codex.HANDLERS])


KINDS = _all_kinds()


@pytest.mark.parametrize("kind,table", KINDS, ids=[k for k, _ in KINDS])
def test_dispatcher_converts_an_internal_error_to_exit_zero(
        kind, table, repo, monkeypatch, capsys):
    monkeypatch.setitem(table, kind, boom)
    assert main(["hook", kind]) == 0
    (row,) = _failures()
    assert row["hook"] == kind
    assert row["exc_type"] == "RuntimeError"
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("kind,table", KINDS, ids=[k for k, _ in KINDS])
@pytest.mark.parametrize("payload", [[1, 2], "text", 7],
                         ids=["list", "string", "number"])
def test_a_non_object_payload_exits_zero_and_is_rejected_for_every_kind(
        kind, table, payload, repo, monkeypatch):
    # #514: rejected at the boundary, so it is a malformed payload, not an
    # internal failure (the pipeline did not break, the host sent junk).
    _stdin(monkeypatch, payload)
    assert main(["hook", kind]) == 0
    assert _failures() == []
    assert [r["hook"] for r in _malformed()] == [kind]


def test_a_non_string_cwd_exits_zero_and_is_rejected(repo, monkeypatch):
    _stdin(monkeypatch, {"cwd": 12})
    assert main(["hook", "session-notice"]) == 0
    assert _failures() == []
    assert [r["hook"] for r in _malformed()] == ["session-notice"]


def test_a_scar_file_with_invalid_utf8_is_reported_not_an_internal_failure(
        repo, monkeypatch, capsys):
    # #439: an undecodable scar file is an unparseable scar, named in the
    # notice like one with no frontmatter. It is no longer a crash that the
    # dispatcher has to catch, so no failure line is recorded for it.
    (repo / ".scars" / "0001-bad.md").write_bytes(b"---\ntitle: \xff\xfe\n---\n")
    _stdin(monkeypatch, {"cwd": str(repo)})
    assert main(["hook", "session-notice"]) == 0
    assert _failures() == []
    out = capsys.readouterr().out
    assert "0001-bad.md" in out and "can never fire" in out


def test_a_transcript_line_that_is_a_json_scalar_does_not_break_stop_drafter(
        repo, monkeypatch):
    transcript = repo / "t.jsonl"
    transcript.write_text("7\n[1]\n")
    _stdin(monkeypatch, {"cwd": str(repo), "session_id": "s1",
                         "transcript_path": str(transcript)})
    assert main(["hook", "stop-drafter"]) == 0


def test_an_unwritable_state_dir_does_not_break_stop_drafter(
        tmp_path, repo, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("not a dir")
    monkeypatch.setenv("SCAR_STATE_DIR", str(blocker / "sub"))
    transcript = repo / "t.jsonl"
    transcript.write_text(json.dumps({"type": "assistant", "message": {
        "content": "I'll revert that, it did not work"}}) + "\n")
    _stdin(monkeypatch, {"cwd": str(repo), "session_id": "s2",
                         "transcript_path": str(transcript)})
    assert main(["hook", "stop-drafter"]) == 0


def test_a_deliberate_nonzero_exit_is_not_turned_into_zero(repo, monkeypatch):
    monkeypatch.setitem(hooks.HANDLERS, "precheck", lambda: 2)
    assert main(["hook", "precheck"]) == 2
    assert _failures() == []


def test_the_dispatcher_does_not_swallow_keyboard_interrupt(repo, monkeypatch):
    def interrupted():
        raise KeyboardInterrupt
    monkeypatch.setitem(hooks.HANDLERS, "precheck", interrupted)
    with pytest.raises(KeyboardInterrupt):
        main(["hook", "precheck"])
    assert _failures() == []


# ---------------------------------------------------------------------------
# draft-check by hand speaks on stderr; from the hook it stays silent
# ---------------------------------------------------------------------------

def test_draft_check_by_hand_prints_one_stderr_line(repo, monkeypatch, capsys):
    import scar.draftcheck as draftcheck
    monkeypatch.setattr(draftcheck, "analyze", boom)
    assert main(["draft-check"]) == 0
    cap = capsys.readouterr()
    assert cap.out == ""
    lines = cap.err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("scar draft-check: internal error (RuntimeError: ")
    assert str(hooks.hook_failures_path()) in lines[0]
    assert "exit code stays 0" in lines[0]


def test_draft_check_from_hook_prints_nothing(repo, monkeypatch, capsys):
    import scar.draftcheck as draftcheck
    monkeypatch.setattr(draftcheck, "analyze", boom)
    assert main(["draft-check", "--from-hook"]) == 0
    cap = capsys.readouterr()
    assert (cap.out, cap.err) == ("", "")


# ---------------------------------------------------------------------------
# Structural guard: no silent catch-all can appear
# ---------------------------------------------------------------------------

# Every other catch-all in the package is a narrow, expected fallback or a
# non-hook helper. Pinned by (module, function) so a NEW silent handler fails
# this test until someone classifies it on purpose.
OUT_OF_SCOPE = {
    ("atomic.py", "atomic_write_text"),   # cleans the temp file, then re-raises
    ("cascade.py", "_remember_fired"),    # block-once state write, returns False
    ("cli.py", "_firing_reviews"),        # status/lint helper, "nothing to escalate"
    ("cli.py", "_stdin_is_a_terminal"),   # capability probe
    ("firing_log.py", "call_identity"),   # unparseable log row, skipped
    ("cli.py", "_parse_window_bound"),    # bad date text -> None
    ("cli.py", "_filter_window"),         # undated rows are counted, not lost
    ("firing_log.py", "read_firing_log_records"),  # blanket per-line reader (scar 12)
    ("firing_log.py", "_tail_lines"),  # the tail half of that reader: unreadable = no records (scar 12)
    ("firing_log.py", "_parse_lines"),    # the shared per-line parser (scar 12)
    ("firing_log.py", "read_candidate_activity"),  # unreadable file reads as no rows
    ("hooks.py", "_context_bytes"),       # optional field, omitted when unknown
    ("hooks.py", "repo_key"),             # path fallback when resolve fails
    ("hooks.py", "_recently_fired"),      # blanket per-line reader
    ("hooks.py", "_read_log_rows"),       # blanket per-line reader of the hook logs
    ("hooks.py", "_append_capped_row"),   # the one guarded append, must not raise
    ("hooks.py", "record_hook_failure"),  # the innermost guard, must not raise
    ("hooks.py", "_frame_path"),          # recorder helper, falls back to a short path
    ("hooks.py", "_scar_version"),        # recorder helper, key omitted when unknown
    ("mcp.py", "_version"),               # cosmetic
    ("mcp.py", "serve"),                  # error is returned to the client
    ("orphan.py", "detect_revivals"),     # per-scar skip in an analysis loop
    ("orphan.py", "detect_orphans"),
    ("orphan.py", "detect_partial_rot"),
    ("orphan.py", "detect_symbol_drift"),
    ("symbols.py", "_language"),         # optional dependency probe
}


def _catch_alls(source):
    """Yield (function, handler) for every except Exception, BaseException or
    bare except in the source."""
    def walk(node, fn):
        for child in ast.iter_child_nodes(node):
            inner = (child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                     else fn)
            if isinstance(child, ast.ExceptHandler):
                names = ast.unparse(child.type) if child.type else "bare"
                if "Exception" in names or names == "bare":
                    yield fn, child
            yield from walk(child, inner)
    yield from walk(ast.parse(source), "<module>")


def _records(handler):
    return any(isinstance(n, ast.Call)
               and (getattr(n.func, "id", None) == "record_hook_failure"
                    or getattr(n.func, "attr", None) == "record_hook_failure")
               for n in ast.walk(handler))


def _suppress_catch_alls(source):
    """Yield (function, call-node) for every broad `suppress(...)` call, wherever
    it sits: a `with` item, an assignment (`q = suppress(Exception); with q:`),
    an argument (`stack.enter_context(...)`, `partial(suppress, Exception)`).
    It is a silent catch-all in another spelling: a handler cannot record what it
    never sees, so unlike `except` it can never pass by calling
    record_hook_failure.

    Name resolution is file-wide, not scope-aware: an alias bound in one
    function is also honoured in another, so a false positive is possible. It
    fails loud (a named finding), never silent, which is the right direction.

    Resolved statically, file-wide and by name: `import contextlib [as c]`,
    `from contextlib import suppress [as q]` / `import *`, assignment aliases of
    suppress (`quiet = suppress`) and of the exception class (`E = Exception`,
    `builtins.Exception`, tuples and starred tuples holding one). Broad means
    Exception or BaseException. NOT resolvable without running the code, and so
    not claimed: a class or `suppress` arriving as a parameter or from another
    module, getattr()/dict lookups, classes built at run time."""
    tree = ast.parse(source)
    ctx_mods, builtin_mods = set(), set()   # names bound to contextlib / builtins
    suppress_names = set()                  # names bound to contextlib.suppress
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            ctx_mods |= {a.asname or a.name for a in node.names if a.name == "contextlib"}
            builtin_mods |= {a.asname or a.name for a in node.names if a.name == "builtins"}
        elif isinstance(node, ast.ImportFrom) and node.module == "contextlib":
            for a in node.names:
                if a.name in ("suppress", "*"):
                    suppress_names.add(a.asname or "suppress")
    broad_names = {"Exception", "BaseException"}   # names bound to a broad class
    broad_seqs = set()                              # names bound to a tuple/list of them

    def is_suppress_ref(n):
        return ((isinstance(n, ast.Name) and n.id in suppress_names)
                or (isinstance(n, ast.Attribute) and n.attr == "suppress"
                    and isinstance(n.value, ast.Name) and n.value.id in ctx_mods))

    def is_broad(n):
        if isinstance(n, ast.Starred):
            return is_broad(n.value)
        if isinstance(n, ast.Name):
            return n.id in broad_names or n.id in broad_seqs
        if isinstance(n, ast.Attribute):
            return (n.attr in ("Exception", "BaseException")
                    and isinstance(n.value, ast.Name) and n.value.id in builtin_mods)
        if isinstance(n, (ast.Tuple, ast.List)):
            return any(is_broad(e) for e in n.elts)
        return False

    assigns = [(t.id, node.value) for node in ast.walk(tree)
               if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None
               for t in (node.targets if isinstance(node, ast.Assign) else [node.target])
               if isinstance(t, ast.Name)]
    for _ in range(len(assigns) + 1):              # fixpoint over alias chains
        before = (len(suppress_names), len(broad_names), len(broad_seqs))
        for name, value in assigns:
            if is_suppress_ref(value):
                suppress_names.add(name)
            elif isinstance(value, (ast.Tuple, ast.List)) and is_broad(value):
                broad_seqs.add(name)
            elif is_broad(value):
                broad_names.add(name)
        if before == (len(suppress_names), len(broad_names), len(broad_seqs)):
            break

    def flagged(call):
        if is_suppress_ref(call.func):
            return any(is_broad(a) for a in call.args)
        # suppress handed to something else, with a broad class: partial(...)
        return (any(is_suppress_ref(a) for a in call.args)
                and any(is_broad(a) for a in call.args))

    def walk(node, fn):
        for child in ast.iter_child_nodes(node):
            inner = (child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                     else fn)
            if isinstance(child, ast.Call) and flagged(child):
                yield fn, child
            yield from walk(child, inner)
    yield from walk(tree, "<module>")


def _unclassified(module, source):
    return ([(module, fn, h.lineno) for fn, h in _catch_alls(source)
             if (module, fn) not in OUT_OF_SCOPE and not _records(h)]
            + [(module, fn, w.lineno) for fn, w in _suppress_catch_alls(source)
               if (module, fn) not in OUT_OF_SCOPE])


def test_every_catch_all_records_or_is_pinned_out_of_scope():
    problems = []
    for path in sorted(SRC.glob("*.py")):
        problems += _unclassified(path.name, path.read_text(encoding="utf-8"))
    assert problems == []


def test_the_pinned_list_has_no_stale_entries():
    live = {(p.name, fn)
            for p in SRC.glob("*.py")
            for fn, _h in _catch_alls(p.read_text(encoding="utf-8"))}
    assert OUT_OF_SCOPE - live == set()


def test_the_guard_bites_on_a_silent_handler():
    bad = (
        "def newhook():\n"
        "    try:\n"
        "        work()\n"
        "    except Exception:\n"
        "        return 0\n"
    )
    assert _unclassified("hooks.py", bad) == [("hooks.py", "newhook", 4)]


def test_the_guard_passes_a_recording_handler():
    good = (
        "def newhook():\n"
        "    try:\n"
        "        work()\n"
        "    except Exception as exc:\n"
        "        record_hook_failure('newhook', exc)\n"
        "        return 0\n"
    )
    assert _unclassified("hooks.py", good) == []


# ---------------------------------------------------------------------------
# Every entrypoint, hostile payloads (#445)
# ---------------------------------------------------------------------------

ENTRYPOINTS = [
    ["hook", "precheck"], ["hook", "precheck-command"], ["hook", "posttool"],
    ["hook", "session-notice"], ["hook", "stop-drafter"],
    ["hook", "codex-pretool"], ["hook", "codex-posttool"],
    ["hook", "codex-session-notice"], ["cascade-hook"],
]

HOSTILE = [
    [], None, 5, "text",
    {"agent_action_name": []}, {"agent_action_name": {}},
    {"tool_input": []}, {"tool_input": 5, "tool_name": []},
    {"tool_name": {}, "tool_input": {"file_path": [], "command": 7},
     "tool_response": [], "tool_result": 5, "agent_action_name": 5,
     "tool_info": [], "session_id": [], "cwd": 3, "transcript_path": {}},
]


def test_entrypoint_list_covers_every_registered_handler():
    from scar.hooks import HANDLERS
    kinds = {a[1] for a in ENTRYPOINTS if a[0] == "hook"}
    assert kinds == set(HANDLERS) | set(codex.HANDLERS)


@pytest.mark.parametrize("payload", HOSTILE, ids=lambda p: repr(p)[:40])
@pytest.mark.parametrize("argv", ENTRYPOINTS, ids=lambda a: "-".join(a))
def test_entrypoint_fails_open_on_hostile_payload(argv, payload, repo, monkeypatch):
    _stdin(monkeypatch, payload)
    assert main(argv) == 0  # no exception escapes, no block on garbage
    for row in _failures():  # anything swallowed was recorded under a real name
        assert row["hook"] in {a[-1] for a in ENTRYPOINTS}


# ---------------------------------------------------------------------------
# The guard sees `suppress` too: it is a silent catch-all in another spelling
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("source", [
    "import contextlib\ndef f():\n    with contextlib.suppress(Exception):\n        pass\n",
    "from contextlib import suppress\ndef f():\n    with suppress(Exception):\n        pass\n",
    "from contextlib import suppress as quiet\ndef f():\n    with quiet(Exception):\n        pass\n",
    "import contextlib as cl\ndef f():\n    with cl.suppress(BaseException):\n        pass\n",
    "import contextlib\ndef f():\n    with contextlib.suppress(OSError, Exception):\n        pass\n",
    "import contextlib\nasync def f():\n    async with contextlib.suppress(Exception):\n        pass\n",
    # Not a With item: built first, entered later (the call is what is broad)
    "import contextlib\ndef f():\n    q = contextlib.suppress(Exception)\n    with q:\n        pass\n",
    "import contextlib\ndef f():\n    with ExitStack() as s:\n"
    "        s.enter_context(contextlib.suppress(Exception))\n",
    "from contextlib import suppress\ndef f():\n    return partial(suppress, Exception)\n",
    # `suppress` itself aliased by assignment, then called
    "from contextlib import suppress\nquiet = suppress\ndef f():\n    with quiet(Exception):\n        pass\n",
    "import contextlib\nquiet = contextlib.suppress\ndef f():\n    with quiet(BaseException):\n        pass\n",
    "from contextlib import suppress\na = suppress\nb = a\ndef f():\n    with b(Exception):\n        pass\n",
    "from contextlib import *\ndef f():\n    with suppress(Exception):\n        pass\n",
    # the exception class aliased, spelled via builtins, or hidden in a tuple
    "from contextlib import suppress\nE = Exception\ndef f():\n    with suppress(E):\n        pass\n",
    "from contextlib import suppress\ndef f():\n    E = BaseException\n    with suppress(E):\n        pass\n",
    "from contextlib import suppress\nimport builtins\ndef f():\n    with suppress(builtins.Exception):\n        pass\n",
    "from contextlib import suppress\nimport builtins as b\ndef f():\n    with suppress(b.BaseException):\n        pass\n",
    "from contextlib import suppress\ndef f():\n    with suppress(*(Exception,)):\n        pass\n",
    "from contextlib import suppress\nBROAD = (OSError, Exception)\ndef f():\n    with suppress(*BROAD):\n        pass\n",
    "from contextlib import suppress\ndef f():\n    with suppress((OSError, Exception)):\n        pass\n",
])
def test_the_guard_flags_a_suppress_catch_all(source):
    assert [fn for _m, fn, _l in _unclassified("x.py", source)] == ["f"]


@pytest.mark.parametrize("source", [
    "import contextlib\ndef f():\n    with contextlib.suppress(OSError):\n        pass\n",
    "from contextlib import suppress\ndef f():\n    with suppress(FileNotFoundError, ValueError):\n        pass\n",
    "def suppress(x):\n    return x\ndef f():\n    with suppress(Exception):\n        pass\n",
    "import contextlib\nE = OSError\ndef f():\n    with contextlib.suppress(E):\n        pass\n",
    "from contextlib import suppress\nquiet = suppress\ndef f():\n    with quiet(OSError):\n        pass\n",
    "from contextlib import suppress\nimport builtins\ndef f():\n    with suppress(builtins.OSError, *(KeyError,)):\n        pass\n",
    "def suppress(*a):\n    return a\nquiet = suppress\ndef f():\n    return quiet(Exception)\n",
])
def test_the_guard_leaves_a_narrow_suppress_alone(source):
    assert _unclassified("x.py", source) == []


# What no static guard can resolve, stated rather than claimed: the class or
# `suppress` arriving as a function parameter or an import from another module
# (`from .errors import BROAD`), a lookup through getattr()/a dict
# (`getattr(contextlib, "suppress")(Exception)`), or an exception class built at
# run time. None of these appears in src/; a reviewer catches them, this guard
# does not pretend to. Pinned so nobody reads the list above as complete.
def test_the_guard_does_not_claim_dynamic_forms():
    dynamic = ("import contextlib\ndef f(broad):\n    with contextlib.suppress(broad):\n"
               "        pass\n")
    assert _unclassified("x.py", dynamic) == []
