"""One owner for where Scar's machine state lives (#538).

`scar.state` is the only module that knows the path. Every other module asks
it. The AST scan below is the structural guard: a second builder, a second
reader of the override variable or a hand-typed `scar-state` fails here and
names the module, instead of waiting for the next bug report.

Nothing here touches the real home: `fake_home` points HOME at a temp dir.
"""

import ast
import os
from pathlib import Path

import pytest

from scar import state

SRC = Path(__file__).resolve().parent.parent / "src" / "scar"
OWNERS = {"state.py"}
FORBIDDEN_LITERALS = {"SCAR_STATE_DIR", "scar-state", ".scar"}


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("SCAR_STATE_DIR", raising=False)
    return home


def test_scar_home_is_dot_scar_under_the_current_home(fake_home):
    assert state.scar_home() == fake_home / ".scar"


def test_legacy_state_dir_is_the_old_claude_location(fake_home):
    assert state.legacy_state_dir() == fake_home / ".claude" / "scar-state"


def test_state_dir_reads_home_at_call_time(tmp_path, monkeypatch):
    monkeypatch.delenv("SCAR_STATE_DIR", raising=False)
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        monkeypatch.setenv("HOME", str(tmp_path / name))
        assert state.scar_home() == tmp_path / name / ".scar"


def test_override_wins_and_creates_nothing(fake_home, tmp_path, monkeypatch):
    target = tmp_path / "elsewhere"
    monkeypatch.setenv("SCAR_STATE_DIR", str(target))
    assert state.state_dir() == target
    assert not (fake_home / ".scar").exists()
    assert not target.exists()
    assert list(fake_home.iterdir()) == []


def test_no_module_but_the_owner_builds_a_state_path():
    offenders = []
    for path in sorted(SRC.glob("*.py")):
        if path.name in OWNERS:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value in FORBIDDEN_LITERALS:
                offenders.append(f"{path.name}:{node.lineno} literal {node.value!r}")
            if isinstance(node, ast.FunctionDef) and node.name == "_state_dir":
                offenders.append(f"{path.name}:{node.lineno} defines _state_dir")
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name == "_state_dir":
                        offenders.append(f"{path.name}:{node.lineno} imports _state_dir")
    assert offenders == []


def test_the_candidate_activity_file_name_has_one_home():
    """#536: `candidate-activity.jsonl` is spelled only in firing_log.py, the
    owner of that file's format, from `state_dir()`."""
    offenders = []
    for path in sorted(SRC.glob("*.py")):
        if path.name == "firing_log.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                    and "candidate-activity.jsonl" in node.value:
                offenders.append(f"{path.name}:{node.lineno}")
    assert offenders == []


def test_the_near_miss_file_name_has_one_home():
    """#550: `near-miss.jsonl` is spelled only in firing_log.py, the owner of
    that file's format, from `state_dir()`."""
    offenders = []
    for path in sorted(SRC.glob("*.py")):
        if path.name == "firing_log.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                    and "near-miss.jsonl" in node.value:
                offenders.append(f"{path.name}:{node.lineno}")
    assert offenders == []


def test_hooks_has_no_private_state_dir():
    from scar import hooks

    assert not hasattr(hooks, "_state_dir")


def test_every_path_builder_follows_the_override(tmp_path, monkeypatch):
    from scar import cascade, hooks
    from scar.store import ScarStore

    x = tmp_path / "X"
    monkeypatch.setenv("SCAR_STATE_DIR", str(x))
    store = ScarStore(tmp_path / "repo", tmp_path / "repo" / ".scars")
    paths = [
        hooks.fp_log_path(store),
        hooks.firing_log_path(),
        hooks.hook_failures_path(),
        hooks.malformed_payloads_path(),
        cascade.fire_state_path(),
    ]
    for p in paths:
        assert p.parent == x, p


def test_stop_drafter_markers_land_under_the_override(tmp_path, monkeypatch):
    """The drafter marker and drafter-log were inline paths; they must follow
    the override like the named builders."""
    import json
    import subprocess

    from scar import hooks

    x = tmp_path / "X"
    monkeypatch.setenv("SCAR_STATE_DIR", str(x))
    repo = tmp_path / "repo"
    (repo / ".scars").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    transcript = tmp_path / "t.jsonl"
    transcript.write_text(json.dumps({"type": "assistant", "message": {"content": [
        {"type": "text", "text": "That failed, reverting to the original."}]}}) + "\n")
    payload = {"cwd": str(repo), "session_id": "s1", "transcript_path": str(transcript)}
    monkeypatch.setattr(hooks, "read_payload", lambda *a, **k: payload)
    hooks.stop_drafter()
    # The marker is named by the hashed session key, never the raw id (#547).
    assert [p.name for p in x.glob("drafted-*")] == [
        "drafted-s1-" + hooks.hash_session_key("claude-code", "s1")]
    assert (x / "drafter-log.jsonl").exists()


def test_home_is_isolated_for_every_test():
    """conftest points HOME at a temp dir; if that fixture goes, Path.home()
    lands in the developer's real home and state tests could write there."""
    import pwd

    real = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    assert not Path.home().resolve().is_relative_to(real)
    assert not state.scar_home().resolve().is_relative_to(real)
