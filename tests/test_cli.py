"""CLI surface: each command's contract, exercised through main()."""

import json
import subprocess
from pathlib import Path

import pytest

from scar import clock, hosts, installer, symbols
from scar.cli import main
from scar.model import parse_scar_text
from scar.store import init_scars

symbols_extra = pytest.mark.skipif(
    not symbols.symbols_available(), reason="tree-sitter extra not installed")

CANDIDATE = """\
---
type: deadend
title: Tried X, failed
severity: medium
confidence: 0.7
created: 2026-06-10
authors: ["claude-code"]
anchors:
  - path: src/
evidence:
  - commit: abc1234
status: candidate
---

Why X failed.
"""


@pytest.fixture
def repo(tmp_path, monkeypatch):
    # A real (empty) git repo: `git ls-files` returns rc 0 with no output, so the
    # tracked set is legitimately empty. A bare `.git/` dir is NOT a valid repo —
    # git fails there (rc 128), which orphan detection now surfaces instead of
    # mistaking for an empty tracked set (#91).
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_init_creates_layout_and_reports(repo, capsys):
    assert main(["init"]) == 0
    assert (repo / ".scars" / "template.md").exists()
    assert ".scars" in capsys.readouterr().out


# --- init example seed (#136 item 3) ---

def test_init_seeds_lintclean_example_candidate(repo, capsys):
    """Fresh init drops one self-describing example scar in candidates/ so the
    format and lifecycle are visible before real pain accumulates (#136). It
    must be a real, lint-clean candidate — parseable by the one true parser."""
    from scar.lint import lint_text
    from scar.model import parse_scar_text
    assert main(["init"]) == 0
    out = capsys.readouterr().out
    example = repo / ".scars" / "candidates" / "example-first-scar.md"
    assert example.exists()
    assert "example-first-scar.md" in out
    text = example.read_text(encoding="utf-8")
    scar = parse_scar_text(text)
    assert scar.status == "candidate"
    assert scar.path_anchors or scar.pattern_anchors
    assert "promote" in scar.body.lower()
    assert "delete" in scar.body.lower()
    errors = [f for f in lint_text(text) if f.level == "error"]
    assert errors == []


def test_init_no_seed_flag_skips_example(repo, capsys):
    assert main(["init", "--no-seed"]) == 0
    assert not (repo / ".scars" / "candidates" / "example-first-scar.md").exists()


def test_init_never_reseeds_an_existing_scars_dir(repo, capsys):
    """The user deleting the example is a decision, not damage — re-running
    init on an existing .scars/ must not resurrect it (#136)."""
    assert main(["init"]) == 0
    example = repo / ".scars" / "candidates" / "example-first-scar.md"
    example.unlink()
    assert main(["init"]) == 0
    assert not example.exists()


# --- init guided first-run (#136 item 2) ---

def test_init_prints_harvest_onramp_when_history_exists(repo, capsys):
    """A repo with commits has minable history — init must point the user at
    harvest and hook install so first-run value isn't zero (#136). The
    suggested commands must be runnable as printed."""
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / "a.py").write_text("x = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "feat: a")
    assert main(["init"]) == 0
    out = capsys.readouterr().out
    assert "scar harvest --top-k 10" in out
    assert "scar harvest --write 5" in out
    assert "scar hook install" in out
    assert "scar hook install --git" in out


def test_init_output_unchanged_in_empty_git_repo(repo, capsys):
    """Zero commits = nothing to harvest — the on-ramp would suggest commands
    that come back empty. Output stays exactly the two legacy lines (#136)."""
    assert main(["init"]) == 0
    out = capsys.readouterr().out
    assert "harvest" not in out
    assert "hook" not in out
    assert "initialized" in out


def test_init_output_unchanged_outside_git(tmp_path, monkeypatch, capsys):
    """No git at all — same legacy output, and init must not crash on the
    history probe."""
    work = tmp_path / "plain"
    work.mkdir()
    monkeypatch.chdir(work)
    assert main(["init"]) == 0
    out = capsys.readouterr().out
    assert "harvest" not in out
    assert "initialized" in out


def test_lint_clean_repo_exits_zero(repo, capsys):
    init_scars(repo)
    assert main(["lint"]) == 0


def test_lint_broken_scar_exits_nonzero_names_file(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0001-bad.deadend.md").write_text("# nope\n")
    assert main(["lint"]) == 1
    assert "0001-bad.deadend.md" in capsys.readouterr().out


def test_version_flag_prints_version_and_exits_zero(capsys):
    import re

    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith("scar ")
    assert re.search(r"\d+\.\d+", out)


def test_root_parser_uses_rich_help_formatter():
    from rich_argparse import RichHelpFormatter

    from scar.cli import build_parser

    parser = build_parser()
    assert parser.formatter_class is RichHelpFormatter


def _subparsers_choices(parser):
    import argparse

    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action.choices
    raise AssertionError("no subparsers action found")


def test_subparser_uses_rich_help_formatter():
    from rich_argparse import RichHelpFormatter

    from scar.cli import build_parser

    lint = _subparsers_choices(build_parser())["lint"]
    assert lint.formatter_class is RichHelpFormatter


def test_nested_agent_subparser_uses_rich_help_formatter():
    from rich_argparse import RichHelpFormatter

    from scar.cli import build_parser

    agent = _subparsers_choices(build_parser())["agent"]
    config = _subparsers_choices(agent)["config"]
    assert config.formatter_class is RichHelpFormatter


def test_help_still_exits_zero(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0


def test_status_counts(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "candidates" / "x.md").write_text(CANDIDATE)
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert "0 active" in out and "1 candidate" in out


def test_promote_assigns_id_and_reports(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    assert main(["promote", "tried-x", "--reviewer", "kibukx"]) == 0
    assert (repo / ".scars" / "0001-tried-x.deadend.md").exists()


def test_promote_unknown_candidate_fails(repo, capsys):
    init_scars(repo)
    assert main(["promote", "nope"]) == 1


def test_promote_reviewer_falls_back_to_git_user_name(repo, capsys):
    init_scars(repo)
    subprocess.run(["git", "config", "user.name", "Repo Reviewer"],
                   cwd=repo, check=True)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    assert main(["promote", "tried-x"]) == 0
    text = (repo / ".scars" / "0001-tried-x.deadend.md").read_text()
    assert "Repo Reviewer" in text
    assert "reviewer: Repo Reviewer (from git config)" in capsys.readouterr().out


def test_promote_reviewer_flag_wins_over_git_config(repo, capsys):
    init_scars(repo)
    subprocess.run(["git", "config", "user.name", "Repo Reviewer"],
                   cwd=repo, check=True)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    assert main(["promote", "tried-x", "--reviewer", "kibukx"]) == 0
    text = (repo / ".scars" / "0001-tried-x.deadend.md").read_text()
    assert "kibukx" in text
    assert "Repo Reviewer" not in text


def test_promote_without_reviewer_or_git_identity_keeps_authors(
        repo, capsys, monkeypatch):
    # Blind git to global/system config so user.name is genuinely unset.
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    init_scars(repo)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    assert main(["promote", "tried-x"]) == 0
    text = (repo / ".scars" / "0001-tried-x.deadend.md").read_text()
    assert 'authors: ["claude-code"]' in text


def test_promote_explicit_reviewer_records_promoted_by_source_explicit(repo, capsys):
    """#295: --reviewer means a human typed the name, recorded as 'explicit'."""
    init_scars(repo)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    assert main(["promote", "tried-x", "--reviewer", "kibukx"]) == 0
    text = (repo / ".scars" / "0001-tried-x.deadend.md").read_text()
    assert "promoted_by_source: explicit" in text


def test_promote_git_config_fallback_records_promoted_by_source_git_config(repo, capsys):
    """#295: the git-config fallback is a computed identity, not a typed
    vouch, recorded as 'git-config' so lint can flag it."""
    init_scars(repo)
    subprocess.run(["git", "config", "user.name", "Repo Reviewer"],
                   cwd=repo, check=True)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    assert main(["promote", "tried-x"]) == 0
    text = (repo / ".scars" / "0001-tried-x.deadend.md").read_text()
    assert "promoted_by_source: git-config" in text


def test_promote_reports_reviewer_from_git_alongside_source(repo, capsys, monkeypatch):
    """#295: adding promoted_by_source must not drop the existing
    reviewer_from_git signal the CLI already computes and hands to render."""
    from scar import cli as cli_module

    captured = {}
    real_render = cli_module.output.render

    def spy_render(**kwargs):
        captured.update(kwargs)
        return real_render(**kwargs)

    monkeypatch.setattr(cli_module.output, "render", spy_render)
    init_scars(repo)
    subprocess.run(["git", "config", "user.name", "Repo Reviewer"],
                   cwd=repo, check=True)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    assert main(["promote", "tried-x"]) == 0
    assert captured["data"]["reviewer_from_git"] is True


def test_check_lists_scars_for_path(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    main(["promote", "tried-x", "--reviewer", "k"])
    (repo / "src").mkdir()
    assert main(["check", "src/thing.py"]) == 0
    assert "Tried X, failed" in capsys.readouterr().out


def test_inject_emits_hook_json(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    main(["promote", "tried-x", "--reviewer", "k"])
    capsys.readouterr()  # flush promote's human output before machine-mode JSON
    assert main(["inject", "--path", "src/thing.py", "--content", ""]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert "Tried X" in payload["hookSpecificOutput"]["additionalContext"]


def _active_scar(id: int, title: str) -> str:
    return (
        f"---\nid: {id}\ntype: deadend\ntitle: {title}\nseverity: medium\n"
        f"confidence: 0.7\ncreated: 2026-06-10\nauthors: [k]\nanchors:\n"
        f"  - path: src/\nevidence:\n  - commit: abc1234\nstatus: active\n---\n\nBody.\n")


def test_inject_top_k_clamped_to_three(repo, capsys):
    # #91.7: --top-k is a format-level guarantee (max 3 injected), not a tuning
    # knob. A caller passing --top-k 50 must still cap at 3.
    init_scars(repo)
    for i in range(1, 6):  # 5 scars all firing on src/thing.py
        (repo / ".scars" / f"000{i}-s{i}.deadend.md").write_text(
            _active_scar(i, f"Scar number {i}"))
    assert main(["inject", "--path", "src/thing.py", "--content", "",
                 "--top-k", "50"]) == 0
    ctx = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    # #321: the header names the cut instead of rendering 3 as the whole set.
    assert "3 of 5 matched shown" in ctx
    assert "5 match(es)" not in ctx


def test_inject_diff_with_binary_file_never_crashes(repo, capsys, tmp_path):
    init_scars(repo)
    bad = tmp_path / "binary.diff"
    bad.write_bytes(b"\xff\xfe\x00garbage\x80")
    assert main(["inject", "--diff", str(bad)]) == 0


def test_inject_silent_when_no_match(repo, capsys):
    init_scars(repo)
    assert main(["inject", "--path", "docs/x.md", "--content", ""]) == 0
    assert capsys.readouterr().out.strip() == ""


def test_inject_accepts_unified_diff(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    main(["promote", "tried-x", "--reviewer", "k"])
    capsys.readouterr()
    diff = """\
diff --git a/src/thing.py b/src/thing.py
--- a/src/thing.py
+++ b/src/thing.py
@@ -0,0 +1 @@
+print("x")
"""
    assert main(["inject", "--diff", diff]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert "Tried X" in payload["hookSpecificOutput"]["additionalContext"]


def _patterned_scar(id: int, title: str) -> str:
    return _active_scar(id, title).replace(
        "anchors:\n  - path: src/",
        'anchors:\n  - path: src/\n  - pattern: "forbidden_call"')


def test_inject_demotes_path_only_match(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0001-s1.deadend.md").write_text(_active_scar(1, "Scar one"))
    assert main(["inject", "--path", "src/thing.py", "--content", "x = 1"]) == 0
    ctx = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert "Scar one" in ctx                 # label line stays
    assert "path-only match" in ctx          # reason visible
    assert "Body." not in ctx                # body demoted


def test_inject_diff_mode_full_body_on_content_hit(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0001-s1.deadend.md").write_text(_patterned_scar(1, "Scar one"))
    diff = """\
diff --git a/src/thing.py b/src/thing.py
--- a/src/thing.py
+++ b/src/thing.py
@@ -0,0 +1 @@
+forbidden_call()
"""
    assert main(["inject", "--diff", diff]) == 0
    ctx = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert "Body." in ctx                    # full body on content signal


def test_inject_diff_mode_demotes_path_only_match(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0001-s1.deadend.md").write_text(_active_scar(1, "Scar one"))
    diff = """\
diff --git a/src/thing.py b/src/thing.py
--- a/src/thing.py
+++ b/src/thing.py
@@ -0,0 +1 @@
+x = 1
"""
    assert main(["inject", "--diff", diff]) == 0
    ctx = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert "Scar one" in ctx                 # label line stays
    assert "path-only match" in ctx          # reason visible
    assert "Body." not in ctx                # body demoted


def test_agent_config_prints_opencode_mcp_snippet(repo, capsys):
    assert main(["agent", "config", "opencode"]) == 0
    out = capsys.readouterr().out
    assert '"command": ["scar", "mcp"]' in out


def test_agent_doctor_reports_agents_file(repo, capsys):
    (repo / "AGENTS.md").write_text("# rules\n")
    assert main(["agent", "doctor"]) == 0
    assert "AGENTS.md: present" in capsys.readouterr().out


@pytest.mark.parametrize("target, token", [
    ("codex", "AGENTS.md"),
    ("cursor", "mcpServers"),
    ("opencode", "opencode.jsonc"),
    ("windsurf", "Cascade"),
])
def test_agent_config_returns_setup_text_per_target(target, token):
    """Every supported runtime returns its own distinctive setup text."""
    from scar.agent import config
    assert token in config(target)


def test_agent_config_windsurf_points_at_the_cascade_hook_install():
    """MCP is pull — the agent has to think to ask. The Cascade hooks are the
    push path, so the windsurf setup text must name the install command."""
    from scar.agent import config
    text = config("windsurf")
    assert "scar hook install --runtime windsurf" in text
    assert "mcpServers" in text


def test_agent_config_codex_leads_with_the_installer_and_trust():
    """#246: the plugin channel did not deliver hooks to a real install, so
    the setup text leads with `scar hook install --runtime codex`. The trust
    step stays mandatory in the text because Codex skips untrusted hooks
    silently — the failure mode is a working-looking install that never fires."""
    from scar.agent import config

    text = config("codex")
    assert "scar hook install --runtime codex" in text
    assert "/hooks" in text
    assert "SILENTLY" in text
    assert "Bash" in text and "apply_patch" in text
    assert "scar mcp" in text


@pytest.mark.parametrize("target", ["codex", "cursor", "opencode", "windsurf"])
def test_agent_config_includes_draft_check_block_for_every_target(target):
    """#117: every runtime's setup text carries the reciprocal-duty +
    draft-check block, runtime-neutral wording, same block for all four."""
    from scar.agent import config
    text = config(target)
    assert "scar draft-check" in text
    assert "Reciprocal duty" in text
    assert ".scars/candidates/" in text
    assert "status: candidate" in text


def test_agent_config_unknown_target_raises_value_error():
    """The unknown-target path (agent.py:64) raises ValueError naming the input
    and the valid choices. This is the real error path — argparse's choices=
    guards main(), so config() is where the guard actually lives."""
    from scar.agent import config
    with pytest.raises(ValueError) as exc:
        config("bogus")
    assert "bogus" in str(exc.value)
    assert "codex" in str(exc.value)  # lists the valid targets


def test_cmd_agent_catches_unknown_target_and_returns_one(capsys):
    """_cmd_agent_config's try/except → return 1 net. NOTE: main(["agent","config",
    "bogus"]) cannot reach it — argparse choices= rejects 'bogus' with
    SystemExit(2) first — so the catch is exercised via a forged namespace."""
    import argparse

    from scar.cli import _cmd_agent_config
    ns = argparse.Namespace(agent_command="config", target="bogus")
    assert _cmd_agent_config(ns) == 1
    assert "bogus" in capsys.readouterr().out


def test_agent_doctor_reports_missing_agents_and_scars(tmp_path):
    """Both ternaries take their 'missing' branch when neither file exists."""
    from scar.agent import doctor
    lines = doctor(tmp_path)
    assert "AGENTS.md: missing" in lines
    assert ".scars/: missing" in lines


def test_agent_doctor_reports_present_scars_dir(tmp_path):
    """The .scars/ ternary takes its 'present' branch when the dir exists."""
    from scar.agent import doctor
    (tmp_path / ".scars").mkdir()
    assert ".scars/: present" in doctor(tmp_path)


def test_agent_doctor_scar_binary_fallback_when_not_on_path(tmp_path, monkeypatch):
    """shutil.which → None drives the 'not found on PATH' fallback."""
    import scar.agent as agent
    monkeypatch.setattr(agent.shutil, "which", lambda name: None)
    assert any("scar binary: not found on PATH" in ln for ln in agent.doctor(tmp_path))


def test_agent_doctor_scar_binary_reports_resolved_path(tmp_path, monkeypatch):
    """shutil.which → a path reports that resolved path (the non-fallback side)."""
    import scar.agent as agent
    monkeypatch.setattr(agent.shutil, "which", lambda name: "/usr/local/bin/scar")
    assert any("scar binary: /usr/local/bin/scar" in ln for ln in agent.doctor(tmp_path))


# ---------------------------------------------------------------------------
# plugin_resolve() (#113) — mirrors plugin/hooks/run.sh's resolution order
# (PATH, then a fixed candidate-dir list) so `scar agent doctor` can report
# what the *plugin* wrapper would resolve, distinct from find_scar() (which
# is venv-aware and only serves `scar hook install`).
# ---------------------------------------------------------------------------

def test_plugin_resolve_prefers_path(monkeypatch):
    import scar.agent as agent
    monkeypatch.setattr(agent.shutil, "which", lambda name: "/usr/bin/scar")
    assert agent.plugin_resolve() == "/usr/bin/scar"


def test_plugin_resolve_falls_back_to_candidate_dir_when_path_empty(tmp_path, monkeypatch):
    import scar.agent as agent
    monkeypatch.setattr(agent.shutil, "which", lambda name: None)
    monkeypatch.setenv("HOME", str(tmp_path))
    cand = tmp_path / ".local" / "bin" / "scar"
    cand.parent.mkdir(parents=True)
    cand.write_text("#!/bin/sh\necho scar\n")
    cand.chmod(0o755)
    assert agent.plugin_resolve() == str(cand)


def test_plugin_resolve_checks_candidate_dirs_in_declared_order(tmp_path, monkeypatch):
    """Every dir in _PLUGIN_CANDIDATE_DIRS must be reachable — write to the
    LAST candidate and confirm it's still found (proves the loop doesn't stop
    early on a dir that merely doesn't exist)."""
    import scar.agent as agent
    monkeypatch.setattr(agent.shutil, "which", lambda name: None)
    monkeypatch.setenv("HOME", str(tmp_path))
    last = agent._PLUGIN_CANDIDATE_DIRS[-1]
    cand = Path(last.replace("~", str(tmp_path), 1))
    cand.parent.mkdir(parents=True)
    cand.write_text("#!/bin/sh\necho scar\n")
    cand.chmod(0o755)
    assert agent.plugin_resolve() == str(cand)


def test_plugin_resolve_returns_none_when_unresolvable(tmp_path, monkeypatch):
    import scar.agent as agent
    monkeypatch.setattr(agent.shutil, "which", lambda name: None)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert agent.plugin_resolve() is None


def test_agent_doctor_reports_plugin_resolution_when_found(tmp_path, monkeypatch):
    import scar.agent as agent
    monkeypatch.setattr(agent, "plugin_resolve", lambda: "/usr/bin/scar")
    assert any("plugin PATH resolution: /usr/bin/scar" in ln for ln in agent.doctor(tmp_path))


def test_agent_doctor_reports_plugin_unresolvable(tmp_path, monkeypatch):
    import scar.agent as agent
    monkeypatch.setattr(agent, "plugin_resolve", lambda: None)
    assert any("plugin PATH resolution: not resolvable, plugin hooks will no-op" in ln
               for ln in agent.doctor(tmp_path))


def test_agent_doctor_defers_codex_hook_trust_to_the_host(tmp_path):
    from scar.agent import doctor

    assert any("Codex hook trust" in line and "/hooks" in line
               for line in doctor(tmp_path))


# ---------------------------------------------------------------------------
# plugin/hooks/run.sh (#113) — the wrapper plugin.json invokes instead of a
# bare `scar`, so a missing binary is visible (session-notice) instead of a
# silent forever no-op. Run with a scrubbed PATH + fake HOME to control
# resolution end to end.
# ---------------------------------------------------------------------------

_RUN_SH = Path(__file__).resolve().parents[1] / "plugin" / "hooks" / "run.sh"


def _run_wrapper(kind, home, path="/usr/bin:/bin"):
    return subprocess.run(
        ["/bin/sh", str(_RUN_SH), kind],
        env={"HOME": str(home), "PATH": path},
        input="{}", capture_output=True, text=True, timeout=30)


def test_run_sh_unresolvable_session_notice_warns(tmp_path):
    proc = _run_wrapper("session-notice", tmp_path)
    assert proc.returncode == 0
    out = json.loads(proc.stdout)
    ctx = out["hookSpecificOutput"]
    assert ctx["hookEventName"] == "SessionStart"
    assert "scar-cli binary was not found" in ctx["additionalContext"]
    assert "uv tool install scar-cli" in ctx["additionalContext"]


def test_run_sh_unresolvable_precheck_is_silent(tmp_path):
    proc = _run_wrapper("precheck", tmp_path)
    assert proc.returncode == 0
    assert proc.stdout == ""


def test_run_sh_resolves_from_candidate_dir_and_execs(tmp_path):
    fake = tmp_path / ".local" / "bin" / "scar"
    fake.parent.mkdir(parents=True)
    fake.write_text("#!/bin/sh\necho \"invoked hook $2\"\n")
    fake.chmod(0o755)
    proc = _run_wrapper("precheck", tmp_path)
    assert proc.returncode == 0
    assert proc.stdout.strip() == "invoked hook precheck"


def test_why_on_parent_dir_surfaces_descendant_anchors(repo, capsys):
    """Asking a parent directory for its history must include scars anchored
    deeper inside it — found live: `scar why research` missed a landmine
    anchored at research/experiments/track-a/."""
    init_scars(repo)
    deep = CANDIDATE.replace("  - path: src/", "  - path: src/experiments/track-a/")
    (repo / ".scars" / "candidates" / "deep.md").write_text(deep)
    main(["promote", "deep", "--reviewer", "k"])
    (repo / "src").mkdir()
    capsys.readouterr()
    assert main(["why", "src"]) == 0
    assert "Tried X, failed" in capsys.readouterr().out


def test_no_scars_dir_commands_fail_gracefully(repo, capsys):
    assert main(["status"]) == 1
    assert ".scars" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Orphan surfaces (Issue #33). A firing scar with a dead path anchor and an
# empty (or absent) git index is, by construction, an orphan.
# ---------------------------------------------------------------------------

ORPHAN_SCAR = """\
---
id: 1
type: deadend
title: Anchored to a path that no longer exists
severity: medium
confidence: 0.8
created: 2026-06-10
authors: ["claude-code"]
anchors:
  - path: src/long_gone/
evidence:
  - commit: abc1234
status: active
---

The module this anchored to was deleted.
"""

NO_ANCHOR_SCAR = """\
---
id: 2
type: fence
title: Scar that protects nothing
severity: low
confidence: 0.5
created: 2026-06-10
authors: ["claude-code"]
anchors:
evidence:
  - commit: def5678
status: active
---

No anchors at all.
"""


def test_lint_warns_on_detected_orphan_exit_zero(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0001-gone.deadend.md").write_text(ORPHAN_SCAR)
    assert main(["lint"]) == 0  # warning only, never fails by default
    out = capsys.readouterr().out
    assert "orphan" in out.lower()
    assert "#1" in out
    assert "src/long_gone/" in out  # which anchor is dead


def test_lint_fail_orphans_flag_exits_one(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0001-gone.deadend.md").write_text(ORPHAN_SCAR)
    assert main(["lint", "--fail-orphans"]) == 1
    assert "orphan" in capsys.readouterr().out.lower()


def test_lint_no_anchor_scar_labeled_distinctly(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0002-empty.fence.md").write_text(NO_ANCHOR_SCAR)
    main(["lint"])
    out = capsys.readouterr().out.lower()
    assert "no anchors" in out  # distinct from "all anchors dead"


PERSISTED_ORPHAN = ORPHAN_SCAR.replace("status: active", "status: orphaned").replace("id: 1", "id: 3")

MULTI_ANCHOR_ORPHAN = """\
---
id: 5
type: deadend
title: Both anchors dead
severity: high
confidence: 0.9
created: 2026-06-10
authors: ["claude-code"]
anchors:
  - path: src/dead_dir/
  - pattern: "OldClassName"
evidence:
  - commit: aaa1111
status: active
---

Both the path and the pattern are gone.
"""


def test_orphan_command_lists_failed_anchors_readonly(repo, capsys):
    init_scars(repo)
    f = repo / ".scars" / "0005-both.deadend.md"
    f.write_text(MULTI_ANCHOR_ORPHAN)
    before = f.read_text()
    assert main(["orphan"]) == 0
    out = capsys.readouterr().out
    assert "#5" in out
    assert "src/dead_dir/" in out
    assert "OldClassName" in out
    assert f.read_text() == before  # read-only: file untouched


def test_orphan_apply_persists_status_with_dated_note(repo, capsys, monkeypatch):
    monkeypatch.setattr("scar.clock.today", lambda: "2026-06-13")
    init_scars(repo)
    f = repo / ".scars" / "0005-both.deadend.md"
    f.write_text(MULTI_ANCHOR_ORPHAN)
    assert main(["orphan", "--apply", "--id", "5", "--reason", "module deleted in #99"]) == 0
    text = f.read_text()
    assert "status: orphaned" in text
    assert "2026-06-13" in text
    assert "module deleted in #99" in text
    assert "src/dead_dir/" in text  # failed anchors recorded in the note


def test_orphan_apply_rejects_unknown_id(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0005-both.deadend.md").write_text(MULTI_ANCHOR_ORPHAN)
    assert main(["orphan", "--apply", "--id", "999", "--reason", "x"]) == 1
    assert "not orphan-detected" in capsys.readouterr().out


DEAD_ANCHOR_CANDIDATE = """\
---
type: deadend
title: Anchored to a vanished path
severity: medium
confidence: 0.7
created: 2026-06-10
authors: ["claude-code"]
anchors:
  - path: src/never_existed/
evidence:
  - commit: abc1234
status: candidate
---

Why X failed.
"""


def test_promote_warns_when_anchors_all_dead_but_succeeds(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "candidates" / "dead.md").write_text(DEAD_ANCHOR_CANDIDATE)
    rc = main(["promote", "dead", "--reviewer", "k"])
    out = capsys.readouterr().out
    assert rc == 0  # advisory is NON-blocking
    assert (repo / ".scars" / "0001-dead.deadend.md").exists()
    assert "anchor" in out.lower() and "advisory" in out.lower()


def test_lint_reverse_hint_fires_when_orphaned_anchors_return(tmp_path, monkeypatch, capsys):
    """A persisted-orphaned scar whose anchor path is tracked again should
    surface a 're-activate' hint."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    init_scars(tmp_path)
    # anchor path now exists and is tracked → anchors live again
    (tmp_path / "src" / "revived").mkdir(parents=True)
    (tmp_path / "src" / "revived" / "mod.py").write_text("x = 1\n")
    revived = ORPHAN_SCAR.replace("status: active", "status: orphaned") \
        .replace("src/long_gone/", "src/revived/")
    (tmp_path / ".scars" / "0001-back.deadend.md").write_text(revived)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)
    assert main(["lint"]) == 0
    out = capsys.readouterr().out.lower()
    assert "live again" in out and "#1" in out


# ---------------------------------------------------------------------------
# Evidence-reachability surface (Issue #43, scar #5's expiry condition).
# A commit-SHA receipt that doesn't resolve from HEAD is advisory: warned,
# counted, never gated. Needs a real git repo (reachability is a git fact).
# ---------------------------------------------------------------------------

EVIDENCE_SCAR = """\
---
id: 1
type: deadend
title: Cites a commit that no longer resolves
severity: medium
confidence: 0.8
created: 2026-06-10
authors: ["claude-code"]
anchors:
  - path: src/
evidence:
  - commit: deadbeef
status: active
---

The cited SHA was orphaned by a history rewrite.
"""


def test_lint_warns_on_unreachable_evidence_sha(tmp_path, monkeypatch, capsys):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    init_scars(tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "mod.py").write_text("x = 1\n")
    (tmp_path / ".scars" / "0001-stale.deadend.md").write_text(EVIDENCE_SCAR)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)
    assert main(["lint"]) == 0  # advisory, never fails by default
    out = capsys.readouterr().out
    assert "evidence-unreachable" in out.lower()
    assert "#1" in out
    assert "deadbeef" in out
    assert "1 unreachable-evidence" in out  # counted in the summary


def test_status_reports_detected_and_persisted_orphan_counts(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0001-gone.deadend.md").write_text(ORPHAN_SCAR)        # detected
    (repo / ".scars" / "0003-already.deadend.md").write_text(PERSISTED_ORPHAN)  # persisted
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert "1 orphan-detected" in out
    assert "1 orphaned" in out  # persisted, separately counted


# ---------------------------------------------------------------------------
# Partial-rot surfaces (Issue #35). A firing scar with a mix of live and dead
# anchors is advisory — named, but never an orphan and never a blocking gate.
# Needs a REAL git repo so a live anchor has a tracked path to resolve against.
# ---------------------------------------------------------------------------

PARTIAL_ROT_SCAR = """\
---
id: 7
type: landmine
title: One anchor alive, one rotted
severity: medium
confidence: 0.8
created: 2026-06-10
authors: ["claude-code"]
anchors:
  - path: src/live/
  - path: src/gone/
evidence:
  - commit: abc1234
status: active
---

Protects two things; one of them was deleted.
"""


def _git_repo_with_partial_rot(tmp_path):
    """Real git repo: src/live/ is tracked (anchor lives), src/gone/ is not
    (anchor dead) → the scar partially rots."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    init_scars(tmp_path)
    (tmp_path / "src" / "live").mkdir(parents=True)
    (tmp_path / "src" / "live" / "mod.py").write_text("x = 1\n")
    (tmp_path / ".scars" / "0007-rot.landmine.md").write_text(PARTIAL_ROT_SCAR)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)


def test_lint_surfaces_partial_rot_naming_dead_anchor(tmp_path, monkeypatch, capsys):
    _git_repo_with_partial_rot(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(["lint"]) == 0  # advisory only, never fails by default
    out = capsys.readouterr().out
    assert "#7" in out
    assert "src/gone/" in out          # the dead anchor is named
    assert "src/live/" not in out      # the live anchor is NOT flagged
    assert "partial" in out.lower()    # labeled as partial rot, not orphan
    assert "orphan-detected: scar #7" not in out  # never reported as an orphan


def test_lint_fail_partial_rot_exits_one_with_flag(tmp_path, monkeypatch, capsys):
    _git_repo_with_partial_rot(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(["lint", "--fail-partial-rot"]) == 1
    assert "partial-rot" in capsys.readouterr().out
    assert main(["lint"]) == 0  # opt-in only


def test_lint_fail_partial_rot_independent_of_fail_orphans(tmp_path, monkeypatch):
    _git_repo_with_partial_rot(tmp_path)
    monkeypatch.chdir(tmp_path)
    # --fail-orphans alone does not gate partial rot
    assert main(["lint", "--fail-orphans"]) == 0


def test_lint_fail_partial_rot_ignores_orphan_only_repo(repo):
    init_scars(repo)
    (repo / ".scars" / "0001-gone.deadend.md").write_text(ORPHAN_SCAR)
    assert main(["lint", "--fail-partial-rot"]) == 0


def test_lint_fail_partial_rot_all_live_exits_zero(tmp_path, monkeypatch):
    _git_repo_with_partial_rot(tmp_path)
    (tmp_path / "src" / "gone").mkdir()
    (tmp_path / "src" / "gone" / "mod.py").write_text("y = 1\n")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    assert main(["lint", "--fail-partial-rot"]) == 0


def test_lint_json_unchanged_by_fail_partial_rot(tmp_path, monkeypatch, capsys):
    _git_repo_with_partial_rot(tmp_path)
    monkeypatch.chdir(tmp_path)
    main(["lint", "--json"])
    base = capsys.readouterr().out
    main(["lint", "--json", "--fail-partial-rot"])
    assert capsys.readouterr().out == base


def test_status_reports_partial_rot_count(tmp_path, monkeypatch, capsys):
    _git_repo_with_partial_rot(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert "1 partial-rot" in out
    assert "0 orphan-detected" in out  # a partial-rot scar is NOT an orphan


def test_orphan_command_reports_partial_rot_count(tmp_path, monkeypatch, capsys):
    _git_repo_with_partial_rot(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(["orphan"]) == 0
    out = capsys.readouterr().out
    assert "no orphan-detected scars" in out  # zero true orphans
    assert "1 partial-rot" in out             # but partial rot surfaced separately
    assert "#7" in out


# ---------------------------------------------------------------------------
# Issue #109: rename-following for orphaned path anchors.
# ---------------------------------------------------------------------------

RENAMED_ORPHAN_SCAR = """\
---
id: 9
type: deadend
title: Anchored to a path that was renamed
severity: medium
confidence: 0.8
created: 2026-06-10
authors: ["claude-code"]
anchors:
  - path: src/old_home.py
evidence:
  - commit: abc1234
status: active
---

The anchored file was git mv'd, not deleted.
"""


def _git_repo_with_renamed_anchor(tmp_path):
    """Real git repo: src/old_home.py existed, then was `git mv`d to
    src/new_home.py — the scar still anchors the pre-rename path."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    init_scars(tmp_path)
    (tmp_path / "src").mkdir(parents=True)
    (tmp_path / "src" / "old_home.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "add old_home.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "mv", "src/old_home.py", "src/new_home.py"],
                   cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "rename to new_home.py"], cwd=tmp_path, check=True)
    (tmp_path / ".scars" / "0009-renamed.deadend.md").write_text(RENAMED_ORPHAN_SCAR)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "add scar"], cwd=tmp_path, check=True)


def test_orphan_command_reports_rename_target(tmp_path, monkeypatch, capsys):
    _git_repo_with_renamed_anchor(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(["orphan"]) == 0
    out = capsys.readouterr().out
    assert "#9" in out
    assert "src/old_home.py" in out
    assert "src/new_home.py" in out
    assert "renamed" in out.lower()


def test_lint_reports_rename_target(tmp_path, monkeypatch, capsys):
    _git_repo_with_renamed_anchor(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(["lint"]) == 0
    out = capsys.readouterr().out
    assert "src/old_home.py" in out
    assert "src/new_home.py" in out
    assert "renamed" in out.lower()


def test_status_reports_rename_target(tmp_path, monkeypatch, capsys):
    _git_repo_with_renamed_anchor(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert "src/old_home.py" in out
    assert "src/new_home.py" in out
    assert "renamed" in out.lower()


def test_orphan_command_deleted_not_renamed_has_no_rename_text(repo, capsys):
    """Deleted-not-renamed keeps the plain 'all anchors dead' wording — no
    'renamed:' text ever appears for a scar with no rename target (#109)."""
    init_scars(repo)
    (repo / ".scars" / "0001-gone.deadend.md").write_text(ORPHAN_SCAR)
    assert main(["orphan"]) == 0
    out = capsys.readouterr().out
    assert "#1" in out
    assert "renamed" not in out.lower()


def test_orphan_fix_renames_rewrites_anchor_line_and_unorphans(tmp_path, monkeypatch, capsys):
    _git_repo_with_renamed_anchor(tmp_path)
    monkeypatch.chdir(tmp_path)
    f = tmp_path / ".scars" / "0009-renamed.deadend.md"
    before = f.read_text()

    assert main(["orphan", "--fix-renames"]) == 0
    out = capsys.readouterr().out
    assert "#9" in out
    assert "fixed" in out.lower()

    after = f.read_text()
    assert after != before
    old, new = parse_scar_text(before), parse_scar_text(after)
    assert new.path_anchors == ["src/new_home.py"]
    # The rewrite leaves its own record (#311): one dated note naming the
    # move and that git, not a heuristic, claimed it.
    today = clock.today()
    assert new.evidence == old.evidence + [
        f'note: fix-renames {today}: path src/old_home.py -> src/new_home.py (git -M) (by t, git-config)']
    assert (new.title, new.status, new.body) == (old.title, old.status, old.body)

    # Re-run: the scar is no longer orphan-detected now that its anchor
    # resolves to the (renamed, still-tracked) file.
    assert main(["orphan"]) == 0
    out2 = capsys.readouterr().out
    assert "#9" not in out2
    assert "no orphan-detected scars" in out2


def test_orphan_fix_renames_leaves_unresolvable_scar_untouched(repo, capsys):
    """No rename target at all (plain delete) → --fix-renames makes no edit
    and says so; read-only stays the default without the flag."""
    init_scars(repo)
    f = repo / ".scars" / "0001-gone.deadend.md"
    f.write_text(ORPHAN_SCAR)
    before = f.read_text()
    assert main(["orphan", "--fix-renames"]) == 0
    out = capsys.readouterr().out
    assert "#1" in out
    assert "not fixed" in out.lower()
    assert f.read_text() == before


def test_orphan_fix_renames_is_opt_in_default_orphan_never_writes(tmp_path, monkeypatch):
    _git_repo_with_renamed_anchor(tmp_path)
    monkeypatch.chdir(tmp_path)
    f = tmp_path / ".scars" / "0009-renamed.deadend.md"
    before = f.read_text()
    assert main(["orphan"]) == 0  # no --fix-renames
    assert f.read_text() == before


# ---------------------------------------------------------------------------
# Harvest ranking surfaces + label instrument (Issue #38, batch 2)
# ---------------------------------------------------------------------------

def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True, text=True)


@pytest.fixture
def harvest_repo(tmp_path):
    """Synthetic git history yielding harvest candidates across sections:
    a deleted component, a revert-shaped commit, and a flapping value."""
    work = tmp_path / "work"
    work.mkdir()
    _git(work.parent, "init", "-q", "-b", "main", str(work))
    _git(work, "config", "user.email", "t@t")
    _git(work, "config", "user.name", "t")
    comp = work / "apps" / "shortlived"
    comp.mkdir(parents=True)
    (comp / "deploy.yaml").write_text("replicas: 1\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "feat: add shortlived app")
    (comp / "deploy.yaml").write_text("replicas: 3\n")
    _git(work, "commit", "-qam", "feat: scale up")
    (comp / "deploy.yaml").write_text("replicas: 1\n")
    _git(work, "commit", "-qam", "fix: revert replicas, instance broke")
    (comp / "deploy.yaml").unlink()
    comp.rmdir()
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "chore: remove shortlived app")
    return work


def test_harvest_prints_id_and_score_per_candidate(harvest_repo, capsys):
    """Each candidate line must surface its stable id and score so a human can
    reference it (the id is what `scar harvest --label` consumes)."""
    assert main(["harvest", str(harvest_repo)]) == 0
    out = capsys.readouterr().out
    from scar.harvest import harvest
    result = harvest(harvest_repo)
    # pick any non-empty section's first candidate; its id and score must print
    for section in result.values():
        for c in section:
            assert c["id"] in out, f"id {c['id']} not surfaced in harvest output"
            # score printed to one decimal, e.g. "3.0"
            assert f"{c['score']:.1f}" in out, f"score {c['score']} not surfaced"


def test_harvest_top_k_returns_n_highest_across_sections(harvest_repo, capsys):
    """--top-k N shows exactly the N highest-scoring candidates across ALL
    sections, ranked by raw score (no cross-type normalization)."""
    from scar.harvest import harvest
    result = harvest(harvest_repo)
    all_cands = [c for section in result.values() for c in section]
    expected = sorted(all_cands, key=lambda c: c["score"], reverse=True)[:2]

    assert main(["harvest", str(harvest_repo), "--top-k", "2"]) == 0
    out = capsys.readouterr().out
    # exactly the 2 highest ids appear; the rest do not
    for c in expected:
        assert c["id"] in out, f"top-k missed expected id {c['id']}"
    excluded = [c for c in all_cands if c not in expected]
    for c in excluded:
        assert c["id"] not in out, f"top-k leaked excluded id {c['id']}"
    # ranked descending: first expected id appears before the second
    assert out.index(expected[0]["id"]) < out.index(expected[1]["id"])


def _first_candidate_id(repo):
    from scar.harvest import harvest
    result = harvest(repo)
    for section in result.values():
        for c in section:
            return c["id"]
    raise AssertionError("fixture produced no candidates")


def test_harvest_label_appends_jsonl_line(harvest_repo, tmp_path, capsys, monkeypatch):
    """--label <id> keep appends one well-formed JSONL line with all fields."""
    import scar.cli as cli
    labels = tmp_path / "labels.jsonl"
    monkeypatch.setattr(cli, "LABELS_PATH_OVERRIDE", labels)
    monkeypatch.setattr("scar.clock.today", lambda: "2026-06-13")
    cid = _first_candidate_id(harvest_repo)

    assert main(["harvest", str(harvest_repo), "--label", cid, "keep",
                 "--note", "real deadend"]) == 0
    lines = labels.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["id"] == cid
    assert rec["label"] == "keep"
    assert rec["note"] == "real deadend"
    assert rec["date"] == "2026-06-13"
    assert "repo" in rec


def test_harvest_label_creates_parent_dir(harvest_repo, tmp_path, monkeypatch):
    """The labels dir/file is created on first write if missing."""
    import scar.cli as cli
    labels = tmp_path / "nested" / "experiments" / "harvest" / "labels.jsonl"
    monkeypatch.setattr(cli, "LABELS_PATH_OVERRIDE", labels)
    cid = _first_candidate_id(harvest_repo)
    assert not labels.parent.exists()
    assert main(["harvest", str(harvest_repo), "--label", cid, "discard"]) == 0
    assert labels.exists()


def test_harvest_label_appends_not_overwrites(harvest_repo, tmp_path, monkeypatch):
    """A second --label appends; it does not clobber the first line."""
    import scar.cli as cli
    labels = tmp_path / "labels.jsonl"
    monkeypatch.setattr(cli, "LABELS_PATH_OVERRIDE", labels)
    cid = _first_candidate_id(harvest_repo)
    main(["harvest", str(harvest_repo), "--label", cid, "keep"])
    main(["harvest", str(harvest_repo), "--label", cid, "discard"])
    assert len(labels.read_text(encoding="utf-8").splitlines()) == 2


def test_harvest_precision_reports_at_n_and_lift(harvest_repo, tmp_path, capsys, monkeypatch):
    """--precision reads labels.jsonl, reports precision@N, base rate and lift."""
    import scar.cli as cli
    labels = tmp_path / "labels.jsonl"
    monkeypatch.setattr(cli, "LABELS_PATH_OVERRIDE", labels)
    cid = _first_candidate_id(harvest_repo)
    assert main(["harvest", str(harvest_repo), "--label", cid, "keep"]) == 0
    capsys.readouterr()

    assert main(["harvest", str(harvest_repo), "--precision"]) == 0
    out = capsys.readouterr().out.lower()
    assert "precision@" in out
    assert "base rate" in out
    assert "lift" in out
    assert "1 labeled" in out  # exactly one label recorded


def test_harvest_precision_no_labels_is_friendly(harvest_repo, tmp_path, capsys, monkeypatch):
    """With no labels yet, --precision explains how to start and exits 0."""
    import scar.cli as cli
    monkeypatch.setattr(cli, "LABELS_PATH_OVERRIDE", tmp_path / "labels.jsonl")
    assert main(["harvest", str(harvest_repo), "--precision"]) == 0
    out = capsys.readouterr().out.lower()
    assert "no labels" in out
    assert "--label" in out


def test_harvest_precision_at_override(harvest_repo, tmp_path, capsys, monkeypatch):
    """--at overrides the default N set."""
    import scar.cli as cli
    labels = tmp_path / "labels.jsonl"
    monkeypatch.setattr(cli, "LABELS_PATH_OVERRIDE", labels)
    cid = _first_candidate_id(harvest_repo)
    main(["harvest", str(harvest_repo), "--label", cid, "keep"])
    capsys.readouterr()
    assert main(["harvest", str(harvest_repo), "--precision", "--at", "1"]) == 0
    out = capsys.readouterr().out
    assert "precision@1" in out
    assert "precision@5" not in out  # default set suppressed by override


def test_harvest_label_rejects_unknown_id(harvest_repo, tmp_path, capsys, monkeypatch):
    """An id not present in the current harvest is rejected; nothing appended."""
    import scar.cli as cli
    labels = tmp_path / "labels.jsonl"
    monkeypatch.setattr(cli, "LABELS_PATH_OVERRIDE", labels)
    assert main(["harvest", str(harvest_repo), "--label", "deadbeef00", "keep"]) == 1
    out = capsys.readouterr().out
    assert "not a harvest candidate" in out.lower() or "unknown" in out.lower()
    assert not labels.exists()


def test_harvest_label_rejects_bogus_label(harvest_repo, tmp_path, capsys, monkeypatch):
    """Only keep/discard are valid; a third value is rejected (precision_at_n
    contract depends on exactly these two)."""
    import scar.cli as cli
    labels = tmp_path / "labels.jsonl"
    monkeypatch.setattr(cli, "LABELS_PATH_OVERRIDE", labels)
    cid = _first_candidate_id(harvest_repo)
    assert main(["harvest", str(harvest_repo), "--label", cid, "maybe"]) == 1
    out = capsys.readouterr().out
    assert "keep" in out.lower() and "discard" in out.lower()
    assert not labels.exists()


def test_harvest_label_date_is_monkeypatchable(harvest_repo, tmp_path, monkeypatch):
    """The date field comes from scar.clock.today, monkeypatchable for determinism."""
    import scar.cli as cli
    labels = tmp_path / "labels.jsonl"
    monkeypatch.setattr(cli, "LABELS_PATH_OVERRIDE", labels)
    monkeypatch.setattr("scar.clock.today", lambda: "1999-12-31")
    cid = _first_candidate_id(harvest_repo)
    main(["harvest", str(harvest_repo), "--label", cid, "keep"])
    rec = json.loads(labels.read_text(encoding="utf-8").splitlines()[0])
    assert rec["date"] == "1999-12-31"


def test_labels_path_defaults_under_scars_dir(harvest_repo):
    # #106: experiments/harvest/labels.jsonl leaked an untracked dir into every
    # adopter's working tree. Default now lives inside .scars/ instead.
    import scar.cli as cli
    assert cli.LABELS_PATH_OVERRIDE is None
    assert cli._labels_path(harvest_repo) == harvest_repo / ".scars" / "harvest-labels.jsonl"


def test_harvest_label_writes_to_new_default_path_not_old(harvest_repo):
    cid = _first_candidate_id(harvest_repo)
    assert main(["harvest", str(harvest_repo), "--label", cid, "keep"]) == 0
    assert (harvest_repo / ".scars" / "harvest-labels.jsonl").exists()
    assert not (harvest_repo / "experiments" / "harvest" / "labels.jsonl").exists()


# --- harvest --write (#136: cold-start bridge) ---

@pytest.fixture
def harvest_write_repo(tmp_path):
    """Synthetic history with LIVE-path signals (unlike harvest_repo, whose
    signal paths all die): a surviving flapping config, a DO-NOT comment on a
    tracked file, a revert whose file survives — plus an initialized .scars/."""
    work = tmp_path / "work"
    work.mkdir()
    _git(work.parent, "init", "-q", "-b", "main", str(work))
    _git(work, "config", "user.email", "t@t")
    _git(work, "config", "user.name", "t")
    cfg = work / "deploy.yaml"
    cfg.write_text("replicas: 1\n")
    (work / "keep.py").write_text("x = 1  # DO NOT remove: breaks prod boot\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "feat: initial config")
    cfg.write_text("replicas: 3\n")
    _git(work, "commit", "-qam", "feat: scale up")
    cfg.write_text("replicas: 1\n")
    _git(work, "commit", "-qam", "fix: revert replicas, instance broke")
    init_scars(work)
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "chore: scar init")
    return work


def test_harvest_write_creates_reviewable_candidate_files(harvest_write_repo, capsys):
    """--write N renders the top-N live-anchored candidates as candidate files
    in .scars/candidates/ — parseable, lint-clean, status candidate, with a
    provenance body pointing the human at promote-or-delete (#136)."""
    from scar.store import parse_scar_text
    from scar.lint import lint_text
    cand_dir = harvest_write_repo / ".scars" / "candidates"
    before = set(cand_dir.glob("*.md"))
    assert main(["harvest", str(harvest_write_repo), "--write", "2"]) == 0
    out = capsys.readouterr().out
    written = set(cand_dir.glob("*.md")) - before
    assert len(written) == 2
    for f in written:
        text = f.read_text(encoding="utf-8")
        scar = parse_scar_text(text)
        assert scar.status == "candidate"
        assert scar.type in ("deadend", "fence")
        assert scar.path_anchors, f"{f.name}: no path anchor"
        assert scar.evidence, f"{f.name}: no evidence"
        assert "harvest" in scar.body.lower()
        # The promote instruction must be runnable as written: promote matches
        # against candidate FILENAMES, so a .scars/candidates/ path prefix
        # makes the suggested command fail (verified live).
        assert f"`scar promote {f.name}`" in scar.body
        errors = [fi for fi in lint_text(text) if fi.level == "error"]
        assert errors == [], f"{f.name}: lint errors {errors}"
        assert f.name in out  # each written file is reported


def test_harvest_write_anchors_only_tracked_paths(harvest_repo, capsys):
    """Candidates whose paths are gone from the tree (harvest_repo's all die)
    are skipped — a dead anchor would be an orphan at birth — and the skip is
    reported, never silent (#136)."""
    init_scars(harvest_repo)
    cand_dir = harvest_repo / ".scars" / "candidates"
    before = set(cand_dir.glob("*.md"))
    assert main(["harvest", str(harvest_repo), "--write", "5"]) == 0
    out = capsys.readouterr().out.lower()
    written = set(cand_dir.glob("*.md")) - before
    tracked = set(subprocess.run(
        ["git", "ls-files"], cwd=harvest_repo, capture_output=True,
        text=True, check=True).stdout.splitlines())
    from scar.store import parse_scar_text
    for f in written:
        scar = parse_scar_text(f.read_text(encoding="utf-8"))
        for anchor in scar.path_anchors:
            assert anchor in tracked, f"{f.name}: dead anchor {anchor}"
    assert "skipped" in out


def test_harvest_write_is_idempotent(harvest_write_repo, capsys):
    """A second --write run must not duplicate or overwrite existing candidate
    files — same slugs are skipped and reported (#136)."""
    cand_dir = harvest_write_repo / ".scars" / "candidates"
    assert main(["harvest", str(harvest_write_repo), "--write", "2"]) == 0
    first = {f.name: f.read_text(encoding="utf-8") for f in cand_dir.glob("*.md")}
    capsys.readouterr()
    assert main(["harvest", str(harvest_write_repo), "--write", "2"]) == 0
    out = capsys.readouterr().out.lower()
    second = {f.name: f.read_text(encoding="utf-8") for f in cand_dir.glob("*.md")}
    assert second == first
    assert "exist" in out


def test_harvest_write_rejects_over_cap(harvest_write_repo, capsys):
    """--write is hard-capped: mined candidates are ~13% precision, so dumping
    dozens of drafts buries the reviewer (#136)."""
    assert main(["harvest", str(harvest_write_repo), "--write", "25"]) == 1
    out = capsys.readouterr().out
    assert "20" in out  # the cap is named


def test_harvest_write_requires_scars_dir(tmp_path, capsys):
    """--write needs .scars/candidates/ to exist — point the user at scar init
    instead of scattering files (#136)."""
    work = tmp_path / "bare"
    work.mkdir()
    _git(work.parent, "init", "-q", "-b", "main", str(work))
    _git(work, "config", "user.email", "t@t")
    _git(work, "config", "user.name", "t")
    (work / "a.py").write_text("x = 1  # DO NOT remove\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "feat: a")
    assert main(["harvest", str(work), "--write", "1"]) == 1
    assert "scar init" in capsys.readouterr().out


def test_harvest_write_recreates_missing_candidates_dir(harvest_write_repo):
    """#370: a missing candidates/ is not 'Scar not initialised'; .scars/ is."""
    import shutil
    shutil.rmtree(harvest_write_repo / ".scars" / "candidates")
    assert main(["harvest", str(harvest_write_repo), "--write", "2"]) == 0
    assert list((harvest_write_repo / ".scars" / "candidates").glob("*.md"))


def test_harvest_write_works_after_last_candidate_promoted(harvest_write_repo):
    """#370: with only .gitkeep left (last candidate promoted), harvest
    --write still runs."""
    cand = harvest_write_repo / ".scars" / "candidates"
    assert (cand / ".gitkeep").is_file()
    assert main(["harvest", str(harvest_write_repo), "--write", "2"]) == 0
    assert list(cand.glob("*.md"))


def test_init_writes_candidates_gitkeep(repo):
    assert main(["init", "--no-seed"]) == 0
    assert (repo / ".scars" / "candidates" / ".gitkeep").is_file()


def test_write_title_and_slug_sanitize_markdown_and_urls():
    """Git text (revert subjects, squash-merge subjects) can carry markdown
    links, emphasis, and bare URLs; leaked into a candidate they make the title
    unreadable and the URL eats the whole 60-char slug budget — seen live as
    `pr-172-https-github-com-daily-nerd-daimon-pull-172-issue-171.md` (#159)."""
    from scar.cli import _write_slug, _write_title
    c = {"subject": "**see [#172](https://github.com/Daily-Nerd/daimon/pull/172)**"
                    " and https://example.com/long/path"}
    title = _write_title("reverts", c)
    assert title == "Reverted: see #172 and"
    assert _write_slug(title) == "reverted-see-172-and"


def test_write_title_keeps_identifiers_verbatim():
    """Keys, files, components and locations are identifiers, not prose: only
    a revert subject is free text and gets cleaned (#402)."""
    from scar.cli import _write_title
    assert _write_title("flapping", {"key": "MAX_RETRY_COUNT",
                                     "file": "src/my_app/settings_prod.py"}) == (
        "Flapping value MAX_RETRY_COUNT in src/my_app/settings_prod.py")
    assert _write_title("comments", {"location": "src/user_service/db_pool.py:42"}) == (
        "Keep-out comment in src/user_service/db_pool.py")
    assert _write_title("deleted_components",
                        {"component": "legacy_payment_gateway"}) == (
        "Deleted component: legacy_payment_gateway")
    assert _write_title("reverts", {"subject": "retry_count failed"}) == (
        "Reverted: retry_count failed")


def test_write_slug_truncates_at_word_boundary():
    """The 60-char slug cut must drop a severed trailing fragment, not keep it
    — unless the slug is a single token with no boundary to cut at (#159)."""
    from scar.cli import _write_slug
    slug = _write_slug("Reverted: introduce comprehensive configuration "
                       "management subsystem overhaul")
    full = ("reverted-introduce-comprehensive-configuration-management-"
            "subsystem-overhaul")
    assert len(slug) <= 60
    assert full.startswith(slug) and full[len(slug)] == "-"
    assert _write_slug("x" * 80) == "x" * 60  # no boundary — keep the raw cut


def test_write_slug_keeps_underscores_and_transliterates():
    """harvest --write goes through the shared filename slugifier (#365)."""
    from scar.cli import _write_slug
    assert _write_slug("my_file_name_landmine") == "my-file-name-landmine"
    assert _write_slug("Ordem de importação") == "ordem-de-importacao"
    assert _write_slug("日本語") == "signal"


def test_harvest_precision_reads_fall_back_to_old_path_when_new_absent(harvest_repo, capsys):
    # An existing local label set at the pre-#106 location must not be
    # silently orphaned by the path move — reads fall back to it.
    cid = _first_candidate_id(harvest_repo)
    old_path = harvest_repo / "experiments" / "harvest" / "labels.jsonl"
    old_path.parent.mkdir(parents=True)
    old_path.write_text(json.dumps({"id": cid, "label": "keep", "note": "",
                                    "date": "2026-01-01", "repo": harvest_repo.name}) + "\n")
    assert main(["harvest", str(harvest_repo), "--precision"]) == 0
    out = capsys.readouterr().out.lower()
    assert "1 labeled" in out


def test_harvest_precision_prefers_new_path_when_both_exist(harvest_repo, capsys):
    # New writes never touch the old location again — once the new path
    # exists, it is authoritative even if a stale old file lingers.
    cid = _first_candidate_id(harvest_repo)
    old_path = harvest_repo / "experiments" / "harvest" / "labels.jsonl"
    old_path.parent.mkdir(parents=True)
    old_path.write_text(json.dumps({"id": "stale-old-entry", "label": "keep", "note": "",
                                    "date": "2026-01-01", "repo": harvest_repo.name}) + "\n")
    assert main(["harvest", str(harvest_repo), "--label", cid, "discard"]) == 0
    capsys.readouterr()
    assert main(["harvest", str(harvest_repo), "--precision"]) == 0
    out = capsys.readouterr().out.lower()
    assert "1 labeled" in out  # only the new file's one label counted


def test_agent_skill_prints_body_with_three_types(repo, capsys):
    assert main(["agent", "skill"]) == 0
    out = capsys.readouterr().out
    assert "name: scar-authoring" in out
    for kind in ("deadend", "fence", "landmine"):
        assert kind in out


# ---------------------------------------------------------------------------
# Rich output (Issue #78): the five human-facing read commands gain a 3-way
# surface — --json (machine), Rich (tty), plain (non-tty, byte-preserved). The
# plain non-tty assertions live in the tests above; here we cover --json keys
# and that the Rich tty path renders without crashing.
# ---------------------------------------------------------------------------


def _force_tty(monkeypatch):
    """Force the tty branch so the Rich renderer runs (under capsys stdout is
    never a real tty). We assert no crash + exit 0, never exact ANSI."""
    import scar.output as out
    monkeypatch.setattr(out, "is_tty", lambda: True)


def test_status_json_emits_structured_counts(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "candidates" / "x.md").write_text(CANDIDATE)
    assert main(["status", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["counts"]["candidates"] == 1
    assert data["counts"]["active"] == 0
    assert isinstance(data["active"], list)


def test_status_tty_renders_scar_data(repo, capsys, monkeypatch):
    init_scars(repo)
    (repo / ".scars" / "candidates" / "x.md").write_text(CANDIDATE)
    _force_tty(monkeypatch)
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    # a renderer that dropped the candidate would still exit 0 — assert the data.
    assert "x.md" in out           # the pending candidate is named
    assert "1 candidate" in out    # and counted


def test_lint_json_emits_findings_and_summary(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0001-gone.deadend.md").write_text(ORPHAN_SCAR)
    assert main(["lint", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["files"] >= 1
    assert any(o["scar_id"] == 1 for o in data["orphans"])
    assert "failed" in data


def test_lint_json_broken_scar_exit_one_and_lists_file(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0001-bad.deadend.md").write_text("# nope\n")
    assert main(["lint", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert any("0001-bad.deadend.md" in f["file"] for f in data["findings"])


def test_lint_tty_renders_orphan_finding(repo, capsys, monkeypatch):
    init_scars(repo)
    (repo / ".scars" / "0001-gone.deadend.md").write_text(ORPHAN_SCAR)
    _force_tty(monkeypatch)
    assert main(["lint"]) == 0
    out = capsys.readouterr().out
    assert "scar #1" in out           # the orphan finding surfaces its id
    assert "src/long_gone/" in out    # ...and the dead anchor path
    assert "orphan" in out.lower()


def test_check_json_lists_anchored_scars(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    main(["promote", "tried-x", "--reviewer", "k"])
    (repo / "src").mkdir()
    capsys.readouterr()
    assert main(["check", "src/thing.py", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["path"] == "src/thing.py"
    assert any(s["title"] == "Tried X, failed" for s in data["scars"])


def test_check_tty_renders_scar_content(repo, capsys, monkeypatch):
    init_scars(repo)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    main(["promote", "tried-x", "--reviewer", "k"])
    (repo / "src").mkdir()
    capsys.readouterr()  # flush promote output
    _force_tty(monkeypatch)
    assert main(["check", "src/thing.py"]) == 0
    out = capsys.readouterr().out
    assert "Tried X, failed" in out  # the anchored scar's title
    assert "deadend" in out          # its type
    assert "Why X failed" in out     # its body


def test_check_default_no_exit_code_always_zero(repo, capsys):
    # #106: back-compat — without --exit-code, check never fails CI even when
    # a scar fires. Only --exit-code turns check into a gate.
    init_scars(repo)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    main(["promote", "tried-x", "--reviewer", "k"])
    (repo / "src").mkdir()
    assert main(["check", "src/thing.py"]) == 0


def test_check_exit_code_fires_returns_nonzero(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    main(["promote", "tried-x", "--reviewer", "k"])
    (repo / "src").mkdir()
    assert main(["check", "src/thing.py", "--exit-code"]) == 1


def test_check_exit_code_clean_path_returns_zero(repo, capsys):
    init_scars(repo)
    assert main(["check", "docs/x.md", "--exit-code"]) == 0


def test_check_multiple_paths_union(repo, capsys):
    # #106: check accepts several paths in one call and gates on their union.
    init_scars(repo)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    main(["promote", "tried-x", "--reviewer", "k"])
    (repo / "src").mkdir()
    capsys.readouterr()
    assert main(["check", "docs/x.md", "src/thing.py", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["paths"] == ["docs/x.md", "src/thing.py"]
    assert any(s["title"] == "Tried X, failed" for s in data["scars"])


def test_check_multiple_paths_exit_code_fires_if_any_hits(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    main(["promote", "tried-x", "--reviewer", "k"])
    (repo / "src").mkdir()
    assert main(["check", "docs/x.md", "src/thing.py", "--exit-code"]) == 1


def test_check_diff_mode_gates_on_union_of_changed_files(repo, capsys):
    # #106: --diff mirrors inject --diff's file-discovery (match._diff_targets)
    # so check can gate a whole PR diff, not just one path at a time.
    init_scars(repo)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    main(["promote", "tried-x", "--reviewer", "k"])
    capsys.readouterr()
    diff = """\
diff --git a/src/thing.py b/src/thing.py
--- a/src/thing.py
+++ b/src/thing.py
@@ -0,0 +1 @@
+print("x")
"""
    assert main(["check", "--diff", diff, "--exit-code"]) == 1
    out = capsys.readouterr().out
    assert "Tried X, failed" in out


def test_check_diff_mode_clean_returns_zero(repo, capsys):
    init_scars(repo)
    diff = """\
diff --git a/docs/x.md b/docs/x.md
--- a/docs/x.md
+++ b/docs/x.md
@@ -0,0 +1 @@
+hello
"""
    assert main(["check", "--diff", diff, "--exit-code"]) == 0


# ---------------------------------------------------------------------------
# Task 5: `scar check --diff` surfaces violations (violation field, Task 4's
# find_violations_for_diff feeding the CLI)
# ---------------------------------------------------------------------------

VIOLATION_SCAR = """\
---
id: 42
type: fence
title: No raw sleep calls
severity: critical
confidence: 0.9
created: 2026-06-10
authors: ["claude-code"]
anchors:
  - path: src/
evidence:
  - commit: abc1234
violation: "sleep\\((?:[0-6])\\)"
status: active
---

Do not call sleep with a small value.
"""

DIFF_WITH_VIOLATION = """\
diff --git a/src/thing.py b/src/thing.py
--- a/src/thing.py
+++ b/src/thing.py
@@ -0,0 +1 @@
+time.sleep(2)
"""


def test_check_diff_violation_appears_in_json_exit_zero_without_flag(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0042-nosleep.fence.md").write_text(VIOLATION_SCAR)
    capsys.readouterr()
    assert main(["check", "--diff", DIFF_WITH_VIOLATION, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["violations"] == [{
        "scar_id": 42,
        "title": "No raw sleep calls",
        "path": "src/thing.py",
        "excerpt": "time.sleep(2)",
    }]


def test_check_diff_violation_exit_code_returns_nonzero(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0042-nosleep.fence.md").write_text(VIOLATION_SCAR)
    assert main(["check", "--diff", DIFF_WITH_VIOLATION, "--exit-code"]) == 1


def test_check_diff_scars_fire_but_no_violation_gives_empty_list(repo, capsys):
    # #106-adjacent: a scar can fire on a diff via its path anchor without its
    # (absent or non-matching) violation regex ever tripping — violations must
    # report [] rather than being conflated with the scars list.
    init_scars(repo)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    main(["promote", "tried-x", "--reviewer", "k"])
    capsys.readouterr()
    diff = """\
diff --git a/src/thing.py b/src/thing.py
--- a/src/thing.py
+++ b/src/thing.py
@@ -0,0 +1 @@
+print("x")
"""
    assert main(["check", "--diff", diff, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["scars"]  # the scar did fire (path anchor)
    assert data["violations"] == []


def test_check_exit_code_trips_on_violation_even_with_zero_top_k(repo, capsys):
    # Violations bypass --top-k truncation — even when scars list is empty,
    # exit-code should trip if violations are found. This pins the
    # `(hits or violations)` OR-branch at line 546 of cli.py.
    init_scars(repo)
    (repo / ".scars" / "0042-nosleep.fence.md").write_text(VIOLATION_SCAR)
    capsys.readouterr()
    assert main(["check", "--diff", DIFF_WITH_VIOLATION, "--exit-code", "--top-k", "0", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["scars"] == []  # --top-k 0 truncates all scars
    assert len(data["violations"]) == 1  # but violation still present
    assert data["violations"][0]["scar_id"] == 42


def test_check_fail_violations_exits_one_on_a_tripped_violation(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0042-nosleep.fence.md").write_text(VIOLATION_SCAR)
    assert main(["check", "--diff", DIFF_WITH_VIOLATION, "--fail-violations"]) == 1


def test_check_fail_violations_ignores_a_path_only_match(repo, capsys):
    # The point of the flag: a scar that fires on a path anchor alone is not a
    # failure, unlike --exit-code which fails on any firing scar.
    init_scars(repo)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    main(["promote", "tried-x", "--reviewer", "k"])
    capsys.readouterr()
    diff = """\
diff --git a/src/thing.py b/src/thing.py
--- a/src/thing.py
+++ b/src/thing.py
@@ -0,0 +1 @@
+print("x")
"""
    assert main(["check", "--diff", diff, "--fail-violations", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["scars"]
    assert main(["check", "--diff", diff, "--exit-code"]) == 1


def test_check_fail_violations_without_violation_returns_zero(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0042-nosleep.fence.md").write_text(VIOLATION_SCAR)
    diff = DIFF_WITH_VIOLATION.replace("sleep(2)", "wait(2)")
    assert main(["check", "--diff", diff, "--fail-violations"]) == 0


def test_check_fail_violations_trips_even_with_zero_top_k(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0042-nosleep.fence.md").write_text(VIOLATION_SCAR)
    assert main(["check", "--diff", DIFF_WITH_VIOLATION, "--fail-violations", "--top-k", "0"]) == 1


def test_check_fail_violations_needs_a_diff(repo, capsys):
    # Path mode never computes violations, so a silent 0 would read as "clean".
    init_scars(repo)
    capsys.readouterr()
    assert main(["check", "src/thing.py", "--fail-violations"]) == 1
    assert "--fail-violations needs --diff" in capsys.readouterr().out


def test_check_path_mode_json_has_no_violations_key(repo, capsys):
    # path (non-diff) mode is unchanged: no violations key at all.
    init_scars(repo)
    (repo / "src").mkdir()
    capsys.readouterr()
    assert main(["check", "src/thing.py", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert "violations" not in data


def test_why_json_lists_records(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    main(["promote", "tried-x", "--reviewer", "k"])
    (repo / "src").mkdir()
    capsys.readouterr()
    assert main(["why", "src", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert any(r["title"] == "Tried X, failed" for r in data["records"])


def test_why_tty_renders_scar_history(repo, capsys, monkeypatch):
    init_scars(repo)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    main(["promote", "tried-x", "--reviewer", "k"])
    (repo / "src").mkdir()
    capsys.readouterr()  # flush promote output
    _force_tty(monkeypatch)
    assert main(["why", "src"]) == 0
    out = capsys.readouterr().out
    assert "Tried X, failed" in out  # the recorded scar's title
    assert "deadend" in out          # its type
    assert "src" in out              # scoped to the queried path


def test_orphan_json_lists_detected(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0005-both.deadend.md").write_text(MULTI_ANCHOR_ORPHAN)
    assert main(["orphan", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert any(o["scar_id"] == 5 for o in data["orphan_detected"])


def test_orphan_tty_renders_dead_anchor_detail(repo, capsys, monkeypatch):
    init_scars(repo)
    (repo / ".scars" / "0005-both.deadend.md").write_text(MULTI_ANCHOR_ORPHAN)
    _force_tty(monkeypatch)
    assert main(["orphan"]) == 0
    out = capsys.readouterr().out
    # the dead anchor's identifying detail must survive into the report so a
    # renderer that silently dropped the finding is caught.
    assert "orphan-detected" in out
    assert "src/dead_dir/" in out       # the dead path anchor
    assert "1 orphan(s) detected" in out


# ---------------------------------------------------------------------------
# Symbol drift surfaced in lint (#99 Phase 3 finale) — advisory only, never
# changes the lint exit code.
# ---------------------------------------------------------------------------

@symbols_extra
def test_lint_json_includes_symbol_drift(repo, capsys):
    def git(*a):
        subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)

    git("config", "user.email", "t@t.t")
    git("config", "user.name", "t")
    src = repo / "store.py"
    src.write_text("class SessionStore:\n    def save(self):\n        x = 1\n        return x\n")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                         capture_output=True, text=True, check=True).stdout.strip()

    scars = repo / ".scars"
    scars.mkdir()
    (scars / "s.md").write_text(
        "---\ntype: deadend\ntitle: t\nseverity: medium\nconfidence: 1.0\n"
        "anchors:\n  - path: store.py\n  - symbol: SessionStore.save\n"
        f"evidence:\n  - commit: {sha}\nstatus: active\n---\nbody\n")
    git("add", "-A")
    git("commit", "-q", "-m", "add scar")
    src.write_text("class SessionStore:\n    def save(self):\n        return compute(other())\n")
    git("add", "-A")
    git("commit", "-q", "-m", "rewrite save")

    capsys.readouterr()  # flush
    rc = main(["lint", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0  # advisory: drift never fails lint
    drift = data["symbol_drift"]
    assert len(drift) == 1
    assert drift[0]["symbol"] == "SessionStore.save"
    assert drift[0]["sha"] == sha


# --- stats (#106: firing observability) ---

def _write_firing_log(state_dir, records):
    state_dir.mkdir(parents=True, exist_ok=True)
    with (state_dir / "firing-log.jsonl").open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")


def test_stats_no_firings_yet(repo, capsys, monkeypatch):
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["total_firings"] == 0
    assert data["per_scar"] == []
    assert data["most_fired"] is None
    assert data["last_fired"] is None
    assert data["never_fired"] == [1]


def test_stats_aggregates_counts_and_never_fired(repo, capsys, monkeypatch):
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    (repo / ".scars" / "0002-b.deadend.md").write_text(_active_scar(2, "Scar two"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1},
        {"ts": "2026-06-11T09:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1, 2], "count": 2},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["total_firings"] == 3
    assert _entry(1, 2, 2, last="2026-06-11T09:00:00", since="2026-06-10T10:00:00") in data["per_scar"]
    assert _entry(2, 1, 1, last="2026-06-11T09:00:00", since="2026-06-11T09:00:00") in data["per_scar"]
    assert data["most_fired"] == 1
    assert data["last_fired"] == "2026-06-11T09:00:00"
    assert data["never_fired"] == []


def test_stats_plain_output_reports_never_fired_and_disclaimer(repo, capsys, monkeypatch):
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    assert main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "0" in out
    assert "never fired" in out.lower()
    assert "#1" in out
    # scope honesty (#106): must not claim honor-tracking, only firing counts
    assert "honor" in out.lower()


def _stats_log(repo, monkeypatch, entries):
    state = repo / "state"
    state.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    with open(state / "firing-log.jsonl", "a", encoding="utf-8") as fh:
        for scar_ids in entries:
            fh.write(json.dumps({"ts": "2026-07-02T10:00:00", "repo": str(repo),
                                 "target": "x", "scar_ids": scar_ids,
                                 "count": len(scar_ids)}) + "\n")


def test_stats_advisory_on_skewed_distribution(repo, capsys, monkeypatch):
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    (repo / ".scars" / "0002-b.deadend.md").write_text(_active_scar(2, "Scar two"))
    _stats_log(repo, monkeypatch, [[1]] * 30 + [[2]] * 2)
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["advisories"][0]["id"] == 1
    assert "over-broad" in data["advisories"][0]["note"]


def test_stats_no_advisory_below_thresholds(repo, capsys, monkeypatch):
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    (repo / ".scars" / "0002-b.deadend.md").write_text(_active_scar(2, "Scar two"))
    _stats_log(repo, monkeypatch, [[1]] * 5 + [[2]] * 5)
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["advisories"] == []


def _entry(sid, count, unknown, unmatched=0, last=None, since=None):
    """A per_scar entry from rows that predate `armed_ids` (#544)."""
    return {"id": sid, "count": count, "command_count": 0, "armed_firings": 0,
            "armed_unknown": unknown, "violations": None,
            "violations_unmatched": unmatched, "last_fired": last,
            "counted_since": since}


def test_stats_counts_violations_from_log(repo, capsys, monkeypatch):
    """Violation records in the firing log contribute violation_ids counts
    to per_scar entries; a scar can have violations without firing."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    (repo / ".scars" / "0002-b.deadend.md").write_text(_active_scar(2, "Scar two"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1},
        {"ts": "2026-06-11T09:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1},
        {"ts": "2026-06-12T08:00:00", "repo": str(repo), "target": "src/b.py",
         "violation_ids": [1]},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["total_firings"] == 2
    per_scar_1 = [e for e in data["per_scar"] if e["id"] == 1][0]
    assert per_scar_1 == _entry(1, 2, 2, unmatched=1, last="2026-06-11T09:00:00",
                              since="2026-06-10T10:00:00")


def test_stats_most_fired_excludes_zero_firing_scar(repo, capsys, monkeypatch):
    """A scar that only has a violation record (never actually fired) must
    not be reported as most_fired while simultaneously appearing in
    never_fired — that is contradictory."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-12T08:00:00", "repo": str(repo), "target": "src/b.py",
         "violation_ids": [1]},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["most_fired"] is None
    assert 1 in data["never_fired"]
    per_scar_1 = [e for e in data["per_scar"] if e["id"] == 1][0]
    assert per_scar_1 == _entry(1, 0, 0, unmatched=1, since="2026-06-12T08:00:00")


def test_stats_rejects_string_violation_ids(repo, capsys, monkeypatch):
    """A malformed record with violation_ids as a string (not a list) must be
    skipped entirely, not iterated character-by-character into phantom
    per_scar entries with string ids."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1},
        {"ts": "2026-06-11T09:00:00", "repo": str(repo), "target": "src/b.py",
         "violation_ids": "12"},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    ids = [e["id"] for e in data["per_scar"]]
    assert "1" not in ids
    assert "2" not in ids
    per_scar_1 = [e for e in data["per_scar"] if e["id"] == 1][0]
    assert per_scar_1 == _entry(1, 1, 1, last="2026-06-10T10:00:00",
                              since="2026-06-10T10:00:00")


def test_stats_violations_default_to_null_no_crash(repo, capsys, monkeypatch):
    """Old-format firing logs with no violation records do not crash; rows
    that cannot be judged report null violations, never 0 (#544)."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    per_scar_1 = [e for e in data["per_scar"] if e["id"] == 1][0]
    assert per_scar_1["violations"] is None


def test_stats_filters_out_other_repos_records(repo, capsys, monkeypatch):
    """The firing log is machine-global; stats must scope to the current repo
    (#137). Scar ids are per-repo sequential ints, so a foreign repo's #1 is a
    DIFFERENT scar than this repo's #1 — counting it both inflates the count
    and corrupts never-fired/advisory math."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    (repo / ".scars" / "0002-b.deadend.md").write_text(_active_scar(2, "Scar two"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1},
        # Foreign repo: colliding id (#1) and an id this repo doesn't have (#9)
        {"ts": "2026-06-12T10:00:00", "repo": "/somewhere/else", "target": "x",
         "scar_ids": [1, 9], "count": 2},
        {"ts": "2026-06-13T10:00:00", "repo": "/somewhere/else", "target": "x",
         "violation_ids": [1], "count": 1},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["repo"] == str(repo)
    assert data["total_firings"] == 1
    assert data["per_scar"] == [_entry(1, 1, 1, last="2026-06-10T10:00:00",
                                       since="2026-06-10T10:00:00")]
    assert data["last_fired"] == "2026-06-10T10:00:00"
    assert data["never_fired"] == [2]


def test_stats_excludes_records_missing_repo_field(repo, capsys, monkeypatch):
    """A record with no repo field cannot be attributed to this repo — exclude
    it from the scoped view rather than guessing (#137)."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "target": "src/a.py",
         "scar_ids": [1], "count": 1},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["total_firings"] == 0
    assert data["never_fired"] == [1]


def test_stats_survives_non_dict_log_lines(repo, capsys, monkeypatch):
    """The log is written best-effort from a fail-open hook, so any JSON shape
    can appear (landmine #12): `null`, `[]`, bare numbers. Valid JSON that
    isn't a dict must be skipped, not crash the reader at rec.get()."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    state = repo / "state"
    state.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    (state / "firing-log.jsonl").write_text(
        "null\n[]\n42\n"
        + json.dumps({"ts": "2026-06-10T10:00:00", "repo": str(repo),
                      "target": "x", "scar_ids": [1], "count": 1}) + "\n")
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["total_firings"] == 1


def test_stats_all_repos_groups_per_repo_without_merging_ids(repo, capsys, monkeypatch):
    """--all-repos shows the whole machine-global log grouped per repo; ids
    from different repos are never summed into one row (#137)."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1},
        {"ts": "2026-06-12T10:00:00", "repo": "/somewhere/else", "target": "x",
         "scar_ids": [1, 9], "count": 2},
        {"ts": "2026-06-13T10:00:00", "repo": "/somewhere/else", "target": "x",
         "violation_ids": [1], "count": 1},
    ])
    assert main(["stats", "--all-repos", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["all_repos"] is True
    groups = {g["repo"]: g for g in data["repos"]}
    assert groups[str(repo)]["total_firings"] == 1
    assert groups[str(repo)]["per_scar"] == [
        _entry(1, 1, 1, last="2026-06-10T10:00:00", since="2026-06-10T10:00:00")]
    other = groups["/somewhere/else"]
    assert other["total_firings"] == 2
    assert other["per_scar"] == [
        _entry(1, 1, 1, unmatched=1, last="2026-06-12T10:00:00",
               since="2026-06-12T10:00:00"),
        _entry(9, 1, 1, last="2026-06-12T10:00:00", since="2026-06-12T10:00:00")]


# ---------------------------------------------------------------------------
# scar reanchor (#111) — orphan recovery v1: propose new anchors for
# orphaned/partial-rot scars. Propose-only by default, read-only. --apply
# requires --id, rewrites only single-high-confidence+tracked anchors,
# never flips status.
# ---------------------------------------------------------------------------

def _reanchor_scar(*, id: int, path_anchors=(), pattern_anchors=(), symbol_anchors=()) -> str:
    anchor_lines = ""
    for p in path_anchors:
        anchor_lines += f"  - path: {p}\n"
    for pat in pattern_anchors:
        anchor_lines += f'  - pattern: "{pat}"\n'
    for s in symbol_anchors:
        anchor_lines += f"  - symbol: {s}\n"
    return (
        f"---\n"
        f"id: {id}\n"
        f"type: deadend\n"
        f"title: reanchor test scar {id}\n"
        f"severity: medium\n"
        f"confidence: 0.8\n"
        f"created: 2026-06-10\n"
        f'authors: ["claude-code"]\n'
        f"anchors:\n"
        f"{anchor_lines}"
        f"evidence:\n"
        f"  - commit: abc1234\n"
        f"status: active\n"
        f"---\n\n"
        f"Body text.\n"
    )


def _init_bare_git(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@t.t")
    _git(tmp_path, "config", "user.name", "t")


def _pad(tag: str, n: int = 10) -> str:
    """Padding lines that make a same-commit move fall BELOW git's own -M
    rename-similarity threshold (so build_rename_map/#109 does not silently
    claim the anchor first) while staying well ABOVE reanchor's own overlap
    threshold (which only counts what survives from the OLD file, not what
    was added to the new one)."""
    return "".join(f"def pad_{tag}_{i}():\n    return 'padding {tag} line number {i} here'\n"
                   for i in range(n))


def test_reanchor_proposes_high_confidence_for_same_commit_move(tmp_path, monkeypatch, capsys):
    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    content = ("def hello():\n    return 'world from old module'\n\n"
               "def helper():\n    return 42\n")
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "old_module.py").write_text(content)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add old_module")
    (tmp_path / "src" / "old_module.py").unlink()
    # Padded so git's OWN -M rename heuristic doesn't already claim this
    # (that's #109's territory) — reanchor's overlap ratio only counts what
    # survives from old_module.py, so padding doesn't dilute it.
    (tmp_path / "src" / "new_module.py").write_text(content + _pad("a"))
    f = tmp_path / ".scars" / "0020-moved.deadend.md"
    f.write_text(_reanchor_scar(id=20, path_anchors=["src/old_module.py"]))
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "move old_module to new_module + add scar")
    monkeypatch.chdir(tmp_path)

    before = f.read_text()
    assert main(["reanchor"]) == 0
    out = capsys.readouterr().out
    assert "#20" in out
    assert "src/old_module.py" in out
    assert "src/new_module.py" in out
    assert "high" in out.lower()
    assert f.read_text() == before  # read-only by default


def test_reanchor_finds_later_commit_move_via_pickaxe(tmp_path, monkeypatch, capsys):
    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    content = ("def hello():\n    return 'a very distinctive marker string here'\n\n"
               "def helper():\n    return 99\n")
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "old_module.py").write_text(content)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add old_module")
    (tmp_path / "src" / "old_module.py").unlink()
    f = tmp_path / ".scars" / "0021-moved.deadend.md"
    f.write_text(_reanchor_scar(id=21, path_anchors=["src/old_module.py"]))
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "delete old_module + add scar")
    (tmp_path / "README.md").write_text("unrelated intervening change\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "unrelated change")
    (tmp_path / "src" / "new_module.py").write_text(content)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add new_module elsewhere")
    monkeypatch.chdir(tmp_path)

    assert main(["reanchor"]) == 0
    out = capsys.readouterr().out
    assert "#21" in out
    assert "src/new_module.py" in out


def test_reanchor_truly_deleted_no_proposal(tmp_path, monkeypatch, capsys):
    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "gone.py").write_text(
        "def gone():\n    return 'nothing like this exists elsewhere'\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add gone")
    (tmp_path / "src" / "gone.py").unlink()
    (tmp_path / ".scars" / "0022-gone.deadend.md").write_text(
        _reanchor_scar(id=22, path_anchors=["src/gone.py"]))
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "delete gone + add scar")
    monkeypatch.chdir(tmp_path)

    assert main(["reanchor"]) == 0
    out = capsys.readouterr().out
    assert "no reanchor proposals" in out.lower()


def test_reanchor_ambiguous_reports_both_and_apply_refuses(tmp_path, monkeypatch, capsys):
    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    content = ("def shared():\n    return 'duplicated content across two files'\n\n"
               "def more():\n    return 7\n")
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "shared.py").write_text(content)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add shared")
    (tmp_path / "src" / "shared.py").unlink()
    # Distinct padding per copy so git's -M rename pairing (which greedily
    # matches ONE target and would otherwise silently resolve this via #109)
    # doesn't fire; both copies still overlap fully with the dead content.
    (tmp_path / "src" / "copy_one.py").write_text(content + _pad("one"))
    (tmp_path / "src" / "copy_two.py").write_text(content + _pad("two"))
    f = tmp_path / ".scars" / "0023-ambiguous.deadend.md"
    f.write_text(_reanchor_scar(id=23, path_anchors=["src/shared.py"]))
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "delete shared, duplicate + add scar")
    monkeypatch.chdir(tmp_path)

    assert main(["reanchor"]) == 0
    out = capsys.readouterr().out
    assert "#23" in out
    assert "src/copy_one.py" in out
    assert "src/copy_two.py" in out

    before = f.read_text()
    assert main(["reanchor", "--apply", "--id", "23"]) == 0
    out2 = capsys.readouterr().out
    assert "ambiguous" in out2.lower()
    assert f.read_text() == before  # apply refuses; file untouched


def test_reanchor_apply_rewrites_exactly_one_line(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("scar.clock.today", lambda: "2026-09-02")
    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    content = ("def hello():\n    return 'world from old module'\n\n"
               "def helper():\n    return 42\n")
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "old_module.py").write_text(content)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add old_module")
    (tmp_path / "src" / "old_module.py").unlink()
    (tmp_path / "src" / "new_module.py").write_text(content + _pad("b"))
    f = tmp_path / ".scars" / "0024-moved.deadend.md"
    f.write_text(_reanchor_scar(id=24, path_anchors=["src/old_module.py"]))
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "move old_module to new_module + add scar")
    monkeypatch.chdir(tmp_path)

    before = f.read_text()
    assert main(["reanchor", "--apply", "--id", "24"]) == 0
    out = capsys.readouterr().out
    assert "fixed" in out.lower()

    after = f.read_text()
    before_lines = before.split("\n")
    after_lines = after.split("\n")
    # One line changed (the anchor), one line added (the evidence note, #296).
    assert len(after_lines) == len(before_lines) + 1
    diffs = [(b, a) for b, a in zip(before_lines, after_lines) if b != a]
    assert diffs[0] == ("  - path: src/old_module.py", "  - path: src/new_module.py")
    assert "status: active" in after  # no status flip
    note = ('  - note: reanchored 2026-09-02: path src/old_module.py -> '
            'src/new_module.py (tier: high) (by t, git-config)')
    assert note in after
    assert "  - commit: abc1234" in after  # existing evidence entry kept


def test_reanchor_apply_multi_anchor_partial(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("scar.clock.today", lambda: "2026-09-02")
    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    content = ("def hello():\n    return 'world from old module'\n\n"
               "def helper():\n    return 42\n")
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "old_module.py").write_text(content)
    (tmp_path / "src" / "gone.py").write_text(
        "def gone():\n    return 'nothing like this exists elsewhere'\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add old_module + gone")
    (tmp_path / "src" / "old_module.py").unlink()
    (tmp_path / "src" / "new_module.py").write_text(content + _pad("c"))
    (tmp_path / "src" / "gone.py").unlink()
    f = tmp_path / ".scars" / "0025-multi.deadend.md"
    f.write_text(_reanchor_scar(id=25, path_anchors=["src/old_module.py", "src/gone.py"]))
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "move one, delete other + add scar")
    monkeypatch.chdir(tmp_path)

    before = f.read_text()
    assert main(["reanchor", "--apply", "--id", "25"]) == 0
    out = capsys.readouterr().out
    assert "fixed" in out.lower()
    assert "not fixed" in out.lower()

    after = f.read_text()
    before_lines = before.split("\n")
    after_lines = after.split("\n")
    assert len(after_lines) == len(before_lines) + 1
    diffs = [(b, a) for b, a in zip(before_lines, after_lines) if b != a]
    assert diffs[0] == ("  - path: src/old_module.py", "  - path: src/new_module.py")
    assert "  - path: src/gone.py" in after_lines  # untouched, no candidate found
    note = ('  - note: reanchored 2026-09-02: path src/old_module.py -> '
            'src/new_module.py (tier: high) (by t, git-config)')
    assert note in after


@symbols_extra
def test_reanchor_apply_note_uses_symbol_anchor_kind_word(tmp_path, monkeypatch, capsys):
    """The note names the anchor kind that moved ('symbol', not 'path'),
    so an auditor can tell what kind of guess was recorded (#296).

    Symbol proposals only fire off a REACHABLE evidence commit
    (propose_symbol_reanchors_for_scar filters _commit_shas by _reachable):
    a fixture with a made-up SHA like _reanchor_scar's 'abc1234' never
    proposes anything with the [symbols] extra actually installed, so this
    test captures the real commit that added old_helper and cites it."""
    monkeypatch.setattr("scar.clock.today", lambda: "2026-09-02")
    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    # Same shape as test_reanchor.py's _OLD_BODY/_NEW_NAME_SAME_SHAPE, proven
    # to fingerprint above the high-confidence threshold on a pure rename.
    old_body = ("def old_helper(items):\n"
                "    total = 0\n"
                "    for item in items:\n"
                "        if item > 0:\n"
                "            total += item\n"
                "    return total\n")
    new_body = ("def new_helper(items):\n"
                "    total = 0\n"
                "    for item in items:\n"
                "        if item > 0:\n"
                "            total += item\n"
                "    return total\n")
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "mod.py").write_text(old_body)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add old_helper")
    evidence_sha = subprocess.run(
        ["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True).stdout.strip()
    (tmp_path / "src" / "mod.py").write_text(new_body)
    f = tmp_path / ".scars" / "0034-symbol.deadend.md"
    f.write_text(
        "---\n"
        "id: 34\n"
        "type: deadend\n"
        "title: reanchor test scar 34\n"
        "severity: medium\n"
        "confidence: 0.8\n"
        "created: 2026-06-10\n"
        'authors: ["claude-code"]\n'
        "anchors:\n"
        "  - path: src/mod.py\n"
        "  - symbol: old_helper\n"
        "evidence:\n"
        f"  - commit: {evidence_sha}\n"
        "status: active\n"
        "---\n\n"
        "Body text.\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "rename old_helper to new_helper + add scar")
    monkeypatch.chdir(tmp_path)

    assert main(["reanchor", "--apply", "--id", "34"]) == 0
    out = capsys.readouterr().out
    assert "fixed [#34] symbol old_helper -> src/mod.py::new_helper" in out

    after = f.read_text()
    assert "  - symbol: src/mod.py::new_helper" in after
    note = ('  - note: reanchored 2026-09-02: symbol old_helper -> '
            'src/mod.py::new_helper (tier: high) (by t, git-config)')
    assert note in after


def test_reanchor_apply_note_created_when_scar_has_no_evidence_block(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("scar.clock.today", lambda: "2026-09-02")
    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    content = ("def hello():\n    return 'world from old module'\n\n"
               "def helper():\n    return 42\n")
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "old_module.py").write_text(content)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add old_module")
    (tmp_path / "src" / "old_module.py").unlink()
    (tmp_path / "src" / "new_module.py").write_text(content + _pad("e"))
    f = tmp_path / ".scars" / "0035-moved.deadend.md"
    f.write_text(
        "---\n"
        "id: 35\n"
        "type: deadend\n"
        "title: reanchor test scar 35, no evidence\n"
        "severity: medium\n"
        "confidence: 0.8\n"
        "created: 2026-06-10\n"
        'authors: ["claude-code"]\n'
        "anchors:\n"
        "  - path: src/old_module.py\n"
        "status: active\n"
        "---\n\n"
        "Body text.\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "move old_module to new_module + add scar")
    monkeypatch.chdir(tmp_path)

    assert main(["reanchor", "--apply", "--id", "35"]) == 0
    after = f.read_text()
    assert "evidence:" in after
    note = ('  - note: reanchored 2026-09-02: path src/old_module.py -> '
            'src/new_module.py (tier: high) (by t, git-config)')
    assert note in after


def test_reanchor_apply_note_survives_parse_round_trip(tmp_path, monkeypatch, capsys):
    from scar.model import parse_scar_text
    monkeypatch.setattr("scar.clock.today", lambda: "2026-09-02")
    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    content = ("def hello():\n    return 'world from old module'\n\n"
               "def helper():\n    return 42\n")
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "old_module.py").write_text(content)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add old_module")
    (tmp_path / "src" / "old_module.py").unlink()
    (tmp_path / "src" / "new_module.py").write_text(content + _pad("f"))
    f = tmp_path / ".scars" / "0036-moved.deadend.md"
    f.write_text(_reanchor_scar(id=36, path_anchors=["src/old_module.py"]))
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "move old_module to new_module + add scar")
    monkeypatch.chdir(tmp_path)

    assert main(["reanchor", "--apply", "--id", "36"]) == 0
    scar = parse_scar_text(f.read_text())
    # parse_scar_text unquotes evidence values (same as pattern/violation/url):
    # the wrapper is a serialization detail, the note text is what survives.
    note = "note: reanchored 2026-09-02: path src/old_module.py -> src/new_module.py (tier: high) (by t, git-config)"
    assert note in scar.evidence
    assert scar.path_anchors == ["src/new_module.py"]


def test_reanchor_apply_note_lints_clean_no_unreachable_evidence_complaint(
        tmp_path, monkeypatch, capsys):
    """A note: entry needs no reachability check (only commit: does), so it
    must not trip evidence-unreachable and must not read as missing evidence."""
    from scar.lint import lint_text
    monkeypatch.setattr("scar.clock.today", lambda: "2026-09-02")
    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    content = ("def hello():\n    return 'world from old module'\n\n"
               "def helper():\n    return 42\n")
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "old_module.py").write_text(content)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add old_module")
    (tmp_path / "src" / "old_module.py").unlink()
    (tmp_path / "src" / "new_module.py").write_text(content + _pad("g"))
    f = tmp_path / ".scars" / "0037-moved.deadend.md"
    f.write_text(_reanchor_scar(id=37, path_anchors=["src/old_module.py"]))
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "move old_module to new_module + add scar")
    monkeypatch.chdir(tmp_path)

    assert main(["reanchor", "--apply", "--id", "37"]) == 0
    findings = lint_text(f.read_text())
    assert not any("no evidence" in fi.message for fi in findings)
    assert not any("unreachable" in fi.message for fi in findings)


def test_reanchor_partial_rot_finding_feeds_reanchor(tmp_path, monkeypatch, capsys):
    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    content = ("def hello():\n    return 'world from old module'\n\n"
               "def helper():\n    return 42\n")
    (tmp_path / "src" / "live").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "live" / "mod.py").write_text("x = 1\n")
    (tmp_path / "src" / "old_module.py").write_text(content)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add live/ + old_module")
    (tmp_path / "src" / "old_module.py").unlink()
    (tmp_path / "src" / "new_module.py").write_text(content + _pad("d"))
    f = tmp_path / ".scars" / "0026-partial.landmine.md"
    f.write_text(_reanchor_scar(id=26, path_anchors=["src/live/", "src/old_module.py"]))
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "move old_module, keep live/ + add scar")
    monkeypatch.chdir(tmp_path)

    assert main(["orphan"]) == 0
    out = capsys.readouterr().out
    assert "no orphan-detected scars" in out  # not an orphan — still firing on live/
    assert "1 partial-rot" in out

    assert main(["reanchor"]) == 0
    out2 = capsys.readouterr().out
    assert "#26" in out2
    assert "src/new_module.py" in out2


@symbols_extra
def test_reanchor_symbol_renamed_same_file(tmp_path, monkeypatch, capsys):
    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    body = ("def old_helper(items):\n"
           "    total = 0\n"
           "    for item in items:\n"
           "        if item > 0:\n"
           "            total += item\n"
           "    return total\n")
    (tmp_path / "src" / "pkg").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "pkg" / "mod.py").write_text(body)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add old_helper")
    sha = subprocess.run(["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
                         check=True, capture_output=True, text=True).stdout.strip()

    new_body = body.replace("old_helper", "new_helper")
    (tmp_path / "src" / "pkg" / "mod.py").write_text(new_body)
    f = tmp_path / ".scars" / "0027-symbol.deadend.md"
    scar_text = (
        "---\nid: 27\ntype: deadend\ntitle: symbol renamed in place\n"
        "severity: medium\nconfidence: 0.8\ncreated: 2026-06-10\n"
        'authors: ["claude-code"]\nanchors:\n'
        "  - path: src/pkg/mod.py\n  - symbol: old_helper\n"
        f"evidence:\n  - commit: {sha}\nstatus: active\n---\n\nBody.\n"
    )
    f.write_text(scar_text)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "rename old_helper to new_helper + add scar")
    monkeypatch.chdir(tmp_path)

    assert main(["reanchor"]) == 0
    out = capsys.readouterr().out
    assert "#27" in out
    assert "old_helper" in out
    assert "new_helper" in out
    assert "symbol" in out.lower()


@symbols_extra
def test_reanchor_symbol_relocated_to_new_file(tmp_path, monkeypatch, capsys):
    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    body = ("def old_helper(items):\n"
           "    total = 0\n"
           "    for item in items:\n"
           "        if item > 0:\n"
           "            total += item\n"
           "    return total\n")
    (tmp_path / "src" / "pkg").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "pkg" / "mod.py").write_text(body)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add old_helper")
    sha = subprocess.run(["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
                         check=True, capture_output=True, text=True).stdout.strip()

    (tmp_path / "src" / "pkg" / "mod.py").write_text("def unrelated():\n    pass\n")
    (tmp_path / "src" / "lib").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "lib" / "other.py").write_text(body.replace("old_helper", "new_helper"))
    f = tmp_path / ".scars" / "0028-symbol.deadend.md"
    scar_text = (
        "---\nid: 28\ntype: deadend\ntitle: symbol relocated\n"
        "severity: medium\nconfidence: 0.8\ncreated: 2026-06-10\n"
        'authors: ["claude-code"]\nanchors:\n'
        "  - path: src/pkg/mod.py\n  - symbol: old_helper\n"
        f"evidence:\n  - commit: {sha}\nstatus: active\n---\n\nBody.\n"
    )
    f.write_text(scar_text)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "relocate old_helper + add scar")
    monkeypatch.chdir(tmp_path)

    assert main(["reanchor"]) == 0
    out = capsys.readouterr().out
    assert "#28" in out
    assert "src/lib/other.py" in out
    assert "new_helper" in out


def test_reanchor_pattern_anchor_gets_last_matched_diagnostic(tmp_path, monkeypatch, capsys):
    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "mod.py").write_text("class OldClassName:\n    pass\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add OldClassName")
    (tmp_path / "src" / "mod.py").write_text("class Renamed:\n    pass\n")
    f = tmp_path / ".scars" / "0029-pattern.deadend.md"
    f.write_text(_reanchor_scar(id=29, pattern_anchors=["OldClassName"]))
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "rename class + add scar")
    monkeypatch.chdir(tmp_path)

    before = f.read_text()
    assert main(["reanchor"]) == 0
    out = capsys.readouterr().out
    assert "#29" in out
    assert "last matched at" in out.lower()
    assert f.read_text() == before  # diagnostic only, never applyable


def test_reanchor_pattern_anchor_redos_prone_skips_diagnostic(tmp_path, monkeypatch, capsys):
    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "mod.py").write_text("x = 1\n")
    _git(tmp_path, "add", "-A")
    # A distinctive nested-quantifier literal that cannot coincidentally
    # match the boilerplate .scars/README.md / template.md content
    # init_scars() writes (unlike a generic "(a+)+b", which DOES match any
    # bare "ab" substring in that prose and would keep the anchor "alive").
    (tmp_path / ".scars" / "0030-redos.deadend.md").write_text(
        _reanchor_scar(id=30, pattern_anchors=["(zqzqz+)+zqEND"]))
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add redos-prone pattern scar")
    monkeypatch.chdir(tmp_path)

    assert main(["reanchor"]) == 0
    out = capsys.readouterr().out
    assert "#30" in out
    assert "skipped" in out.lower()
    assert "redos" in out.lower() or "pathological" in out.lower()


def test_reanchor_degrades_cleanly_without_git(tmp_path, monkeypatch, capsys):
    init_scars(tmp_path)
    (tmp_path / ".scars" / "0031-x.deadend.md").write_text(
        _reanchor_scar(id=31, path_anchors=["src/x.py"]))
    monkeypatch.chdir(tmp_path)
    assert main(["reanchor"]) == 1
    out = capsys.readouterr().out
    assert "git unavailable" in out.lower()


def test_reanchor_degrades_cleanly_without_symbols_extra(tmp_path, monkeypatch, capsys):
    import scar.symbols as symbols_mod

    monkeypatch.setattr(symbols_mod, "symbols_available", lambda: False)
    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    content = ("def hello():\n    return 'world from old module'\n\n"
               "def helper():\n    return 42\n")
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "old_module.py").write_text(content)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add old_module")
    (tmp_path / "src" / "old_module.py").unlink()
    (tmp_path / "src" / "new_module.py").write_text(content + _pad("e"))
    f = tmp_path / ".scars" / "0032-moved.deadend.md"
    f.write_text(_reanchor_scar(id=32, path_anchors=["src/old_module.py"],
                                symbol_anchors=["whatever"]))
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "move old_module + add scar with symbol anchor")
    monkeypatch.chdir(tmp_path)

    assert main(["reanchor"]) == 0  # no crash without the extra
    out = capsys.readouterr().out
    assert "#32" in out  # path proposal unaffected
    assert "src/new_module.py" in out


def test_reanchor_json_output_matches_plain_facts(tmp_path, monkeypatch, capsys):
    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    content = ("def hello():\n    return 'world from old module'\n\n"
               "def helper():\n    return 42\n")
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "old_module.py").write_text(content)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add old_module")
    (tmp_path / "src" / "old_module.py").unlink()
    (tmp_path / "src" / "new_module.py").write_text(content + _pad("f"))
    f = tmp_path / ".scars" / "0033-moved.deadend.md"
    f.write_text(_reanchor_scar(id=33, path_anchors=["src/old_module.py"]))
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "move old_module + add scar")
    monkeypatch.chdir(tmp_path)

    assert main(["reanchor", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data["proposals"]) == 1
    p = data["proposals"][0]
    assert p["scar_id"] == 33
    assert p["anchor_kind"] == "path"
    assert p["dead_anchor"] == "src/old_module.py"
    assert p["proposed_anchor"] == "src/new_module.py"
    assert p["confidence"] == "high"


# ---------------------------------------------------------------------------
# scar gc (#115) — acts on machine state (state dir: markers, firing log),
# reports read-only on repo state (.scars/: candidates, fp-log.txt).
# ---------------------------------------------------------------------------

def _touch_marker(state_dir, name, *, age_days):
    import os
    import time

    state_dir.mkdir(parents=True, exist_ok=True)
    p = state_dir / name
    p.write_text("")
    mtime = time.time() - age_days * 86400
    os.utime(p, (mtime, mtime))
    return p


def test_gc_requires_scars_dir(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["gc"]) == 1
    assert "scar init" in capsys.readouterr().out


def test_gc_json_shape_empty_state(repo, capsys, monkeypatch):
    init_scars(repo)
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    assert main(["gc", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    from scar.hooks import fp_log_path
    from scar.store import ScarStore

    assert data == {
        "removed_markers": 0,
        "dropped_firings": 0,
        "dropped_candidate_rows": 0,
        "folded_firings": 0,
        "rollup_unreadable": 0,
        "log_busy": False,
        "dry_run": False,
        "candidates": [],
        "fp_log": {"present": False, "size": 0, "lines": 0,
                   "path": str(fp_log_path(ScarStore.discover(repo))),
                   "legacy": None},
    }


def test_gc_removes_old_markers_and_reports_count(repo, capsys, monkeypatch):
    init_scars(repo)
    state = repo / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    old = _touch_marker(state, "drafted-old", age_days=10)
    fresh = _touch_marker(state, "drafted-fresh", age_days=1)

    assert main(["gc", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["removed_markers"] == 1
    assert not old.exists()
    assert fresh.exists()


def test_gc_respects_days_flag(repo, capsys, monkeypatch):
    init_scars(repo)
    state = repo / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    marker = _touch_marker(state, "drafted-3d", age_days=3)

    assert main(["gc", "--days", "1", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["removed_markers"] == 1
    assert not marker.exists()


def test_gc_dry_run_marks_true_and_removes_nothing(repo, capsys, monkeypatch):
    init_scars(repo)
    state = repo / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    old = _touch_marker(state, "drafted-old", age_days=10)
    _write_firing_log(state, [{"ts": "t", "repo": "r", "target": "x",
                               "scar_ids": [], "count": 0} for _ in range(20)])

    assert main(["gc", "--max-firings", "5", "--dry-run", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["dry_run"] is True
    assert data["removed_markers"] == 1
    assert data["dropped_firings"] == 15
    assert old.exists()  # dry-run: nothing actually deleted
    lines = (state / "firing-log.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 20  # dry-run: log untouched


def test_gc_truncates_firing_log_respects_max_firings_flag(repo, capsys, monkeypatch):
    init_scars(repo)
    state = repo / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    _write_firing_log(state, [{"ts": "t", "repo": "r", "target": "x",
                               "scar_ids": [], "count": 0} for _ in range(30)])

    assert main(["gc", "--max-firings", "10", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["dropped_firings"] == 20
    lines = (state / "firing-log.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[0])["kind"] == "rollup"  # the trimmed counts (#544)
    assert len(lines[1:]) == 10


def _state_fp_log(repo):
    from scar.hooks import fp_log_path
    from scar.store import ScarStore

    path = fp_log_path(ScarStore.discover(repo))
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def test_gc_json_reports_candidate_ages_and_fp_log(repo, capsys, monkeypatch):
    init_scars(repo)
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    cand = repo / ".scars" / "candidates"
    (cand / "a.md").write_text(CANDIDATE)
    fp_log = _state_fp_log(repo)
    fp_log.write_text("2026-06-10 false trigger\n")

    assert main(["gc", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["candidates"] == [{"name": "a.md", "age_days": 0.0, "amendment": False}]
    assert data["fp_log"] == {"present": True, "size": fp_log.stat().st_size, "lines": 1,
                              "path": str(fp_log), "legacy": None}
    assert fp_log.exists()  # gc reports on the fp-log, never prunes it


def test_gc_json_reports_legacy_in_repo_fp_log(repo, capsys, monkeypatch):
    """#341 fallback window: the old in-repo file is reported, not moved."""
    init_scars(repo)
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    old = repo / ".scars" / "candidates" / "fp-log.txt"
    old.write_text("2026-06-10 false trigger\n2026-06-11 again\n")

    assert main(["gc", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["fp_log"]["present"] is False
    assert data["fp_log"]["legacy"] == {"path": str(old), "lines": 2}
    assert old.exists()


def test_gc_plain_output_reports_removals_nudge_and_fp_log_note(repo, capsys, monkeypatch):
    init_scars(repo)
    state = repo / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    _touch_marker(state, "drafted-old", age_days=10)
    cand = repo / ".scars" / "candidates"
    (cand / "a.md").write_text(CANDIDATE)
    fp_log = _state_fp_log(repo)
    fp_log.write_text("2026-06-10 false trigger\n")

    assert main(["gc"]) == 0
    out = capsys.readouterr().out
    assert "1" in out  # removed marker count
    assert "a.md" in out
    assert "scar promote" in out
    assert "drafter-precision" in out
    assert "not auto-cleaned" in out
    assert "fp-log: 1 line(s)" in out
    assert str(fp_log) in out
    assert "mv " not in out  # no legacy file, no move hint


def test_gc_plain_output_prints_path_when_fp_log_absent(repo, capsys, monkeypatch):
    init_scars(repo)
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    from scar.hooks import fp_log_path
    from scar.store import ScarStore

    assert main(["gc"]) == 0
    out = capsys.readouterr().out
    assert "not present" in out
    assert str(fp_log_path(ScarStore.discover(repo))) in out


def test_gc_plain_output_prints_legacy_move_hint(repo, capsys, monkeypatch):
    import shlex

    init_scars(repo)
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    old = repo / ".scars" / "candidates" / "fp-log.txt"
    old.write_text("2026-06-10 false trigger\n")
    from scar.hooks import fp_log_path
    from scar.store import ScarStore
    new = fp_log_path(ScarStore.discover(repo))

    assert main(["gc"]) == 0
    out = capsys.readouterr().out
    hint = [ln for ln in out.splitlines() if "mv " in ln]
    assert len(hint) == 1
    assert f"mv {shlex.quote(str(old))} {shlex.quote(str(new))}" in hint[0]
    assert old.exists()  # reported, never moved


def test_gc_rich_output_carries_fp_log_path_and_legacy_hint(repo, capsys, monkeypatch):
    init_scars(repo)
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _force_tty(monkeypatch)
    (repo / ".scars" / "candidates" / "fp-log.txt").write_text("2026-06-10 x\n")

    assert main(["gc"]) == 0
    out = capsys.readouterr().out
    assert "fp-log" in out and "not present" in out
    assert "mv " in out


def test_gc_dry_run_plain_output_marks_would_not_did(repo, capsys, monkeypatch):
    init_scars(repo)
    state = repo / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    _touch_marker(state, "drafted-old", age_days=10)

    assert main(["gc", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "would" in out.lower()


def test_gc_scars_dir_never_touched(repo, capsys, monkeypatch):
    """Structural guarantee at the CLI boundary, mirroring test_gc.py's
    hash-before/after: running `scar gc` end to end must not change any
    byte in .scars/."""
    import hashlib

    init_scars(repo)
    state = repo / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    _touch_marker(state, "drafted-old", age_days=10)
    cand = repo / ".scars" / "candidates"
    (cand / "a.md").write_text(CANDIDATE)
    (cand / "fp-log.txt").write_text("2026-06-10 false trigger\n")

    def _hash_dir(path):
        out = {}
        for f in sorted(path.rglob("*")):
            if f.is_file():
                out[str(f.relative_to(path))] = hashlib.sha256(f.read_bytes()).hexdigest()
        return out

    before = _hash_dir(repo / ".scars")
    assert main(["gc"]) == 0
    after = _hash_dir(repo / ".scars")
    assert before == after


# ---------------------------------------------------------------------------
# #154: rich tty branches for promote / harvest / agent doctor / init.
# Plain non-tty byte-identity is locked by the tests above; these assert the
# rich renderer runs and carries rich-only framing (panel titles) + content.
# ---------------------------------------------------------------------------


def test_init_tty_renders_rich_panel(repo, capsys, monkeypatch):
    _force_tty(monkeypatch)
    assert main(["init"]) == 0
    out = capsys.readouterr().out
    assert "scar init" in out          # panel title — absent from plain output
    assert "candidates" in out


def test_promote_tty_renders_rich_result(repo, capsys, monkeypatch):
    init_scars(repo)
    (repo / ".scars" / "candidates" / "x.md").write_text(CANDIDATE)
    _force_tty(monkeypatch)
    assert main(["promote", "x.md"]) == 0
    out = capsys.readouterr().out
    assert "scar promote" in out       # rich-only framing
    assert "promoted" in out


def test_harvest_tty_renders_rich_header(repo, capsys, monkeypatch):
    (repo / "f.txt").write_text("x")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=T",
                    "commit", "-qm", "init"], cwd=repo, check=True)
    _force_tty(monkeypatch)
    assert main(["harvest"]) == 0
    out = capsys.readouterr().out
    assert "scar harvest" in out       # rich-only framing
    assert "curation required" in out


def test_agent_doctor_tty_renders_rich(repo, capsys, monkeypatch):
    _force_tty(monkeypatch)
    assert main(["agent", "doctor"]) == 0
    out = capsys.readouterr().out
    assert "scar agent doctor" in out  # rich-only framing
    assert "AGENTS.md" in out


# ---------------------------------------------------------------------------
# #156 part 2: a zero-match pattern anchor stays ROT (never silently "armed"),
# and the report steers reintroduction guards toward violation:.
# ---------------------------------------------------------------------------

REINTRO_SCAR = """\
---
id: 8
type: deadend
title: never reintroduce the flux capacitor
severity: medium
confidence: 0.9
created: 2026-07-04
authors: [t]
anchors:
  - path: src/live/
  - pattern: "flux_capacitor_v2"
evidence:
  - issue: 156
status: active
---
Abandoned approach; the pattern guards against reintroduction.
"""


def test_lint_dead_pattern_stays_rot_and_hints_violation(tmp_path, monkeypatch, capsys):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    init_scars(tmp_path)
    (tmp_path / "src" / "live").mkdir(parents=True)
    (tmp_path / "src" / "live" / "mod.py").write_text("x = 1\n")
    (tmp_path / ".scars" / "0008-reintro.deadend.md").write_text(REINTRO_SCAR)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    assert main(["lint"]) == 0
    out = capsys.readouterr().out
    assert "partial rot" in out or "partial-rot" in out  # still rot, never "armed"
    assert "flux_capacitor_v2" in out                    # the dead pattern is named
    assert "violation:" in out                           # migration hint present


# --- inject --command (#175) ---

COMMAND_SCAR_175 = """\
---
id: 3
type: deadend
title: Bare uv sync strips extras
severity: high
confidence: 0.9
created: 2026-07-30
authors: ["kib"]
anchors:
  - command: "uv sync(?!.* --all-extras)"
evidence:
  - issue: 175
status: active
---

Always run uv sync --all-extras.
"""


def test_inject_command_emits_context_for_matching_command(tmp_path, monkeypatch, capsys):
    init_scars(tmp_path)
    (tmp_path / ".scars" / "0003-uv-sync.deadend.md").write_text(COMMAND_SCAR_175)
    monkeypatch.chdir(tmp_path)
    assert main(["inject", "--command", "uv sync"]) == 0
    out = capsys.readouterr().out
    assert "extras" in out


def test_inject_command_silent_on_innocent_command(tmp_path, monkeypatch, capsys):
    init_scars(tmp_path)
    (tmp_path / ".scars" / "0003-uv-sync.deadend.md").write_text(COMMAND_SCAR_175)
    monkeypatch.chdir(tmp_path)
    assert main(["inject", "--command", "uv sync --all-extras"]) == 0
    assert capsys.readouterr().out.strip() == ""


# --- scar brief --compact (#176) ---

BRIEF_PATH_SCAR = """\
---
id: 1
type: fence
title: Sleep is 7s for vendor window
severity: critical
confidence: 0.9
created: 2026-07-30
authors: ["kib"]
anchors:
  - path: payments/
evidence:
  - issue: 176
status: active
---

Do not lower the sleep below 7s; the vendor rate limiter has an
undocumented 6-second window.
"""

BRIEF_COMMAND_SCAR = """\
---
id: 2
type: deadend
title: Bare uv sync strips extras
severity: high
confidence: 0.9
created: 2026-07-30
authors: ["kib"]
anchors:
  - command: "uv sync(?!.* --all-extras)"
evidence:
  - issue: 176
status: active
---

Always run uv sync --all-extras; bare uv sync strips extras.
"""

BRIEF_LOW_SCAR = """\
---
id: 3
type: landmine
title: CSV export depends on SELECT column order
severity: low
confidence: 0.9
created: 2026-07-30
authors: ["kib"]
anchors:
  - path: reports/
evidence:
  - issue: 176
status: active
---

Reordering the SELECT corrupts the reconciliation pipeline.
"""


def _brief_repo(tmp_path):
    init_scars(tmp_path)
    (tmp_path / ".scars" / "0001-vendor.fence.md").write_text(BRIEF_PATH_SCAR)
    (tmp_path / ".scars" / "0002-uv-sync.deadend.md").write_text(BRIEF_COMMAND_SCAR)
    (tmp_path / ".scars" / "0003-csv.landmine.md").write_text(BRIEF_LOW_SCAR)
    return tmp_path


def test_brief_lists_scars_ordered_by_severity(tmp_path, monkeypatch, capsys):
    _brief_repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(["brief", "--compact"]) == 0
    out = capsys.readouterr().out
    assert out.index("Sleep is 7s") < out.index("uv sync")
    assert out.index("uv sync") < out.index("CSV export")
    assert "vendor rate limiter" in out          # one actionable rule from body
    assert "\x1b" not in out                     # scar #8: plain, never rich
    assert "---" not in out                      # no YAML leakage


def test_brief_paths_filter_keeps_overlapping_and_command_scars(tmp_path, monkeypatch, capsys):
    _brief_repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(["brief", "--compact", "--paths", "payments/retry.py"]) == 0
    out = capsys.readouterr().out
    assert "Sleep is 7s" in out
    assert "CSV export" not in out       # reports/ does not overlap
    assert "uv sync" in out              # command scars always ride along


def test_brief_max_chars_caps_and_reports_omissions(tmp_path, monkeypatch, capsys):
    _brief_repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(["brief", "--compact", "--max-chars", "220"]) == 0
    out = capsys.readouterr().out
    assert len(out) <= 320               # budget + the omission trailer
    assert "more scar(s) omitted" in out # no silent caps


def test_brief_excludes_candidates_and_archived(tmp_path, monkeypatch, capsys):
    _brief_repo(tmp_path)
    (tmp_path / ".scars" / "candidates" / "draft.md").write_text(
        BRIEF_LOW_SCAR.replace("status: active", "status: candidate"))
    monkeypatch.chdir(tmp_path)
    main(["brief", "--compact"])
    out = capsys.readouterr().out
    assert out.count("CSV export") == 1  # the active one only


def test_brief_outside_scar_repo_fails_cleanly(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["brief", "--compact"]) == 1


# --- set_defaults dispatch (#180): the args.command collision class is dead ---

def test_every_subcommand_dispatches_via_func():
    from scar.cli import build_parser
    for name, sp in _subparsers_choices(build_parser()).items():
        assert callable(sp.get_default("func")), f"{name} has no func default"


# --- author drift across the store + promote case warning (#182) ---

def test_lint_cli_warns_on_author_case_drift_across_store(tmp_path, monkeypatch, capsys):
    init_scars(tmp_path)
    scar_a = CANDIDATE.replace("status: candidate", "status: active").replace(
        'authors: ["claude-code"]', 'authors: ["kibukx"]')
    scar_b = CANDIDATE.replace("status: candidate", "status: active").replace(
        'authors: ["claude-code"]', 'authors: ["Kibukx"]').replace(
        "title: Tried X, failed", "title: Tried Y, failed")
    (tmp_path / ".scars" / "0001-a.deadend.md").write_text("---\nid: 1\n" + scar_a.split("---\n", 2)[1] + "---\n\nbody\n")
    (tmp_path / ".scars" / "0002-b.deadend.md").write_text("---\nid: 2\n" + scar_b.split("---\n", 2)[1] + "---\n\nbody\n")
    monkeypatch.chdir(tmp_path)
    assert main(["lint"]) == 0
    out = capsys.readouterr().out
    assert "kibukx" in out and "Kibukx" in out
    assert "case" in out.lower()


def test_promote_warns_when_explicit_reviewer_differs_from_git_only_by_case(repo, capsys):
    init_scars(repo)
    subprocess.run(["git", "config", "user.name", "kibukx"], cwd=repo, check=True)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    assert main(["promote", "tried-x", "--reviewer", "Kibukx"]) == 0
    out = capsys.readouterr().out
    assert "case" in out.lower() and "git" in out.lower()


# --- over-broad path anchor warning (#189) ---

BROAD_SCAR = """\
---
id: 1
type: fence
title: guards all of apps
severity: medium
confidence: 0.8
created: 2026-08-01
authors: ["kib"]
anchors:
  - path: apps/
evidence:
  - issue: 189
status: active
---

body
"""


def _tracked_repo(repo):
    init_scars(repo)
    for i in range(15):
        d = repo / "apps" / f"svc{i}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "main.py").write_text("x = 1\n")
    for i in range(5):
        (repo / f"tool{i}.py").write_text("y = 2\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-qm", "seed"], cwd=repo, check=True)
    return repo


def test_lint_warns_on_over_broad_path_anchor(repo, capsys):
    _tracked_repo(repo)
    (repo / ".scars" / "0001-broad.fence.md").write_text(BROAD_SCAR)
    assert main(["lint"]) == 0
    out = capsys.readouterr().out
    assert "path anchor 'apps/' matches" in out
    assert "% of tracked files" in out
    assert "narrow" in out


def test_lint_silent_on_narrow_path_anchor(repo, capsys):
    _tracked_repo(repo)
    (repo / ".scars" / "0001-narrow.fence.md").write_text(
        BROAD_SCAR.replace("path: apps/", "path: apps/svc0/main.py"))
    assert main(["lint"]) == 0
    out = capsys.readouterr().out
    assert "%" not in out


def test_breadth_warning_skipped_in_tiny_repos(repo, capsys):
    # Below the 20-tracked-file floor, coverage share is quantization noise —
    # a 4-file repo's single-file anchor is already 25%.
    init_scars(repo)
    (repo / "src").mkdir()
    (repo / "src" / "a.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-qm", "seed"], cwd=repo, check=True)
    (repo / ".scars" / "0001-broad.fence.md").write_text(
        BROAD_SCAR.replace("path: apps/", "path: src/"))
    assert main(["lint"]) == 0
    assert "% of tracked files" not in capsys.readouterr().out


def test_stats_reports_retrieval_miss_when_violation_has_no_prior_firing(
        repo, capsys, monkeypatch):
    """A violation on a target where the scar never previously fired is a
    RETRIEVAL miss — the scar existed and the hazard was hit, but the scar was
    never surfaced for that file. Distinct from an enforcement failure, where
    the scar WAS shown and ignored."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1},
        {"ts": "2026-06-12T08:00:00", "repo": str(repo), "target": "src/b.py",
         "violation_ids": [1]},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["retrieval_misses"] == 1


def test_stats_violation_after_firing_on_same_target_is_not_a_retrieval_miss(
        repo, capsys, monkeypatch):
    """The scar fired on this target before the violation, so it WAS
    retrieved — the failure is enforcement, not retrieval. Counting it as a
    retrieval miss would double-blame a single failure."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1},
        {"ts": "2026-06-12T08:00:00", "repo": str(repo), "target": "src/a.py",
         "violation_ids": [1]},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["retrieval_misses"] == 0


def test_stats_counts_demotions_as_a_separate_stage(repo, capsys, monkeypatch):
    """demoted_ids is a THIRD stage: the scar matched but rendered as a
    one-liner rather than a full body. It is neither a firing nor a violation
    and must never be summed with either."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1, "demoted_ids": [2]},
        {"ts": "2026-06-11T10:00:00", "repo": str(repo), "target": "src/b.py",
         "scar_ids": [1], "count": 1, "demoted_ids": [2, 3]},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["demotions"] == 3
    assert data["total_firings"] == 2


def test_stats_splits_demotions_by_reason_and_never_guesses_a_missing_one(
        repo, capsys, monkeypatch):
    """#284: a path-only demotion (the anchor proved the file was in scope,
    nothing in the edit matched) and a cooldown demotion (content matched,
    suppressed only to avoid repeating) are opposite evidence and must not
    report as one blended number. A row that predates `demotion_reasons`
    counts as UNKNOWN reason — never as path-only, which is the flattering
    reading for a precision metric (#266 convention)."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1, "demoted_ids": [2, 3],
         "demotion_reasons": {"2": "path-only", "3": "cooldown"}},
        {"ts": "2026-06-11T10:00:00", "repo": str(repo), "target": "src/b.py",
         "scar_ids": [1], "count": 1, "demoted_ids": [2],
         "demotion_reasons": {"2": "cooldown"}},
        # predates the field: reason must read as unknown
        {"ts": "2026-06-12T10:00:00", "repo": str(repo), "target": "src/c.py",
         "scar_ids": [1], "count": 1, "demoted_ids": [4, 5]},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["demotions"] == 5
    assert data["demotions_path_only"] == 1
    assert data["demotions_cooldown"] == 2
    assert data["demotions_reason_unknown"] == 2


def test_stats_reports_cofires_per_edit_from_the_census(repo, capsys, monkeypatch):
    """#286: `count` is capped at top_k, so co-fires per edit were never
    recoverable from the log. `matched.total` is the real number. The unit
    here is FIRING ROWS (one edit on one file), not scar-firings, and a row
    that predates the field is unknown, never a 1."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1, 2, 3], "count": 3, "anchor_kind": "edit",
         "matched": {"total": 5, "content": 1, "path_only": 4}},
        {"ts": "2026-06-11T10:00:00", "repo": str(repo), "target": "src/b.py",
         "scar_ids": [1], "count": 1, "anchor_kind": "edit",
         "matched": {"total": 1, "content": 1, "path_only": 0}},
        # predates the field
        {"ts": "2026-06-12T10:00:00", "repo": str(repo), "target": "src/c.py",
         "scar_ids": [1, 2], "count": 2, "anchor_kind": "edit"},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["census_known"] == 2
    assert data["census_unknown"] == 1
    assert data["cofires_per_edit"] == 3.0          # (5 + 1) / 2
    assert data["edits_multi_fire"] == 1            # only the 5
    assert data["path_only_ratio"] == pytest.approx(4 / 6)


def test_stats_cofire_fields_are_null_not_zero_with_no_census(repo, capsys, monkeypatch):
    """No row carries a census: the ratios are REFUSED (null), not 0. A zero
    would read as 'no co-fires' and 'no path-only noise', both flattering."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1, "anchor_kind": "edit"},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["census_known"] == 0
    assert data["census_unknown"] == 1
    assert data["cofires_per_edit"] is None
    assert data["path_only_ratio"] is None
    assert data["edits_multi_fire"] == 0


def test_stats_plain_output_renders_cofires_and_labels_the_proxy(repo, capsys, monkeypatch):
    """The path-only share is a PROXY for the false-anchor rate and must say
    so on the line it renders on, never as the rate. Rows without a census
    are named, not absorbed."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1, 2, 3], "count": 3, "anchor_kind": "edit",
         "matched": {"total": 5, "content": 1, "path_only": 4}},
        {"ts": "2026-06-12T10:00:00", "repo": str(repo), "target": "src/c.py",
         "scar_ids": [1], "count": 1, "anchor_kind": "edit"},
    ])
    assert main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "co-fires: 5.0 per edit" in out
    assert "1 edit(s) with 2+" in out
    assert "path-only share 80.0%" in out
    assert "proxy" in out
    assert "1 row(s) without a census" in out


def test_stats_plain_output_splits_demotions_by_reason(repo, capsys, monkeypatch):
    """The split must reach the plain renderer, and rows the log could not
    place must be named as such rather than silently absorbed."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1, "demoted_ids": [2, 3],
         "demotion_reasons": {"2": "path-only", "3": "cooldown"}},
        {"ts": "2026-06-12T10:00:00", "repo": str(repo), "target": "src/c.py",
         "scar_ids": [1], "count": 1, "demoted_ids": [4]},
    ])
    assert main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "1 path-only" in out
    assert "1 cooldown" in out
    assert "1 of unknown reason" in out


def test_stats_plain_output_labels_retrieval_as_a_floor_not_a_rate(
        repo, capsys, monkeypatch):
    """The retrieval number MUST be published as a lower bound. Misses on
    scars carrying no violation: pattern are invisible in this log, so
    rendering it as a rate would overstate coverage — the exact error this
    split exists to correct."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1, "demoted_ids": [2]},
        {"ts": "2026-06-12T08:00:00", "repo": str(repo), "target": "src/b.py",
         "violation_ids": [1]},
    ])
    assert main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "retrieval" in out
    assert "lower bound" in out.lower()
    assert "demot" in out.lower()


def _git_repo_with_alternation_branch_rot(tmp_path):
    """Real git repo whose scar carries a pattern anchor with one live and one
    dead top-level branch — the anchor as a whole still matches (#213)."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    init_scars(tmp_path)
    (tmp_path / "src").mkdir(parents=True)
    (tmp_path / "src" / "mod.py").write_text("import shutil\n")
    (tmp_path / ".scars" / "0007-alt.landmine.md").write_text(
        "---\n"
        "id: 7\n"
        "type: landmine\n"
        "title: alternation branch rot\n"
        "severity: medium\n"
        "confidence: 0.8\n"
        "created: 2026-08-27\n"
        'authors: ["t"]\n'
        "anchors:\n"
        "  - path: src/\n"
        '  - pattern: "shutil|neverappearsanywhere"\n'
        "evidence:\n"
        "  - note: test\n"
        "status: active\n"
        "---\n\n"
        "Body.\n"
    )
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)


def test_lint_names_the_dead_alternation_branch(tmp_path, monkeypatch, capsys):
    """The dead branch must be NAMED in the output. A finding that reports
    'dead anchor(s) ()' with an empty list tells the reader nothing."""
    _git_repo_with_alternation_branch_rot(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(["lint"]) == 0
    out = capsys.readouterr().out
    assert "#7" in out
    assert "neverappearsanywhere" in out   # the dead branch is named
    assert "partial" in out.lower()


def _git_repo_with_revived_archived_scar(tmp_path):
    """Archived scar whose revives_if predicate matches the tree again."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    init_scars(tmp_path)
    (tmp_path / "src").mkdir(parents=True)
    (tmp_path / "src" / "cli.py").write_text("dispatch(args.command)\n")
    (tmp_path / ".scars" / "0007-arch.deadend.md").write_text(
        "---\nid: 7\ntype: deadend\ntitle: archived dispatch trap\n"
        "severity: medium\nconfidence: 0.8\ncreated: 2026-08-28\n"
        'authors: ["t"]\nanchors:\n  - path: src/\n'
        'evidence:\n  - note: t\nrevives_if: "args.command"\n'
        "status: archived\n---\n\nBody.\n")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)


def test_lint_reports_a_revived_archived_scar(tmp_path, monkeypatch, capsys):
    """The precondition returned — surface it for human re-promotion. Advisory
    only: lint must still exit 0 and the scar must stay archived."""
    _git_repo_with_revived_archived_scar(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(["lint"]) == 0
    out = capsys.readouterr().out
    assert "#7" in out
    assert "revives" in out.lower()
    text = (tmp_path / ".scars" / "0007-arch.deadend.md").read_text()
    assert "status: archived" in text   # never auto-rearmed


def test_stats_rich_output_reports_all_three_stages(repo, capsys, monkeypatch):
    """#214 added enforcement/retrieval/demotions to the PLAIN renderer only,
    so the default interactive output showed none of it (#225). Drive the Rich
    path explicitly — piping to a non-tty silently takes the plain branch and
    hides the regression."""
    from scar import output as out
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    monkeypatch.setattr(out, "is_tty", lambda: True)
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1, "demoted_ids": [2]},
        {"ts": "2026-06-12T08:00:00", "repo": str(repo), "target": "src/b.py",
         "violation_ids": [1]},
    ])
    assert main(["stats"]) == 0
    # Rich hard-wraps at the console width, so a two-word phrase can be split
    # across lines. Collapse whitespace: the assertion is about content, not
    # line breaking (scar #8).
    text = " ".join(capsys.readouterr().out.lower().split())
    assert "enforcement" in text
    assert "retrieval" in text
    assert "lower bound" in text
    assert "demot" in text


def test_stats_all_repos_json_carries_the_stage_block(repo, capsys, monkeypatch):
    """--all-repos is the only surface that can answer 'what is the retrieval
    floor across everything this instrument has seen', and it omitted the
    stage fields entirely (#227)."""
    init_scars(repo)
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": "/other/repo", "target": "src/a.py",
         "scar_ids": [1], "count": 1, "demoted_ids": [2]},
        {"ts": "2026-06-12T08:00:00", "repo": "/other/repo", "target": "src/b.py",
         "violation_ids": [1]},
    ])
    assert main(["stats", "--all-repos", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    g = [x for x in data["repos"] if x["repo"] == "/other/repo"][0]
    assert g["retrieval_misses"] == 1
    assert g["demotions"] == 1


def test_stats_flags_a_disconnected_instrument(repo, capsys, monkeypatch):
    """#237: posttool logging while precheck logs nothing is definitionally
    impossible in a healthy install — a scar cannot be violated without
    having been matchable. #236 produced exactly this for a month while
    `scar stats` reported confident numbers."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-12T08:00:00", "repo": str(repo), "target": "src/b.py",
         "violation_ids": [1]},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["instrument_disconnected"] is True


def test_stats_suppresses_retrieval_when_the_instrument_is_disconnected(
        repo, capsys, monkeypatch):
    """The retrieval number is REFUSED, not reported, when it would be an
    artifact of a broken install. Same discipline as injection_rate (#235):
    a number the data cannot support is worse than no number, because it
    gets published."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-12T08:00:00", "repo": str(repo), "target": "src/b.py",
         "violation_ids": [1]},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["retrieval_misses"] is None


def test_stats_does_not_flag_a_healthy_install(repo, capsys, monkeypatch):
    """A precheck record present alongside the violation means the instrument
    is connected — the violation is a real enforcement signal, and retrieval
    must still be reported."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1},
        {"ts": "2026-06-12T08:00:00", "repo": str(repo), "target": "src/b.py",
         "violation_ids": [1]},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["instrument_disconnected"] is False
    assert data["retrieval_misses"] == 1


def test_stats_empty_log_is_not_reported_as_disconnected(repo, capsys, monkeypatch):
    """No records is no evidence, in either direction. The flag reports an
    OBSERVED impossibility, never a health certificate."""
    init_scars(repo)
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["instrument_disconnected"] is False
    assert data["last_fired_age_days"] is None


def test_stats_plain_output_warns_loudly_when_disconnected(
        repo, capsys, monkeypatch):
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-12T08:00:00", "repo": str(repo), "target": "src/b.py",
         "violation_ids": [1]},
    ])
    assert main(["stats"]) == 0
    out = capsys.readouterr().out.lower()
    assert "precheck" in out
    assert "scar hook install" in out
    assert "suppressed" in out


def test_stats_reports_the_age_of_the_newest_firing(repo, capsys, monkeypatch):
    """#237: the age of the newest firing is a signal, not a metric. It is
    REPORTED, never thresholded — a 'stale' cutoff would be an unvalidated
    fitted parameter of exactly the kind #54/#95 rejected."""
    import datetime as _dt
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    old = (_dt.datetime.now() - _dt.timedelta(days=30)).isoformat(timespec="seconds")
    _write_firing_log(repo / "state", [
        {"ts": old, "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["last_fired_age_days"] == 30


def test_stats_survives_a_corrupt_timestamp_when_ageing(repo, capsys, monkeypatch):
    """scar 0012: firing-log readers need blanket guards. A garbage ts must
    not raise out of stats."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "not-a-timestamp", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["last_fired_age_days"] is None


def test_last_fired_ignores_records_where_nothing_fired(repo, capsys, monkeypatch):
    """`last_fired` must mean what it says. It used to take the timestamp of
    ANY record, including posttool violation records and zero-hit precheck
    passes — so a repo with zero firings still reported a "last fired" date,
    and #237's age line read "newest firing: 76 days" against 0 firing(s)."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-11T08:00:00", "repo": str(repo), "target": "src/b.py",
         "scar_ids": [], "count": 0},
        {"ts": "2026-06-12T08:00:00", "repo": str(repo), "target": "src/b.py",
         "violation_ids": [1]},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["total_firings"] == 0
    assert data["last_fired"] is None
    assert data["last_fired_age_days"] is None


def test_every_stats_surface_exposes_the_same_health_keys(repo, capsys, monkeypatch):
    """Parity guard, mirroring the stage-key one. Health is a separate block
    from the measurement stages — it says whether the stages can be believed
    at all — but it reaches every surface under the same discipline."""
    from scar.cli import HEALTH_KEYS
    init_scars(repo)
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1},
    ])
    assert main(["stats", "--json"]) == 0
    single = json.loads(capsys.readouterr().out)
    assert HEALTH_KEYS <= single.keys(), HEALTH_KEYS - single.keys()

    assert main(["stats", "--all-repos", "--json"]) == 0
    allrepos = json.loads(capsys.readouterr().out)
    for g in allrepos["repos"]:
        assert HEALTH_KEYS <= g.keys(), (g["repo"], HEALTH_KEYS - g.keys())


def test_all_repos_flags_only_the_disconnected_repo(repo, capsys, monkeypatch):
    """Per-repo health: one broken install must not tar a healthy repo in the
    same machine-global log."""
    init_scars(repo)
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1},
        {"ts": "2026-06-11T10:00:00", "repo": "/elsewhere/broken",
         "target": "src/b.py", "violation_ids": [1]},
    ])
    assert main(["stats", "--all-repos", "--json"]) == 0
    groups = {g["repo"]: g for g in json.loads(capsys.readouterr().out)["repos"]}
    assert groups[str(repo)]["instrument_disconnected"] is False
    assert groups["/elsewhere/broken"]["instrument_disconnected"] is True


def test_every_stats_surface_exposes_the_same_stage_keys(repo, capsys, monkeypatch):
    """Parity guard (#227). The stage block has now been forgotten on two
    separate surfaces (#225, #227); this fails the next time a surface is
    added or a stage is introduced without reaching all of them."""
    from scar.cli import STAGE_KEYS
    init_scars(repo)
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1, "demoted_ids": [2]},
    ])
    assert main(["stats", "--json"]) == 0
    single = json.loads(capsys.readouterr().out)
    assert STAGE_KEYS <= single.keys(), STAGE_KEYS - single.keys()

    assert main(["stats", "--all-repos", "--json"]) == 0
    allrepos = json.loads(capsys.readouterr().out)
    for g in allrepos["repos"]:
        assert STAGE_KEYS <= g.keys(), (g["repo"], STAGE_KEYS - g.keys())


def test_stats_json_field_order_is_deterministic_across_hash_seeds(repo):
    """`scar stats --json` (default, --all-repos, and --repo) must produce
    byte-identical output across different PYTHONHASHSEED values (#552)."""
    import os
    import subprocess
    import sys

    from scar.cli import HEALTH_KEYS, STAGE_KEYS

    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    state_dir = repo / "state"
    _write_firing_log(state_dir, [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1, "demoted_ids": [2], "anchor_kind": "edit"},
    ])

    def run_stats(seed: str, *extra_args: str) -> bytes:
        env = {
            **os.environ,
            "PYTHONHASHSEED": seed,
            "SCAR_STATE_DIR": str(state_dir),
            "TZ": "UTC",
        }
        proc = subprocess.run(
            [sys.executable, "-m", "scar.cli", "stats", *extra_args, "--json"],
            cwd=repo,
            env=env,
            capture_output=True,
            check=True,
        )
        return proc.stdout

    expected_order = [*STAGE_KEYS, *HEALTH_KEYS]
    for extra in ((), ("--all-repos",), ("--repo", str(repo))):
        out_seed_1 = run_stats("1", *extra)
        out_seed_2 = run_stats("2", *extra)
        assert out_seed_1 == out_seed_2
        parsed = json.loads(out_seed_1.decode("utf-8"))
        block = parsed["repos"][0] if extra == ("--all-repos",) else parsed
        present = [k for k in block if k in (STAGE_KEYS | HEALTH_KEYS)]
        assert present == expected_order


def test_stats_reports_injection_rate_when_zero_hit_records_exist(
        repo, capsys, monkeypatch):
    """With zero-hit passes logged, 'edits the hook saw' becomes a real
    denominator and a rate is defensible (#217)."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1, "anchor_kind": "edit"},
        {"ts": "2026-06-10T10:00:01", "repo": str(repo), "target": "src/b.py",
         "scar_ids": [], "count": 0, "anchor_kind": "edit"},
        {"ts": "2026-06-10T10:00:02", "repo": str(repo), "target": "src/c.py",
         "scar_ids": [], "count": 0, "anchor_kind": "edit"},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["edits_observed"] == 3
    assert data["injection_rate"] == round(1 / 3, 3)


def test_stats_injection_rate_is_null_without_zero_hit_records(
        repo, capsys, monkeypatch):
    """Without zero-hit logging the log only contains edits that DID match, so
    a rate computed from it would be 100% by construction. Report null, not a
    flattering number."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["injection_rate"] is None


# --- #250: duplicate Codex hook channels -----------------------------------
# Scar can be wired into Codex through BOTH ~/.codex/hooks.json (#247) and the
# plugin's hooks/hooks.json (#244). Both fire on one apply_patch, producing two
# firing-log rows that share an edit_id — every Codex firing counted twice.


def _firing_log(tmp_path, rows):
    import json as _json
    p = tmp_path / "firing-log.jsonl"
    p.write_text("\n".join(_json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return p


def _row(**kw):
    base = {"ts": "2026-08-28T14:27:59", "repo": "/r", "target": "/r/src/a.py",
            "scar_ids": [1], "count": 1, "runtime": "codex",
            "edit_id": "exec-abc"}
    base.update(kw)
    return base


def test_firing_log_collapses_rows_from_two_hook_channels(tmp_path):
    """Two live channels write byte-identical rows for one tool call."""
    from scar.cli import _read_firing_log

    log = _firing_log(tmp_path, [_row(), _row()])
    assert len(_read_firing_log(log)) == 1


def test_firing_log_never_merges_rows_without_an_edit_id(tmp_path):
    """Rows predating the edit_id field carry no call identity — merging them
    would silently delete real, independent firings."""
    from scar.cli import _read_firing_log

    a, b = _row(), _row()
    a.pop("edit_id")
    b.pop("edit_id")
    assert len(_read_firing_log(_firing_log(tmp_path, [a, b]))) == 2


def test_firing_log_never_merges_on_an_empty_edit_id(tmp_path):
    from scar.cli import _read_firing_log

    rows = [_row(edit_id=""), _row(edit_id=""), _row(edit_id=None)]
    assert len(_read_firing_log(_firing_log(tmp_path, rows))) == 3


def test_firing_log_keeps_distinct_targets_of_one_multi_file_patch(tmp_path):
    """One apply_patch touching two files logs one row per path, same edit_id.
    Those are different firings, not duplicates."""
    from scar.cli import _read_firing_log

    rows = [_row(target="/r/src/a.py"), _row(target="/r/src/b.py")]
    assert len(_read_firing_log(_firing_log(tmp_path, rows))) == 2


def test_firing_log_keeps_the_violation_row_beside_its_firing(tmp_path):
    """PreToolUse and PostToolUse share an edit_id but record different ids."""
    from scar.cli import _read_firing_log

    rows = [_row(), _row(scar_ids=[], violation_ids=[1])]
    assert len(_read_firing_log(_firing_log(tmp_path, rows))) == 2


def test_firing_log_dedup_survives_garbage_lines(tmp_path):
    """scar 0012: any shape can appear. Dedup must not become a new crash
    site on the fail-open hot path."""
    from scar.cli import _read_firing_log

    p = tmp_path / "firing-log.jsonl"
    p.write_text("\n".join([
        "null", "[]", "42", '"str"', "{not json",
        json.dumps(_row(scar_ids="nope")), json.dumps(_row(scar_ids="nope")),
        json.dumps(_row(demoted_ids={"a": 1})),
        json.dumps(_row()), json.dumps(_row()),
    ]) + "\n", encoding="utf-8")
    records = _read_firing_log(p)
    assert all(isinstance(r, dict) for r in records)
    assert len(records) == 3


def test_stats_counts_a_doubly_hooked_firing_once(tmp_path):
    """End-to-end: the inflated count must not reach the reported number."""
    from scar.cli import _aggregate_firings, _read_firing_log

    log = _firing_log(tmp_path, [_row(), _row()])
    agg = _aggregate_firings(_read_firing_log(log))
    assert agg["counts"][1] == 1


# ---------------------------------------------------------------------------
# stats --since / --until: a measurement window as a first-class operation (#258)
# ---------------------------------------------------------------------------

def test_stats_since_excludes_rows_before_the_window(repo, capsys, monkeypatch):
    """--since is an inclusive lower bound applied BEFORE metrics compute, so a
    pre-registered window is expressed by the tool rather than by a throwaway
    script that re-implements injection_rate."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-10T10:00:00", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1},
        {"ts": "2026-08-29T09:00:00", "repo": str(repo), "target": "src/b.py",
         "scar_ids": [1], "count": 1},
    ])
    assert main(["stats", "--since", "2026-08-29", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["total_firings"] == 1
    assert data["last_fired"] == "2026-08-29T09:00:00"


def test_stats_until_bare_date_includes_that_whole_day(repo, capsys, monkeypatch):
    """`--until 2026-08-29` means the END of the 29th, so `--since D --until D`
    is the whole of day D — what someone naming two dates means. A bare date
    resolving to midnight would silently drop everything after 00:00:00."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-08-29T09:00:00", "repo": str(repo), "target": "a",
         "scar_ids": [1], "count": 1},
        {"ts": "2026-08-30T09:00:00", "repo": str(repo), "target": "b",
         "scar_ids": [1], "count": 1},
    ])
    assert main(["stats", "--since", "2026-08-29", "--until", "2026-08-29",
                 "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["total_firings"] == 1


def test_stats_rejects_an_unparseable_window_bound(repo, capsys, monkeypatch):
    """A typo'd date must ERROR, never silently widen the window — a quietly
    ignored bound corrupts a pre-registered measurement in the flattering
    direction and nothing in the output would say so."""
    init_scars(repo)
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [])
    assert main(["stats", "--since", "last-tuesday", "--json"]) == 1
    out, err = capsys.readouterr()
    assert "not an ISO date" in json.loads(out)["error"] and err == ""   # #494
    assert main(["stats", "--since", "last-tuesday"]) == 1
    assert "not an ISO date" in capsys.readouterr().err


def test_stats_window_reports_records_it_could_not_place(repo, capsys, monkeypatch):
    """A windowed run must SAY how many records it dropped for lacking a usable
    timestamp. Silently dropping them makes a window look cleaner than the data
    is; per landmine #12 any `ts` shape can appear, so this is not exotic."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-08-29T09:00:00", "repo": str(repo), "target": "a",
         "scar_ids": [1], "count": 1},
        {"ts": None, "repo": str(repo), "target": "b", "scar_ids": [1], "count": 1},
        {"repo": str(repo), "target": "c", "scar_ids": [1], "count": 1},
        {"ts": "not-a-timestamp", "repo": str(repo), "target": "d",
         "scar_ids": [1], "count": 1},
    ])
    assert main(["stats", "--since", "2026-08-01", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["total_firings"] == 1
    assert data["window"]["excluded_undated"] == 3


def test_stats_window_composes_with_all_repos(repo, capsys, monkeypatch):
    """Characterization (written after #258's first green): the window is
    applied before the --all-repos branch, so both views share one filter
    rather than the machine-global view quietly ignoring it."""
    init_scars(repo)
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-06-01T09:00:00", "repo": "/repo/one", "target": "a",
         "scar_ids": [1], "count": 1},
        {"ts": "2026-08-29T09:00:00", "repo": "/repo/two", "target": "b",
         "scar_ids": [1], "count": 1},
    ])
    assert main(["stats", "--all-repos", "--since", "2026-08-01", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [g["repo"] for g in data["repos"]] == ["/repo/two"]


def test_stats_without_window_flags_is_unchanged(repo, capsys, monkeypatch):
    """Characterization: absent --since/--until, no `window` key appears and no
    record is filtered. #258 promised the default path is untouched, and SPEC
    §9.1 only permits keys to APPEAR additively, not to show up unconditionally
    with a meaning the caller never asked for."""
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2020-01-01T00:00:00", "repo": str(repo), "target": "a",
         "scar_ids": [1], "count": 1},
        {"ts": None, "repo": str(repo), "target": "b", "scar_ids": [1], "count": 1},
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert "window" not in data
    assert data["total_firings"] == 2      # undated row still counted


def test_stats_rejects_a_backwards_window(repo, capsys, monkeypatch):
    """Characterization: --since after --until is empty by construction, which
    would read as 'no activity' rather than 'you inverted the bounds'."""
    init_scars(repo)
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [])
    assert main(["stats", "--since", "2026-09-12",
                 "--until", "2026-08-29", "--json"]) == 1
    out, err = capsys.readouterr()
    assert "is after" in json.loads(out)["error"] and err == ""   # #494
    assert main(["stats", "--since", "2026-09-12", "--until", "2026-08-29"]) == 1
    assert "is after" in capsys.readouterr().err


def test_stats_all_repos_reports_the_window_it_applied(repo, capsys, monkeypatch):
    """--all-repos FILTERS by the window but must also SAY so.

    The filter landed before the branch, so machine-global counts were already
    windowed — but the payload carried no `window` key, which meant
    excluded_undated was invisible in exactly the view used for cross-repo
    measurement. Windowed numbers with no statement of the window are the
    shape of an unreproducible figure.
    """
    init_scars(repo)
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-08-29T09:00:00", "repo": "/repo/two", "target": "b",
         "scar_ids": [1], "count": 1},
        {"ts": None, "repo": "/repo/two", "target": "c", "scar_ids": [1], "count": 1},
    ])
    assert main(["stats", "--all-repos", "--since", "2026-08-01", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["window"]["since"] == "2026-08-01"
    assert data["window"]["excluded_undated"] == 1


def test_stats_reports_armed_firings_and_refuses_to_guess_for_old_rows(
        repo, capsys, monkeypatch):
    """#266. `armed_firings` counts firings on scars that carried a tripwire;
    rows written before the field existed are counted as `armed_unknown`.

    The unknown bucket is the point. Inferring armedness from today's .scars/
    would rewrite history in the flattering direction — a scar armed last week
    was not armed last month — so an old row is reported as unplaceable rather
    than quietly folded into either side.
    """
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": "2026-08-29T09:00:00", "repo": str(repo), "target": "a",
         "scar_ids": [1, 2], "count": 2, "armed_ids": [1]},
        {"ts": "2026-08-29T09:01:00", "repo": str(repo), "target": "b",
         "scar_ids": [2], "count": 1, "armed_ids": []},
        {"ts": "2026-07-01T09:00:00", "repo": str(repo), "target": "c",
         "scar_ids": [1], "count": 1},                      # legacy: no field
    ])
    assert main(["stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["total_firings"] == 4
    assert data["armed_firings"] == 1
    assert data["armed_unknown"] == 1


def test_promote_at_a_tty_records_an_interactive_reviewer(repo, capsys, monkeypatch):
    """#308: a person running promote at a terminal IS the reviewer, even
    without --reviewer. Record that, so lint can stop treating it as an
    unattended agent promotion."""
    import sys as _sys

    init_scars(repo)
    subprocess.run(["git", "config", "user.name", "Repo Reviewer"],
                   cwd=repo, check=True)
    monkeypatch.setattr(_sys.stdin, "isatty", lambda: True)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)

    assert main(["promote", "tried-x"]) == 0

    text = (repo / ".scars" / "0001-tried-x.deadend.md").read_text()
    assert "promoted_by_source: git-config-interactive" in text


def test_promote_without_a_tty_stays_plain_git_config(repo, capsys, monkeypatch):
    """#308: the unattended case is what the warning was written for, so it
    must keep its existing value rather than being quietly upgraded."""
    import sys as _sys

    init_scars(repo)
    subprocess.run(["git", "config", "user.name", "Repo Reviewer"],
                   cwd=repo, check=True)
    monkeypatch.setattr(_sys.stdin, "isatty", lambda: False)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)

    assert main(["promote", "tried-x"]) == 0

    text = (repo / ".scars" / "0001-tried-x.deadend.md").read_text()
    assert "promoted_by_source: git-config\n" in text
    assert "git-config-interactive" not in text


def test_explicit_reviewer_at_a_tty_is_still_explicit(repo, capsys, monkeypatch):
    """A typed name is the strongest signal there is; interactivity must not
    downgrade or relabel it."""
    import sys as _sys

    init_scars(repo)
    monkeypatch.setattr(_sys.stdin, "isatty", lambda: True)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)

    assert main(["promote", "tried-x", "--reviewer", "kibukx"]) == 0

    text = (repo / ".scars" / "0001-tried-x.deadend.md").read_text()
    assert "promoted_by_source: explicit" in text


def test_skill_install_accepts_every_supported_runtime(tmp_path, monkeypatch, capsys):
    # Detection must be fully controlled by the test, not inherited from the
    # machine running it: PATH is pinned to an empty directory so no real
    # `codex` binary can carry detection, installer.CLAUDE_DIR is patched so
    # home resolves under tmp_path, and CODEX_HOME is pinned to a directory
    # under that same tmp home. codex_home() reads $CODEX_HOME directly, so
    # it is the one lever that decides both whether codex reads as present
    # here AND where the skill lands: detection and skill_dests() resolve
    # the Codex home through that same function.
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(installer, "CLAUDE_DIR", home / ".claude")
    codex_home = home / ".codex"
    codex_home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setenv("PATH", str(tmp_path / "nobin"))
    (tmp_path / "nobin").mkdir()

    assert main(["skill", "install", "--runtime", "codex"]) == 0

    assert (codex_home / "skills" / installer.SKILL_NAME / "SKILL.md").is_file()


def test_skill_install_refuses_an_undetected_host(tmp_path, monkeypatch, capsys):
    # CLAUDE_DIR is the home seam skill_dests() resolves every destination
    # through, so patching it puts the cursor destination under tmp_path.
    # The refusal must fire before anything is written there.
    monkeypatch.setattr(installer, "CLAUDE_DIR", tmp_path / ".claude")
    monkeypatch.setattr(hosts, "detect_hosts", lambda *a, **k: [])

    rc = main(["skill", "install", "--runtime", "cursor"])

    assert rc == 1
    assert "not detected" in capsys.readouterr().out
    assert not (tmp_path / ".cursor").exists()


def test_skill_install_refusal_honors_the_patched_home_not_the_real_one(
        tmp_path, monkeypatch, capsys):
    """Regression test for a defect this branch shipped once already: the
    refusal used to resolve home via a bare Path.home() call, so it ignored
    installer.CLAUDE_DIR whenever something patches it and only "worked" by
    accident on a machine that happens to have a real ~/.claude. PATH is
    pinned to an empty directory here, so the ONLY way "claude" can be
    detected present is through the patched installer.CLAUDE_DIR, exactly
    the seam _detect("skill") already uses for the no-runtime path.
    """
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(installer, "CLAUDE_DIR", home / ".claude")
    monkeypatch.setenv("PATH", str(tmp_path / "nobin"))
    (tmp_path / "nobin").mkdir()

    # Absent: the patched host directory does not exist yet, so the refusal
    # must fire even though this same process's REAL home may well have one.
    rc = main(["skill", "install", "--runtime", "claude"])
    assert rc == 1
    assert "not detected" in capsys.readouterr().out
    assert not (home / ".claude" / "skills").exists()

    # Present: creating the patched directory is enough on its own, with no
    # change to the real machine, to make the install proceed.
    (home / ".claude").mkdir()
    assert main(["skill", "install", "--runtime", "claude"]) == 0
    assert (home / ".claude" / "skills" / installer.SKILL_NAME / "SKILL.md").is_file()


# test_skill_status_reports_every_host_destination lived here. It took only
# capsys, so it ran detection and status against the real home, the real
# PATH and the real cwd, and its assertion could not fail on any machine.
# test_skill_status_prints_host_table_then_skill_line in tests/test_installer.py
# makes the same per-host assertion under the isolated `skill_home` fixture,
# and additionally checks each printed destination stays inside that home.


def test_inject_diff_total_counts_each_scar_once_across_files(repo, capsys):
    # #321: five scars match both files of the diff; the pre-cap total is 5
    # distinct scars, not 10.
    init_scars(repo)
    for i in range(1, 6):
        (repo / ".scars" / f"000{i}-s{i}.deadend.md").write_text(
            _active_scar(i, f"Scar number {i}"))
    diff = """\
diff --git a/src/a.py b/src/a.py
--- a/src/a.py
+++ b/src/a.py
@@ -1 +1 @@
-x
+y
diff --git a/src/b.py b/src/b.py
--- a/src/b.py
+++ b/src/b.py
@@ -1 +1 @@
-x
+y
"""
    assert main(["inject", "--diff", diff]) == 0
    ctx = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert "3 of 5 matched shown" in ctx


def test_inject_header_unchanged_when_nothing_was_cut(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0001-s1.deadend.md").write_text(_active_scar(1, "Only one"))
    assert main(["inject", "--path", "src/thing.py", "--content", ""]) == 0
    ctx = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert "(1 match(es))" in ctx


# --- duplicate scar ids across files ---

def _write_scar(repo, name, scar_id, status="active", title="Tried X, failed"):
    head = "id: %d\n" % scar_id if scar_id is not None else ""
    body = CANDIDATE.replace("status: candidate", f"status: {status}").replace(
        "title: Tried X, failed", f"title: {title}")
    path = repo / ".scars" / name
    path.write_text("---\n" + head + body.split("---\n", 2)[1] + "---\n\nbody\n")
    return path


def test_lint_duplicate_id_is_an_error_on_both_files(repo, capsys):
    init_scars(repo)
    _write_scar(repo, "0001-a.deadend.md", 1)
    _write_scar(repo, "0001-b.deadend.md", 1, title="Tried Y, failed")
    assert main(["lint"]) == 1
    out = capsys.readouterr().out
    lines = [ln for ln in out.splitlines() if "duplicate id" in ln]
    assert len(lines) == 2
    a = next(ln for ln in lines if ln.startswith(".scars/0001-a"))
    b = next(ln for ln in lines if ln.startswith(".scars/0001-b"))
    assert "id 1" in a and ".scars/0001-b.deadend.md" in a and "next free id is 2" in a
    assert "also carried by .scars/0001-a.deadend.md;" in b
    assert "also carried by .scars/0001-b.deadend.md;" in a
    assert "2 with errors" in out
    assert chr(0x2014) not in a


def test_lint_duplicate_id_in_json_output(repo, capsys):
    init_scars(repo)
    _write_scar(repo, "0001-a.deadend.md", 1)
    _write_scar(repo, "0001-b.deadend.md", 1, title="Tried Y, failed")
    assert main(["lint", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    dups = [f for f in data["findings"] if "duplicate id" in f["message"]]
    assert {f["file"] for f in dups} == {".scars/0001-a.deadend.md",
                                         ".scars/0001-b.deadend.md"}
    assert all(f["level"] == "error" for f in dups)
    assert data["failed"] == 2


def test_lint_distinct_ids_report_no_duplicate(repo, capsys):
    init_scars(repo)
    _write_scar(repo, "0001-a.deadend.md", 1)
    _write_scar(repo, "0002-b.deadend.md", 2, title="Tried Y, failed")
    assert main(["lint"]) == 0
    out = capsys.readouterr().out
    assert "duplicate id" not in out
    assert "0 with errors" in out


def test_lint_candidate_without_id_is_not_a_duplicate(repo, capsys):
    init_scars(repo)
    _write_scar(repo, "0001-a.deadend.md", 1)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    (repo / ".scars" / "candidates" / "tried-y.md").write_text(CANDIDATE)
    assert main(["lint"]) == 0
    assert "duplicate id" not in capsys.readouterr().out


def test_lint_three_files_sharing_one_id_name_both_others(repo, capsys):
    init_scars(repo)
    for n in "abc":
        _write_scar(repo, f"0004-{n}.deadend.md", 4, title=f"Tried {n}, failed")
    assert main(["lint", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    dups = [f for f in data["findings"] if "duplicate id" in f["message"]]
    assert len(dups) == 3
    first = next(f for f in dups if f["file"].endswith("0004-a.deadend.md"))
    assert "0004-b.deadend.md" in first["message"]
    assert "0004-c.deadend.md" in first["message"]
    assert "next free id is 5" in first["message"]
    assert data["failed"] == 3


def test_lint_duplicate_between_active_and_archived_scar(repo, capsys):
    init_scars(repo)
    _write_scar(repo, "0003-live.deadend.md", 3)
    _write_scar(repo, "0003-old.deadend.md", 3, status="archived",
                title="Tried Z, failed")
    assert main(["lint"]) == 1
    assert capsys.readouterr().out.count("duplicate id 3") == 2


def test_lint_candidate_sharing_an_id_with_an_active_scar_is_not_an_error(repo, capsys):
    """Promotion overwrites a candidate's id and candidates never fire, so an id
    left on one (say, copied from an active scar) means nothing."""
    init_scars(repo)
    _write_scar(repo, "0001-a.deadend.md", 1)
    cand = repo / ".scars" / "candidates" / "tried-x.md"
    cand.write_text(CANDIDATE.replace("---\n", "---\nid: 1\n", 1))
    assert main(["lint"]) == 0
    out = capsys.readouterr().out
    assert "duplicate id" not in out
    assert "0 with errors" in out


def test_lint_duplicate_message_omits_a_candidate_carrying_the_same_id(repo, capsys):
    init_scars(repo)
    _write_scar(repo, "0001-a.deadend.md", 1)
    _write_scar(repo, "0001-b.deadend.md", 1, title="Tried Y, failed")
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(
        CANDIDATE.replace("---\n", "---\nid: 1\n", 1))
    assert main(["lint", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    dups = [f for f in data["findings"] if "duplicate id" in f["message"]]
    assert len(dups) == 2
    assert all("candidates" not in f["message"] for f in dups)
    assert all("candidates" not in f["file"] for f in dups)
    assert data["failed"] == 2


def test_lint_duplicate_id_does_not_double_count_a_file_already_failing(repo, capsys):
    init_scars(repo)
    _write_scar(repo, "0001-a.deadend.md", 1)
    bad = _write_scar(repo, "0001-b.deadend.md", 1, title="Tried Y, failed")
    bad.write_text(bad.read_text().replace("severity: medium", "severity: bogus"))
    assert main(["lint", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["failed"] == 2


def test_lint_unparseable_file_does_not_crash_duplicate_check(repo, capsys):
    init_scars(repo)
    _write_scar(repo, "0001-a.deadend.md", 1)
    (repo / ".scars" / "0002-bad.deadend.md").write_text("# nope\n")
    assert main(["lint"]) == 1
    assert "duplicate id" not in capsys.readouterr().out


def test_lint_placeholder_id_zero_on_candidates_is_not_a_duplicate(repo, capsys):
    """The template ships `id: 0` ("assigned at promotion"), so every candidate
    written from it carries 0. That is unassigned, not a shared number."""
    init_scars(repo)
    for name in ("tried-x", "tried-y"):
        (repo / ".scars" / "candidates" / f"{name}.md").write_text(
            CANDIDATE.replace("---\n", "---\nid: 0\n", 1))
    assert main(["lint"]) == 0
    assert "duplicate id" not in capsys.readouterr().out


# --- dead-shape lint warnings (#325) ---

def _shape_scar(anchors, *, scar_id=1, status="active", violation=None,
                title="shape under test"):
    """A scar file body. `anchors` is a list of (kind, value) pairs; a
    scar_id of None writes a candidate-style file with no id line."""
    lines = ["---"]
    if scar_id is not None:
        lines.append(f"id: {scar_id}")
    lines += ["type: fence", f"title: {title}", "severity: medium",
              "confidence: 0.8", "created: 2026-08-01", 'authors: ["kib"]',
              "anchors:"]
    lines += [f'  - {kind}: "{value}"' for kind, value in anchors]
    lines += ["evidence:", "  - issue: 325", f"status: {status}"]
    if violation:
        lines.append(f'violation: "{violation}"')
    lines += ["---", "", "body", ""]
    return "\n".join(lines)


def _shape_repo(repo, *, fillers=24, markers=None):
    """Commit `fillers` plain files. `markers` maps a filler index to its
    text, so a test can plant content a pattern anchor will find."""
    init_scars(repo)
    markers = markers or {}
    for i in range(fillers):
        d = repo / "pkg"
        d.mkdir(exist_ok=True)
        (d / f"mod{i}.py").write_text(markers.get(i, "x = 1\n"))
    _shape_commit(repo)
    return repo


def _shape_commit(repo):
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-qm", "seed"], cwd=repo, check=True)


def _shape_lint(repo, capsys):
    rc = main(["lint", "--json"])
    return rc, json.loads(capsys.readouterr().out)


def _shape_msgs(data, needle):
    return [f["message"] for f in data["findings"] if needle in f["message"]]


CANNOT_ARM = "violation can never arm"


def test_lint_warns_when_command_only_scar_carries_a_violation(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "0001-cmd.fence.md").write_text(_shape_scar(
        [("command", "uv sync")], violation="uv pip"))
    rc, data = _shape_lint(repo, capsys)
    assert rc == 0
    msgs = _shape_msgs(data, CANNOT_ARM)
    assert len(msgs) == 1
    assert "command anchors never arm a violation" in msgs[0]
    assert chr(0x2014) not in msgs[0]


def test_lint_warns_when_violation_path_anchor_matches_no_tracked_file(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "0001-gone.fence.md").write_text(_shape_scar(
        [("path", "nowhere/")], violation="bad_call"))
    rc, data = _shape_lint(repo, capsys)
    assert rc == 0
    msgs = _shape_msgs(data, CANNOT_ARM)
    assert len(msgs) == 1
    assert "no path, symbol or path-matching pattern anchor matches a tracked file" in msgs[0]
    assert "command anchors" not in msgs[0]
    assert chr(0x2014) not in msgs[0]


def test_lint_no_arm_warning_when_path_anchor_is_live(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "0001-live.fence.md").write_text(_shape_scar(
        [("path", "pkg/")], violation="bad_call"))
    _, data = _shape_lint(repo, capsys)
    assert _shape_msgs(data, CANNOT_ARM) == []


def test_lint_no_arm_warning_when_pattern_matches_a_tracked_path(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "0001-pat.fence.md").write_text(_shape_scar(
        [("pattern", r"mod3\.py")], violation="bad_call"))
    _, data = _shape_lint(repo, capsys)
    assert _shape_msgs(data, CANNOT_ARM) == []


def test_lint_arm_warning_when_pattern_matches_content_only(repo, capsys):
    # Content never arms a violation (the matcher probes with empty content),
    # so a pattern living only in file bodies leaves the violation dead.
    _shape_repo(repo, markers={0: "needle_token = 1\n"})
    (repo / ".scars" / "0001-body.fence.md").write_text(_shape_scar(
        [("pattern", "needle_token")], violation="bad_call"))
    _, data = _shape_lint(repo, capsys)
    assert len(_shape_msgs(data, CANNOT_ARM)) == 1


def test_lint_arm_check_ignores_scars_without_a_violation(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "0001-novio.fence.md").write_text(_shape_scar(
        [("path", "nowhere/")]))
    _, data = _shape_lint(repo, capsys)
    assert _shape_msgs(data, CANNOT_ARM) == []


def test_lint_scars_own_file_does_not_arm_its_violation(repo, capsys):
    _shape_repo(repo)
    name = "0001-self.fence.md"
    (repo / ".scars" / name).write_text(_shape_scar(
        [("path", f".scars/{name}")], violation="bad_call"))
    _shape_commit(repo)
    _, data = _shape_lint(repo, capsys)
    assert len(_shape_msgs(data, CANNOT_ARM)) == 1


def test_lint_other_scar_files_do_arm_a_scars_dir_anchor(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "0001-dir.fence.md").write_text(_shape_scar(
        [("path", ".scars/")], violation="bad_call"))
    _shape_commit(repo)
    _, data = _shape_lint(repo, capsys)
    assert _shape_msgs(data, CANNOT_ARM) == []


def test_lint_arm_check_skips_archived_scars(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "0001-old.fence.md").write_text(_shape_scar(
        [("path", "nowhere/")], status="archived", violation="bad_call"))
    _, data = _shape_lint(repo, capsys)
    assert _shape_msgs(data, CANNOT_ARM) == []


def test_lint_arm_check_skipped_without_git(tmp_path, monkeypatch, capsys):
    init_scars(tmp_path)
    (tmp_path / ".scars" / "0001-cmd.fence.md").write_text(_shape_scar(
        [("command", "uv sync")], violation="uv pip"))
    monkeypatch.chdir(tmp_path)
    rc, data = _shape_lint(tmp_path, capsys)
    assert rc == 0
    assert _shape_msgs(data, CANNOT_ARM) == []


def test_lint_arm_warning_reaches_plain_output(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "0001-cmd.fence.md").write_text(_shape_scar(
        [("command", "uv sync")], violation="uv pip"))
    assert main(["lint"]) == 0
    out = capsys.readouterr().out
    assert ".scars/0001-cmd.fence.md" in out and CANNOT_ARM in out
    assert "0 with errors" in out


DEAD_CAND = "candidate path anchor"


def test_lint_candidate_dead_path_anchor_warns_naming_it(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "candidates" / "dead.md").write_text(_shape_scar(
        [("path", "missing/dir/")], scar_id=None, status="candidate"))
    rc, data = _shape_lint(repo, capsys)
    assert rc == 0
    msgs = _shape_msgs(data, DEAD_CAND)
    assert len(msgs) == 1
    assert "'missing/dir/'" in msgs[0]
    assert "before promotion" in msgs[0]
    assert chr(0x2014) not in msgs[0]
    hit = [f for f in data["findings"] if DEAD_CAND in f["message"]][0]
    assert hit["level"] == "warning"
    assert hit["file"] == ".scars/candidates/dead.md"


def test_lint_candidate_live_path_anchor_is_quiet(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "candidates" / "live.md").write_text(_shape_scar(
        [("path", "pkg/")], scar_id=None, status="candidate"))
    _, data = _shape_lint(repo, capsys)
    assert _shape_msgs(data, DEAD_CAND) == []


def test_lint_candidate_reports_only_its_dead_anchor(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "candidates" / "mixed.md").write_text(_shape_scar(
        [("path", "pkg/"), ("path", "ghost/")], scar_id=None,
        status="candidate"))
    _, data = _shape_lint(repo, capsys)
    msgs = _shape_msgs(data, DEAD_CAND)
    assert len(msgs) == 1 and "'ghost/'" in msgs[0]


def test_lint_dead_anchor_check_leaves_numbered_scars_alone(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "0001-gone.fence.md").write_text(_shape_scar(
        [("path", "nowhere/")]))
    _, data = _shape_lint(repo, capsys)
    assert _shape_msgs(data, DEAD_CAND) == []


def test_lint_candidate_with_only_pattern_anchors_is_not_reported(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "candidates" / "pat.md").write_text(_shape_scar(
        [("pattern", "nothing_matches_this")], scar_id=None,
        status="candidate"))
    _, data = _shape_lint(repo, capsys)
    assert _shape_msgs(data, DEAD_CAND) == []


def test_lint_dead_candidate_anchor_skipped_without_git(tmp_path, monkeypatch, capsys):
    init_scars(tmp_path)
    (tmp_path / ".scars" / "candidates" / "dead.md").write_text(_shape_scar(
        [("path", "missing/")], scar_id=None, status="candidate"))
    monkeypatch.chdir(tmp_path)
    rc, data = _shape_lint(tmp_path, capsys)
    assert rc == 0
    assert _shape_msgs(data, DEAD_CAND) == []


BROAD_PAT = "pattern anchor '"


def test_lint_warns_on_pattern_matching_content_of_a_quarter(repo, capsys):
    # 24 fillers + scaffold: plant the marker in enough files to reach 25%.
    _shape_repo(repo, markers={i: "needle_token = 1\n" for i in range(12)})
    (repo / ".scars" / "0001-wide.fence.md").write_text(_shape_scar(
        [("pattern", "needle_token")]))
    rc, data = _shape_lint(repo, capsys)
    assert rc == 0
    msgs = _shape_msgs(data, BROAD_PAT)
    assert len(msgs) == 1
    assert "'needle_token'" in msgs[0]
    assert "of tracked files" in msgs[0] and "narrow" in msgs[0]
    assert chr(0x2014) not in msgs[0]


def test_lint_warns_on_pattern_matching_paths_of_a_quarter(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "0001-wide.fence.md").write_text(_shape_scar(
        [("pattern", r"^pkg/")]))
    _, data = _shape_lint(repo, capsys)
    assert len(_shape_msgs(data, BROAD_PAT)) == 1


def test_lint_silent_on_narrow_pattern_anchor(repo, capsys):
    _shape_repo(repo, markers={0: "needle_token = 1\n"})
    (repo / ".scars" / "0001-thin.fence.md").write_text(_shape_scar(
        [("pattern", "needle_token")]))
    _, data = _shape_lint(repo, capsys)
    assert _shape_msgs(data, BROAD_PAT) == []


def test_pattern_breadth_skipped_in_small_repos(repo, capsys):
    init_scars(repo)
    for i in range(5):
        (repo / f"f{i}.py").write_text("needle_token\n")
    _shape_commit(repo)
    (repo / ".scars" / "0001-wide.fence.md").write_text(_shape_scar(
        [("pattern", "needle_token")]))
    _, data = _shape_lint(repo, capsys)
    assert _shape_msgs(data, BROAD_PAT) == []


def test_pattern_breadth_excludes_the_scars_own_file(repo, capsys):
    # Fill to exactly one match short of 25% of the tracked files, then let
    # the scar's own body (which quotes the pattern) supply the last one.
    init_scars(repo)
    (repo / "pkg").mkdir()
    for i in range(24):
        (repo / "pkg" / f"mod{i}.py").write_text("x = 1\n")
    (repo / ".scars" / "0001-self.fence.md").write_text(_shape_scar(
        [("pattern", "needle_token")]))
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    total = len(subprocess.run(["git", "ls-files"], cwd=repo, check=True,
                               capture_output=True, text=True).stdout.split())
    need = -(-total // 4)  # ceil(25%)
    for i in range(need - 1):
        (repo / "pkg" / f"mod{i}.py").write_text("needle_token\n")
    _shape_commit(repo)
    _, data = _shape_lint(repo, capsys)
    assert _shape_msgs(data, BROAD_PAT) == []
    # Control: one more outside match reaches the line, so the quiet above is
    # the exclusion working and not a miscounted fixture.
    (repo / "pkg" / f"mod{need - 1}.py").write_text("needle_token\n")
    _shape_commit(repo)
    _, data = _shape_lint(repo, capsys)
    assert len(_shape_msgs(data, BROAD_PAT)) == 1


def test_pattern_breadth_skips_archived_scars(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "0001-old.fence.md").write_text(_shape_scar(
        [("pattern", r"^pkg/")], status="archived"))
    _, data = _shape_lint(repo, capsys)
    assert _shape_msgs(data, BROAD_PAT) == []


def test_pattern_breadth_ignores_an_invalid_regex(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "0001-bad.fence.md").write_text(_shape_scar(
        [("pattern", "([")]))
    _, data = _shape_lint(repo, capsys)
    assert _shape_msgs(data, BROAD_PAT) == []


def test_all_three_dead_shape_warnings_leave_lint_clean_of_errors(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "0001-cmd.fence.md").write_text(_shape_scar(
        [("command", "uv sync")], violation="uv pip"))
    (repo / ".scars" / "0002-wide.fence.md").write_text(_shape_scar(
        [("pattern", r"^pkg/")], scar_id=2, title="wide pattern"))
    (repo / ".scars" / "candidates" / "dead.md").write_text(_shape_scar(
        [("path", "missing/")], scar_id=None, status="candidate"))
    rc, data = _shape_lint(repo, capsys)
    assert rc == 0 and data["failed"] == 0
    assert _shape_msgs(data, CANNOT_ARM)
    assert _shape_msgs(data, DEAD_CAND)
    assert _shape_msgs(data, BROAD_PAT)
    assert {f["level"] for f in data["findings"]
            if f["message"].startswith(("violation", "candidate", "pattern"))} == {"warning"}
    assert main(["lint"]) == 0
    assert "0 with errors" in capsys.readouterr().out


def test_pattern_breadth_scans_past_the_hot_path_bound(repo, capsys):
    # Offline lint reads the whole body (limit=None), as orphan liveness does
    # (#259). A marker past the 64 KiB hot-path bound must still count.
    deep = "# pad\n" * 14000 + "needle_token = 1\n"
    assert len(deep) > 64 * 1024
    _shape_repo(repo, markers={i: deep for i in range(12)})
    (repo / ".scars" / "0001-deep.fence.md").write_text(_shape_scar(
        [("pattern", "needle_token")]))
    _, data = _shape_lint(repo, capsys)
    assert len(_shape_msgs(data, BROAD_PAT)) == 1


def test_lint_command_plus_dead_path_anchor_gets_the_generic_reason(repo, capsys):
    # Only a command-ONLY scar earns the command-anchor reason; with a path
    # anchor present the fix is the path, not the anchor kind.
    _shape_repo(repo)
    (repo / ".scars" / "0001-mix.fence.md").write_text(_shape_scar(
        [("command", "uv sync"), ("path", "nowhere/")], violation="bad_call"))
    _, data = _shape_lint(repo, capsys)
    msgs = _shape_msgs(data, CANNOT_ARM)
    assert len(msgs) == 1 and "command anchors" not in msgs[0]


# --- #377: promote validates every file before promoting any ---

def _two_candidates_one_archived(repo):
    init_scars(repo)
    cdir = repo / ".scars" / "candidates"
    (cdir / "good-one.md").write_text(CANDIDATE)
    (cdir / "good-two.md").write_text(CANDIDATE)
    (cdir / "old-news.md").write_text(
        CANDIDATE.replace("status: candidate", "status: archived"))
    return cdir


def test_bulk_promote_with_one_bad_file_promotes_nothing(repo, capsys):
    cdir = _two_candidates_one_archived(repo)
    before = {p.name: p.read_bytes() for p in cdir.glob("*.md")}
    rc = main(["promote", "good-one", "old-news", "good-two", "--reviewer", "kibukx"])
    out = capsys.readouterr().out
    assert rc != 0
    assert "old-news.md" in out and "archived" in out
    assert not list((repo / ".scars").glob("0*.md"))
    assert {p.name: p.read_bytes() for p in cdir.glob("*.md")} == before


def test_bulk_promote_of_good_files_promotes_all(repo, capsys):
    _two_candidates_one_archived(repo)
    assert main(["promote", "good-one", "good-two", "--reviewer", "kibukx"]) == 0
    assert len(list((repo / ".scars").glob("0*.md"))) == 2


def test_promote_refuses_a_path_outside_candidates(repo, capsys):
    init_scars(repo)
    stray = repo / ".scars" / "stray.md"
    stray.write_text(CANDIDATE)
    assert main(["promote", str(stray), "--reviewer", "kibukx"]) != 0
    assert "stray.md" in capsys.readouterr().out
    assert stray.exists() and not list((repo / ".scars").glob("0*.md"))


def test_archive_candidate_by_path_keeps_file_and_blocks_promote(repo, capsys):
    init_scars(repo)
    cand = repo / ".scars" / "candidates" / "tried-x.md"
    cand.write_text(CANDIDATE)
    assert main(["archive", str(cand), "--reason", "obsolete"]) == 0
    text = cand.read_text()
    assert "status: archived" in text and "obsolete" in text
    capsys.readouterr()
    assert main(["promote", "tried-x", "--reviewer", "kibukx"]) != 0
    assert not list((repo / ".scars").glob("0*.md"))
    assert main(["status"]) == 0
    assert "0 candidate" in capsys.readouterr().out


def test_archive_by_numeric_id_still_works(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "candidates" / "x.md").write_text(CANDIDATE)
    assert main(["promote", "x", "--reviewer", "k"]) == 0
    assert main(["archive", "1", "--reason", "done"]) == 0


def test_bulk_promote_with_a_colliding_second_file_promotes_nothing(repo, capsys):
    init_scars(repo)
    cdir = repo / ".scars" / "candidates"
    (cdir / "one.md").write_text(CANDIDATE)
    (cdir / "two.md").write_text(CANDIDATE)
    (repo / ".scars" / "0002-two.deadend.md").write_text("# not a scar\n")
    before = {p: p.read_bytes() for p in (repo / ".scars").rglob("*.md")}
    rc = main(["promote", "one", "two", "--reviewer", "kibukx"])
    out = capsys.readouterr().out
    assert rc != 0 and "two.md" in out
    assert {p: p.read_bytes() for p in (repo / ".scars").rglob("*.md")} == before


# --- #394: the candidate path may be typed any way ---

def _promoted_from(repo):
    done = sorted((repo / ".scars").glob("0*.md"))
    assert len(done) == 1
    line = [ln for ln in done[0].read_text().splitlines()
            if ln.startswith("promoted_from:")]
    return line[0].split(":", 1)[1].strip()


@pytest.mark.parametrize("how", ["relative", "absolute", "bare", "dotted"])
def test_promote_accepts_the_candidate_however_it_is_typed(repo, capsys, how):
    init_scars(repo)
    cand = repo / ".scars" / "candidates" / "tried-x.md"
    cand.write_text(CANDIDATE)
    arg = {"relative": ".scars/candidates/tried-x.md", "absolute": str(cand),
           "bare": "tried-x",
           "dotted": "./.scars/../.scars/candidates/tried-x.md"}[how]
    assert main(["promote", arg, "--reviewer", "k"]) == 0
    assert not cand.exists()
    assert _promoted_from(repo) == "candidates/tried-x.md"


def test_promote_relative_path_from_a_subdirectory(repo, monkeypatch):
    init_scars(repo)
    cand = repo / ".scars" / "candidates" / "tried-x.md"
    cand.write_text(CANDIDATE)
    sub = repo / "src" / "deep"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)
    assert main(["promote", "../../.scars/candidates/tried-x.md",
                 "--reviewer", "k"]) == 0
    assert _promoted_from(repo) == "candidates/tried-x.md"


def test_promote_through_a_symlinked_repo_path(repo, tmp_path_factory):
    init_scars(repo)
    (repo / ".scars" / "candidates" / "tried-x.md").write_text(CANDIDATE)
    link = tmp_path_factory.mktemp("links") / "alias"
    link.symlink_to(repo, target_is_directory=True)
    assert main(["promote", str(link / ".scars" / "candidates" / "tried-x.md"),
                 "--reviewer", "k"]) == 0
    assert _promoted_from(repo) == "candidates/tried-x.md"


@pytest.mark.parametrize("where", ["repo_root", "elsewhere"])
def test_promote_refuses_a_file_outside_scars_with_a_clear_message(
        repo, capsys, tmp_path_factory, where):
    init_scars(repo)
    if where == "repo_root":
        stray = repo / "stray.md"
        arg = "stray.md"
    else:
        stray = tmp_path_factory.mktemp("else") / "stray.md"
        arg = str(stray)
    stray.write_text(CANDIDATE)
    assert main(["promote", arg, "--reviewer", "k"]) != 0
    out = capsys.readouterr().out
    assert "stray.md" in out and "not inside" in out
    assert "subpath" not in out and "Traceback" not in out
    assert stray.read_text() == CANDIDATE
    assert not list((repo / ".scars").glob("0*.md"))


def test_signed_bytes_do_not_depend_on_how_the_path_was_typed(repo):
    from scar.record import promoted_record
    from scar.store import ScarStore
    init_scars(repo)
    cand = repo / ".scars" / "candidates" / "tried-x.md"
    cand.write_text(CANDIDATE)
    store = ScarStore.discover(repo)
    records = {
        promoted_record(store.prepare_promotion(Path(arg), "k").scar)
        for arg in (".scars/candidates/tried-x.md", str(cand),
                    "./.scars/../.scars/candidates/tried-x.md")}
    assert len(records) == 1


DEAD_CAND_PAT = "candidate pattern anchor"


def test_lint_candidate_dead_pattern_anchor_warns(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "candidates" / "pat.md").write_text(_shape_scar(
        [("pattern", "nothing_matches_this")], scar_id=None,
        status="candidate"))
    rc, data = _shape_lint(repo, capsys)
    assert rc == 0
    msgs = _shape_msgs(data, DEAD_CAND_PAT)
    assert len(msgs) == 1
    assert "nothing_matches_this" in msgs[0]
    assert "before promotion" in msgs[0]
    assert chr(0x2014) not in msgs[0]
    hit = [f for f in data["findings"] if DEAD_CAND_PAT in f["message"]][0]
    assert hit["level"] == "warning"


def test_lint_candidate_live_pattern_anchor_is_quiet(repo, capsys):
    _shape_repo(repo, markers={3: "needle_token = 1\n"})
    (repo / ".scars" / "candidates" / "pat.md").write_text(_shape_scar(
        [("pattern", "needle_token")], scar_id=None, status="candidate"))
    _, data = _shape_lint(repo, capsys)
    assert _shape_msgs(data, DEAD_CAND_PAT) == []


def test_lint_candidate_pattern_matching_only_its_own_body_is_dead(repo, capsys):
    _shape_repo(repo)
    scar = _shape_scar([("pattern", "only_in_the_scar")], scar_id=None,
                       status="candidate").replace("body", "only_in_the_scar")
    (repo / ".scars" / "candidates" / "self.md").write_text(scar)
    _, data = _shape_lint(repo, capsys)
    assert len(_shape_msgs(data, DEAD_CAND_PAT)) == 1


def test_lint_dead_pattern_check_leaves_numbered_scars_alone(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "0001-x.fence.md").write_text(_shape_scar(
        [("pattern", "nothing_matches_this")]))
    _, data = _shape_lint(repo, capsys)
    assert _shape_msgs(data, DEAD_CAND_PAT) == []


def test_lint_issue_404_reproduction_errors_and_exits_nonzero(repo, capsys):
    init_scars(repo)
    (repo / "src").mkdir()
    (repo / "src" / "a.go").write_text("func (s *Snapshot) MarshalJSON() {}\n")
    _shape_commit(repo)
    (repo / ".scars" / "candidates" / "snap.md").write_text(
        "---\ntype: fence\ntitle: snapshot json\nseverity: medium\n"
        "confidence: 0.8\ncreated: 2026-08-01\nauthors: [\"claude-code\"]\n"
        "anchors:\n  - path: src/a.go\n"
        '  - pattern: "func \\\\(\\\\w+ \\\\*?Snapshot\\\\) MarshalJSON"\n'
        'violation: "func \\\\(\\\\w+ Snapshot\\\\) MarshalJSON"\n'
        "evidence:\n  - issue: 404\nstatus: candidate\n---\n\nbody\n")
    rc, data = _shape_lint(repo, capsys)
    assert rc != 0
    assert len(_shape_msgs(data, "over-escaped")) == 2


def test_fresh_init_then_lint_has_no_findings(repo, capsys):
    """The seed is advertised as lint-clean, so a fresh init followed by lint
    must report nothing at all, in a real repo with the seed tracked (#404)."""
    assert main(["init"]) == 0
    capsys.readouterr()
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    rc, data = _shape_lint(repo, capsys)
    assert rc == 0
    assert data["findings"] == []


def test_lint_candidate_uncompilable_pattern_errors_without_dead_warning(repo, capsys):
    _shape_repo(repo)
    (repo / ".scars" / "candidates" / "bad.md").write_text(_shape_scar(
        [("pattern", "unclosed(group")], scar_id=None, status="candidate"))
    rc, data = _shape_lint(repo, capsys)
    assert rc != 0
    assert len(_shape_msgs(data, "invalid pattern anchor")) == 1
    assert _shape_msgs(data, DEAD_CAND_PAT) == []


# --- indented human lines are pinned (#481): a hand conversion once dropped them ---

def test_gc_firing_log_line_keeps_its_indent(repo, capsys, monkeypatch):
    init_scars(repo)
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    assert main(["gc"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "  firing log: dropped 0 line(s) (kept newest 10000)" in lines


def test_stats_advisory_line_keeps_its_indent(repo, capsys, monkeypatch):
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Scar one"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(repo / "state"))
    _write_firing_log(repo / "state", [
        {"ts": f"2026-06-10T10:00:{i:02d}", "repo": str(repo), "target": "src/a.py",
         "scar_ids": [1], "count": 1} for i in range(25)])
    assert main(["stats"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert any(ln.startswith("  advisory: #1 = 100% of firings, ") for ln in lines), lines


def test_harvest_write_dead_path_skip_line_keeps_its_indent(harvest_repo, capsys):
    init_scars(harvest_repo)
    assert main(["harvest", str(harvest_repo), "--write", "5"]) == 0
    dead = [ln for ln in capsys.readouterr().out.splitlines() if "no live tracked path" in ln]
    assert dead and all(ln.startswith("  skipped ") for ln in dead)


def test_harvest_write_existing_skip_line_keeps_its_indent(harvest_write_repo, capsys):
    assert main(["harvest", str(harvest_write_repo), "--write", "2"]) == 0
    capsys.readouterr()
    assert main(["harvest", str(harvest_write_repo), "--write", "2"]) == 0
    again = [ln for ln in capsys.readouterr().out.splitlines() if "already exist" in ln]
    assert again and all(ln.startswith("  skipped ") for ln in again)


# --- #532: a scar with an unreadable field a person vouched for is held back --

def _blocked_active(id: int, title: str = "Blocked cache scar") -> str:
    return _active_scar(id, title).replace("  - path: src/\n", '  - path: ""\n  - path: src/\n')


def test_inject_skips_blocked_and_warns(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Good scar"))
    (repo / ".scars" / "0002-b.deadend.md").write_text(_blocked_active(2))
    capsys.readouterr()
    assert main(["inject", "--path", "src/thing.py", "--content", ""]) == 0
    ctx = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert "Good scar" in ctx
    assert "Blocked cache scar" not in ctx
    assert "0002-b.deadend.md" in ctx and "NEVER fire" in ctx


def test_status_counts_a_blocked_scar_as_broken_not_active(repo, capsys):
    init_scars(repo)
    (repo / ".scars" / "0001-a.deadend.md").write_text(_active_scar(1, "Good scar"))
    (repo / ".scars" / "0002-b.deadend.md").write_text(_blocked_active(2))
    capsys.readouterr()
    assert main(["status", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [s["id"] for s in data["active"]] == [1]
    assert data["broken"] == ["0002-b.deadend.md"]


def test_lint_blocked_scar_gets_no_liveness_warnings(repo, capsys):
    """#532: a scar held back by an unreadable field does not fire, so the
    liveness checks (violation can never arm, breadth) are not run on it; the
    unreadable error is the one finding."""
    _shape_repo(repo)
    (repo / ".scars" / "0001-gone.fence.md").write_text(_shape_scar(
        [("path", "nowhere/"), ("path", "")], violation="bad_call"))
    rc, data = _shape_lint(repo, capsys)
    assert rc == 1
    assert _shape_msgs(data, CANNOT_ARM) == []
    assert _shape_msgs(data, "path_anchors is present but")


def test_lint_blocked_scar_gets_no_breadth_warning(repo, capsys):
    """#532: the breadth check (a path anchor that matches 25% or more of 20+
    tracked files) is a liveness question, so it asks `fires` like the rest. The
    same anchor on a readable scar warns, so the blocked scar's silence is the
    unreadable field and not an anchor that was never broad."""
    _shape_repo(repo, fillers=24)
    (repo / ".scars" / "0001-wide.fence.md").write_text(_shape_scar([("path", "pkg/")]))
    rc, data = _shape_lint(repo, capsys)
    assert _shape_msgs(data, "path anchor 'pkg/' matches")  # healthy: warned
    (repo / ".scars" / "0001-wide.fence.md").write_text(_shape_scar(
        [("path", "pkg/"), ("path", "")]))
    rc, data = _shape_lint(repo, capsys)
    assert rc == 1
    assert _shape_msgs(data, "path_anchors is present but")
    assert _shape_msgs(data, "path anchor 'pkg/' matches") == []


def test_lint_blocked_scar_gets_no_pattern_breadth_warning(repo, capsys):
    """#532: the same for the pattern check, which counts a file by path or by
    content."""
    _shape_repo(repo, fillers=24)
    (repo / ".scars" / "0001-wide.fence.md").write_text(_shape_scar([("pattern", "x = 1")]))
    rc, data = _shape_lint(repo, capsys)
    assert _shape_msgs(data, "pattern anchor 'x = 1' matches")  # healthy: warned
    (repo / ".scars" / "0001-wide.fence.md").write_text(_shape_scar(
        [("pattern", "x = 1"), ("path", "")]))
    rc, data = _shape_lint(repo, capsys)
    assert rc == 1
    assert _shape_msgs(data, "path_anchors is present but")
    assert _shape_msgs(data, "pattern anchor 'x = 1' matches") == []


# --- the state link: doctor line and the one-time notice (#538) --------------
# A temp HOME with SCAR_STATE_DIR removed: the real ~/.scar and ~/.claude are
# never read or written.


@pytest.fixture
def linking_home(repo, tmp_path_factory, monkeypatch):
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("SCAR_STATE_DIR", raising=False)
    (home / ".claude").mkdir()  # an installed Claude Code: the link scheme applies
    return home


def _no_symlinks(monkeypatch):
    def refuse(*_a, **_k):
        raise OSError("symlinks are not available here")
    monkeypatch.setattr("os.symlink", refuse)


def test_doctor_shows_the_link_and_where_the_bytes_live(linking_home, capsys):
    assert main(["agent", "doctor"]) == 0
    out = capsys.readouterr().out
    legacy = linking_home / ".claude" / "scar-state"
    assert f"state: {linking_home / '.scar' / 'state'} -> {legacy} (linked)" in out


def test_doctor_shows_the_override(repo, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "elsewhere"))
    assert main(["agent", "doctor"]) == 0
    assert f"state: {tmp_path / 'elsewhere'} (override)" in capsys.readouterr().out


def test_doctor_shows_the_reason_and_steps_for_a_fallback(linking_home, monkeypatch, capsys):
    _no_symlinks(monkeypatch)
    assert main(["agent", "doctor"]) == 0
    out = capsys.readouterr().out
    legacy = linking_home / ".claude" / "scar-state"
    assert f"state: {legacy} (fallback: no-symlink" in out
    assert "SCAR_STATE_DIR" in out and "Developer Mode" in out


def test_doctor_reports_a_planted_link_that_points_elsewhere(linking_home, tmp_path, capsys):
    (linking_home / ".scar").mkdir()
    (linking_home / ".scar" / "state").symlink_to(tmp_path)
    assert main(["agent", "doctor"]) == 0
    out = capsys.readouterr().out
    assert "(fallback: foreign-link" in out and str(tmp_path) in out


def test_a_fallback_prints_its_notice_once_on_stderr(linking_home, monkeypatch, capsys):
    _no_symlinks(monkeypatch)
    assert main(["init"]) == 0
    first = capsys.readouterr()
    assert "~/.scar/state" in first.err and "SCAR_STATE_DIR" in first.err
    assert "~/.scar/state" not in first.out
    assert (linking_home / ".claude" / "scar-state" / "state-link-notice").exists()
    assert main(["status"]) == 0
    assert "~/.scar/state" not in capsys.readouterr().err


def test_a_working_link_prints_no_notice(linking_home, capsys):
    assert main(["init"]) == 0
    assert capsys.readouterr().err == ""


def test_a_machine_command_never_prints_the_notice(repo, linking_home, monkeypatch, capsys):
    _no_symlinks(monkeypatch)
    init_scars(repo)
    main(["inject", "--path", "x.py"])
    assert capsys.readouterr().err == ""
