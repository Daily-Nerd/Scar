import json
from pathlib import Path

import pytest

from scar import hosts


def _bin(tmp_path: Path, name: str) -> Path:
    d = tmp_path / "bin"
    d.mkdir(exist_ok=True)
    f = d / name
    f.write_text("#!/bin/sh\n", encoding="utf-8")
    f.chmod(0o755)
    return d


def _nobin(tmp_path: Path) -> str:
    d = tmp_path / "nobin"
    d.mkdir(exist_ok=True)
    return str(d)


def test_detect_hosts_reports_every_known_host_absent_on_empty_home(tmp_path):
    found = hosts.detect_hosts(tmp_path, None, path_env=_nobin(tmp_path))
    assert [h.name for h in found] == ["claude", "codex", "windsurf", "cursor", "opencode"]
    assert all(not h.present for h in found)
    assert all(h.channel == "none" for h in found)


def test_config_dir_counts_as_present(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".config" / "opencode").mkdir(parents=True)
    by = {h.name: h for h in hosts.detect_hosts(tmp_path, None, path_env=_nobin(tmp_path))}
    assert by["claude"].present and by["claude"].signal == str(tmp_path / ".claude")
    assert by["opencode"].present
    assert not by["codex"].present


def test_binary_on_path_counts_as_present(tmp_path):
    bindir = _bin(tmp_path, "codex")
    by = {h.name: h for h in hosts.detect_hosts(tmp_path, None, path_env=str(bindir))}
    assert by["codex"].present and by["codex"].signal == "codex on PATH"


def test_codex_home_env_is_spec_data_shared_with_the_installer(tmp_path, monkeypatch):
    from scar import installer
    custom = tmp_path / "elsewhere"
    custom.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(custom))
    by = {h.name: h for h in hosts.detect_hosts(
        tmp_path, None, path_env=_nobin(tmp_path), env={"CODEX_HOME": str(custom)})}
    assert by["codex"].present and by["codex"].signal == str(custom)
    assert installer.codex_home() == custom


def test_empty_codex_home_env_falls_back_to_the_home_dir(tmp_path, monkeypatch):
    (tmp_path / ".codex").mkdir()
    by = {h.name: h for h in hosts.detect_hosts(
        tmp_path, None, path_env=_nobin(tmp_path), env={"CODEX_HOME": ""})}
    assert by["codex"].signal == str(tmp_path / ".codex")


def _git_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    return repo


def _spec_fixture(tmp_path: Path, spec, how: str) -> tuple[Path, str]:
    """A fake home plus PATH where `spec`'s host is installed in exactly one
    way: `how` is "none", "config_dir" or "path_binary".
    Everything is derived from the spec row, so a new host is covered the day
    it is added to the table."""
    home = tmp_path / f"home-{spec.name}-{how}"
    home.mkdir()
    path_env = _nobin(tmp_path)
    if how == "config_dir":
        (home / spec.home_dirs[0]).mkdir(parents=True)
    elif how == "path_binary":
        path_env = str(_bin(tmp_path, spec.binary))
    return home, path_env


def _hows(spec) -> list[str]:
    return ["none", "config_dir", "path_binary"]


def test_present_means_installed_here_for_every_host_and_kind(tmp_path):
    # Invariant 1. Presence is a home-scoped fact: the same fixture must give
    # the same answer for kind="hook" and kind="skill", whether or not the
    # cwd is a git repo, and the answer must be what the fixture installed.
    loose = tmp_path / "loose"
    loose.mkdir()
    repo = _git_repo(tmp_path)
    for spec in hosts._SPECS:
        for how in _hows(spec):
            home, path_env = _spec_fixture(tmp_path, spec, how)
            seen = set()
            for kind in ("hook", "skill"):
                for where in (None, loose, repo):
                    by = {h.name: h for h in hosts.detect_hosts(
                        home, where, kind=kind, path_env=path_env)}
                    seen.add(by[spec.name].present)
            assert seen == {how != "none"}, (spec.name, how, seen)


def test_windsurf_config_dir_without_path_binary_is_present_for_both_kinds(tmp_path):
    # The reported case: ~/.codeium/windsurf exists, nothing on PATH.
    home = tmp_path / "home"
    (home / ".codeium" / "windsurf").mkdir(parents=True)
    for kind in ("hook", "skill"):
        by = {h.name: h for h in hosts.detect_hosts(
            home, _git_repo(tmp_path), kind=kind, path_env=_nobin(tmp_path))}
        assert by["windsurf"].present, kind


def test_repo_scoped_host_inside_git_repo_is_a_candidate(tmp_path):
    home = tmp_path / "home"
    (home / ".codeium" / "windsurf").mkdir(parents=True)
    found = hosts.detect_hosts(home, _git_repo(tmp_path), path_env=_nobin(tmp_path))
    by = {h.name: h for h in found}
    assert by["windsurf"].present and by["windsurf"].blocker is None
    d = hosts.decide(found, interactive=False, all_flag=True,
                     ask=lambda q: False, command="hook")
    assert d.install == ["windsurf"]


def test_repo_scoped_host_outside_git_repo_is_present_but_not_a_candidate(tmp_path):
    home = tmp_path / "home"
    (home / ".codeium" / "windsurf").mkdir(parents=True)
    loose = tmp_path / "loose"
    loose.mkdir()
    for where in (loose, None):
        found = hosts.detect_hosts(home, where, path_env=_nobin(tmp_path))
        by = {h.name: h for h in found}
        assert by["windsurf"].present
        assert by["windsurf"].blocker == "needs a git repo"
        assert "needs a git repo" in hosts.render_table(found)
        d = hosts.decide(found, interactive=False, all_flag=True,
                         ask=lambda q: False, command="hook")
        assert d.install == []
        assert any("needs a git repo" in line for line in d.lines)


def test_scope_only_blocks_hook_candidacy_never_skills(tmp_path):
    home = tmp_path / "home"
    (home / ".codeium" / "windsurf").mkdir(parents=True)
    loose = tmp_path / "loose"
    loose.mkdir()
    by = {h.name: h for h in hosts.detect_hosts(
        home, loose, kind="skill", path_env=_nobin(tmp_path))}
    assert by["windsurf"].present and by["windsurf"].blocker is None


def test_blocked_host_is_never_given_a_channel(tmp_path, monkeypatch):
    from scar import installer
    claude = tmp_path / "home" / ".claude"
    claude.mkdir(parents=True)
    (tmp_path / "home" / ".codeium" / "windsurf").mkdir(parents=True)
    loose = tmp_path / "loose"
    loose.mkdir()
    monkeypatch.setattr(installer, "cascade_hooks_present", lambda r: True)
    found = hosts.detect_hosts(tmp_path / "home", loose, path_env=_nobin(tmp_path))
    by = {h.name: h for h in hosts.resolve_channels(found, claude_dir=claude, repo=loose)}
    assert by["windsurf"].channel == "none"


def test_host_scope_is_data_not_a_name_branch():
    scopes = {s.name: s.hook_scope for s in hosts._SPECS}
    assert scopes["windsurf"] == "repo"
    assert {scopes[n] for n in ("claude", "codex", "cursor", "opencode")} == {"home"}
    assert set(scopes.values()) <= {"home", "repo"}


def test_a_repo_windsurf_dir_alone_is_not_an_installed_host(tmp_path):
    # Invariant 1: a committed .windsurf/ proves a teammate uses Windsurf,
    # not that it is installed on this machine.
    repo = _git_repo(tmp_path)
    (repo / ".windsurf").mkdir()
    by = {h.name: h for h in hosts.detect_hosts(tmp_path / "home", repo, path_env=_nobin(tmp_path))}
    assert not by["windsurf"].present


def test_windsurf_accepts_a_worktree_dot_git_file(tmp_path):
    # A linked worktree's .git is a file, not a directory.
    home = tmp_path / "home"
    (home / ".codeium" / "windsurf").mkdir(parents=True)
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text("gitdir: /elsewhere/.git/worktrees/wt\n", encoding="utf-8")
    by = {h.name: h for h in hosts.detect_hosts(home, wt, path_env=_nobin(tmp_path))}
    assert by["windsurf"].present and by["windsurf"].blocker is None


def test_repo_root_none_when_resolve_raises_oserror(tmp_path, monkeypatch):
    # A path that cannot be resolved (e.g. a symlink loop) must read as "not
    # a git repo", not blow up the caller.
    def _boom(self):
        raise OSError("symlink loop")
    monkeypatch.setattr(Path, "resolve", _boom)
    assert hosts.repo_root(tmp_path) is None


def test_wirable_and_hints_for_hook_kind(tmp_path):
    by = {h.name: h for h in hosts.detect_hosts(tmp_path, None, path_env=_nobin(tmp_path))}
    assert by["claude"].wirable and by["codex"].wirable and by["windsurf"].wirable
    assert not by["cursor"].wirable and by["cursor"].hint == "scar agent config cursor"
    assert not by["opencode"].wirable and by["opencode"].hint == "scar agent config opencode"


def test_skill_kind_wires_every_known_host(tmp_path):
    # Superseded by Task 3: codex, cursor, opencode and windsurf all gained a
    # real skill destination, so none of them carries the "not supported
    # yet" hint under kind="skill" any more (that test used to assert codex
    # was the exception; now claude is not).
    by = {h.name: h for h in hosts.detect_hosts(tmp_path, None, kind="skill", path_env=_nobin(tmp_path))}
    for name in ("claude", "codex", "windsurf", "cursor", "opencode"):
        assert by[name].wirable, name
        assert by[name].hint is None, name


def test_skill_kind_marks_the_new_hosts_wirable(tmp_path):
    home = tmp_path
    for rel in (".claude", ".codex", ".cursor", ".config/opencode",
                ".codeium/windsurf"):
        (home / rel).mkdir(parents=True)

    found = {h.name: h for h in hosts.detect_hosts(home, None, kind="skill",
                                                   path_env="")}

    for name in ("claude", "codex", "cursor", "opencode", "windsurf"):
        assert found[name].present is True, name
        assert found[name].wirable is True, name


def test_windsurf_skill_detection_is_home_scoped(tmp_path):
    home = tmp_path
    (home / ".codeium" / "windsurf").mkdir(parents=True)

    found = {h.name: h for h in hosts.detect_hosts(home, None, kind="skill",
                                                   path_env="")}

    assert found["windsurf"].present is True
    assert str(home / ".codeium" / "windsurf") in found["windsurf"].signal


def test_windsurf_skill_present_via_path_with_no_repo_and_no_home_dir(tmp_path):
    # Presence never depends on the repo: with no ~/.codeium/windsurf
    # directory and repo=None, the binary alone marks windsurf present.
    bindir = _bin(tmp_path, "windsurf")
    found = {h.name: h for h in hosts.detect_hosts(tmp_path, None, kind="skill",
                                                   path_env=str(bindir))}
    assert found["windsurf"].present is True
    assert found["windsurf"].signal == "windsurf on PATH"


def test_render_table_one_line_per_host(tmp_path):
    (tmp_path / ".claude").mkdir()
    out = hosts.render_table(hosts.detect_hosts(tmp_path, None, path_env=_nobin(tmp_path)))
    lines = out.splitlines()
    assert len(lines) == 5
    assert lines[0].startswith("claude")
    assert "present" in lines[0] and "channel=none" in lines[0]
    assert "absent" in lines[1]
    assert "scar agent config cursor" in lines[3]


def _registry(claude_dir: Path, *, installed: bool = True, enabled: bool | None = None):
    plugins = claude_dir / "plugins"
    plugins.mkdir(parents=True, exist_ok=True)
    reg = {"version": 2, "plugins": {"scar@scar": [{"scope": "user"}]} if installed else {}}
    (plugins / "installed_plugins.json").write_text(json.dumps(reg), encoding="utf-8")
    if enabled is not None:
        (claude_dir / "settings.json").write_text(
            json.dumps({"enabledPlugins": {"scar@scar": enabled}}), encoding="utf-8")


def test_plugin_enabled_requires_registry_entry(tmp_path):
    claude = tmp_path / ".claude"
    assert hosts.claude_plugin_enabled(claude) is False
    _registry(claude, installed=True)
    assert hosts.claude_plugin_enabled(claude) is True


def test_plugin_explicitly_disabled_is_off(tmp_path):
    claude = tmp_path / ".claude"
    _registry(claude, installed=True, enabled=False)
    assert hosts.claude_plugin_enabled(claude) is False


def test_unreadable_registry_is_not_plugin(tmp_path):
    claude = tmp_path / ".claude"
    (claude / "plugins").mkdir(parents=True)
    (claude / "plugins" / "installed_plugins.json").write_text("{not json", encoding="utf-8")
    assert hosts.claude_plugin_enabled(claude) is False


def test_plugin_enabled_false_when_registry_lists_other_plugin(tmp_path):
    # A readable registry that simply does not mention scar@scar is still a
    # "no plugin" answer, not an error path.
    claude = tmp_path / ".claude"
    plugins = claude / "plugins"
    plugins.mkdir(parents=True)
    reg = {"version": 2, "plugins": {"other@other": [{"scope": "user"}]}}
    (plugins / "installed_plugins.json").write_text(json.dumps(reg), encoding="utf-8")
    assert hosts.claude_plugin_enabled(claude) is False


def test_resolve_channels_marks_plugin_then_settings(tmp_path, monkeypatch):
    from scar import installer
    claude = tmp_path / ".claude"
    claude.mkdir()
    monkeypatch.setattr(installer, "CLAUDE_DIR", claude)
    monkeypatch.setattr(installer, "SETTINGS", claude / "settings.json")
    found = hosts.detect_hosts(tmp_path, None, path_env=str(tmp_path))
    by = {h.name: h for h in hosts.resolve_channels(found, claude_dir=claude, repo=None)}
    assert by["claude"].channel == "none"
    _registry(claude, installed=True)
    by = {h.name: h for h in hosts.resolve_channels(found, claude_dir=claude, repo=None)}
    assert by["claude"].channel == "plugin"


def test_resolve_channels_settings_when_hooks_owned(tmp_path, monkeypatch):
    from scar import installer
    claude = tmp_path / ".claude"
    claude.mkdir()
    monkeypatch.setattr(installer, "CLAUDE_DIR", claude)
    monkeypatch.setattr(installer, "SETTINGS", claude / "settings.json")
    monkeypatch.setattr(installer, "claude_hooks_present", lambda: True)
    found = hosts.detect_hosts(tmp_path, None, path_env=str(tmp_path))
    by = {h.name: h for h in hosts.resolve_channels(found, claude_dir=claude, repo=None)}
    assert by["claude"].channel == "settings"


def test_resolve_channels_settings_for_codex_when_hooks_owned(tmp_path, monkeypatch):
    from scar import installer
    claude = tmp_path / ".claude"
    claude.mkdir()
    codex_dir = tmp_path / "codexhome"
    codex_dir.mkdir()
    monkeypatch.setattr(installer, "CLAUDE_DIR", claude)
    monkeypatch.setattr(installer, "SETTINGS", claude / "settings.json")
    monkeypatch.setattr(installer, "codex_hooks_present", lambda: True)
    found = hosts.detect_hosts(tmp_path, None, path_env=str(tmp_path),
                               env={"CODEX_HOME": str(codex_dir)})
    by = {h.name: h for h in hosts.resolve_channels(found, claude_dir=claude, repo=None)}
    assert by["codex"].channel == "settings"


def test_resolve_channels_settings_for_windsurf_when_hooks_owned(tmp_path, monkeypatch):
    from scar import installer
    claude = tmp_path / ".claude"
    claude.mkdir()
    repo = _git_repo(tmp_path)
    (tmp_path / ".codeium" / "windsurf").mkdir(parents=True)
    monkeypatch.setattr(installer, "CLAUDE_DIR", claude)
    monkeypatch.setattr(installer, "SETTINGS", claude / "settings.json")
    monkeypatch.setattr(installer, "cascade_hooks_present", lambda r: True)
    found = hosts.detect_hosts(tmp_path, repo, path_env=str(tmp_path))
    by = {h.name: h for h in hosts.resolve_channels(found, claude_dir=claude, repo=repo)}
    assert by["windsurf"].channel == "settings"


def _host(name, present=True, wirable=True, channel="none"):
    return hosts.Host(name, present, "sig" if present else "", wirable, channel)


def test_all_flag_installs_every_unserved_and_refreshes_settings_hosts():
    # Re-running install is the documented post-upgrade step: a host already
    # served by `settings` is still a candidate, only `plugin` excludes one.
    found = [_host("claude"), _host("codex"), _host("windsurf", channel="settings"),
             _host("cursor", wirable=False)]
    d = hosts.decide(found, interactive=False, all_flag=True, ask=lambda q: False, command="hook")
    assert d.install == ["claude", "codex", "windsurf"]


def test_no_tty_single_candidate_installs_and_says_why():
    found = [_host("claude"), _host("codex", present=False)]
    d = hosts.decide(found, interactive=False, all_flag=False, ask=lambda q: False, command="hook")
    assert d.install == ["claude"]
    assert any("only unserved host" in ln and "claude" in ln for ln in d.lines)


def test_no_tty_single_settings_served_candidate_refreshes():
    # A host already wired by `settings` is not "unserved" any more, so the
    # explanatory line must say refreshing, not installing.
    found = [_host("claude", channel="settings"), _host("codex", present=False)]
    d = hosts.decide(found, interactive=False, all_flag=False, ask=lambda q: False, command="hook")
    assert d.install == ["claude"]
    assert any("refreshing" in ln and "claude" in ln for ln in d.lines)
    assert not any("installing" in ln for ln in d.lines)


def test_no_tty_several_candidates_installs_nothing_and_prints_commands():
    found = [_host("claude"), _host("codex")]
    d = hosts.decide(found, interactive=False, all_flag=False, ask=lambda q: False, command="hook")
    assert d.install == []
    joined = "\n".join(d.lines)
    assert "scar hook install --runtime claude" in joined
    assert "scar hook install --runtime codex" in joined
    assert "scar hook install --all" in joined


def test_no_tty_zero_candidates_reports_served_hosts():
    found = [_host("claude", channel="plugin")]
    d = hosts.decide(found, interactive=False, all_flag=False, ask=lambda q: False, command="hook")
    assert d.install == []
    assert any("plugin" in ln for ln in d.lines)
    assert any("every detected host is served by the plugin or not wirable" in ln
               for ln in d.lines)


def test_no_host_present_at_all_says_so_instead_of_blaming_the_plugin():
    # Every host absent is a different situation from "detected but not a
    # candidate", and the plugin line reads as nonsense for it.
    found = [_host("claude", present=False), _host("codex", present=False)]
    d = hosts.decide(found, interactive=False, all_flag=False, ask=lambda q: False, command="hook")
    assert d.install == []
    assert d.lines == ["nothing to install: no agent host detected on this machine"]


def test_present_but_unwirable_host_is_not_the_no_host_message():
    found = [_host("cursor", wirable=False)]
    d = hosts.decide(found, interactive=False, all_flag=False, ask=lambda q: False, command="hook")
    assert d.lines == [
        "nothing to install: every detected host is served by the plugin or not wirable"]


def test_tty_asks_once_per_candidate_default_no():
    asked = []
    def ask(q):
        asked.append(q)
        return "codex" in q
    # windsurf is settings-served, still a candidate, so it is asked too.
    found = [_host("claude"), _host("codex"), _host("windsurf", channel="settings")]
    d = hosts.decide(found, interactive=True, all_flag=False, ask=ask, command="hook")
    assert len(asked) == 3
    assert d.install == ["codex"]


def test_tty_asks_refresh_question_for_settings_served_candidate():
    asked = []
    found = [_host("claude", channel="settings")]
    d = hosts.decide(found, interactive=True, all_flag=False,
                      ask=lambda q: asked.append(q) or True, command="hook")
    assert asked == ["claude is already wired, refresh?"]
    assert d.install == ["claude"]


def test_ask_yes_no_defaults_to_no(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    assert hosts.ask_yes_no("wire claude?") is False
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    assert hosts.ask_yes_no("wire claude?") is True


def test_ask_yes_no_false_when_input_raises_eof(monkeypatch):
    def _boom(prompt):
        raise EOFError
    monkeypatch.setattr("builtins.input", _boom)
    assert hosts.ask_yes_no("wire claude?") is False


def test_is_interactive_requires_both_streams(monkeypatch):
    import sys
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False)
    assert hosts.is_interactive() is False


def test_tty_zero_candidates_served_only_reports_and_never_asks():
    asked = []
    found = [_host("claude", channel="plugin")]
    d = hosts.decide(found, interactive=True, all_flag=False,
                      ask=lambda q: asked.append(q) or True, command="hook")
    assert d.install == []
    assert asked == []
    assert any("nothing to install" in ln for ln in d.lines)


def test_tty_zero_candidates_completely_empty_reports_and_never_asks():
    asked = []
    d = hosts.decide([], interactive=True, all_flag=False,
                      ask=lambda q: asked.append(q) or True, command="hook")
    assert d.install == []
    assert asked == []
    assert d.lines == ["nothing to install: no agent host detected on this machine"]


def test_all_flag_zero_candidates_reports_and_installs_nothing():
    found = [_host("claude", channel="plugin")]
    d = hosts.decide(found, interactive=False, all_flag=True, ask=lambda q: False, command="hook")
    assert d.install == []
    assert any("nothing to install" in ln for ln in d.lines)



def test_nested_cwd_counts_as_inside_the_git_repo(tmp_path, monkeypatch):
    # repo_root walks up; checking only the cwd would block every subdir.
    from scar import installer
    home = tmp_path / "home"
    (home / ".codeium" / "windsurf").mkdir(parents=True)
    nested = _git_repo(tmp_path) / "src" / "pkg"
    nested.mkdir(parents=True)
    by = {h.name: h for h in hosts.detect_hosts(home, nested, path_env=_nobin(tmp_path))}
    assert by["windsurf"].present and by["windsurf"].blocker is None
    monkeypatch.setattr(installer, "find_scar", lambda: "/stable/bin/scar")
    assert installer.cascade_install(nested) == 0
    root = nested.parents[1]
    assert (root / ".windsurf" / "hooks.json").is_file()
    assert not (nested / ".windsurf").exists()


def test_unknown_hook_scope_is_refused_at_construction():
    import pytest
    with pytest.raises(ValueError):
        hosts._Spec("x", (".x",), "x", True, hook_scope="repos")
    for ok in ("home", "repo"):
        assert hosts._Spec("x", (".x",), "x", True, hook_scope=ok).hook_scope == ok


def test_hook_wirability_follows_the_hook_channel_probe():
    for spec in hosts._SPECS:
        assert spec.hook_ok is (spec.hook_channel is not None), spec.name


def test_summary_names_a_blocked_host_instead_of_calling_it_unwirable(tmp_path):
    home = tmp_path / "home"
    (home / ".codeium" / "windsurf").mkdir(parents=True)
    loose = tmp_path / "loose"
    loose.mkdir()
    found = hosts.detect_hosts(home, loose, path_env=_nobin(tmp_path))
    d = hosts.decide(found, interactive=False, all_flag=False,
                     ask=lambda q: False, command="hook")
    assert d.install == []
    assert d.lines == [
        "windsurf: needs a git repo, not installed",
        "nothing to install: every detected host is served by the plugin, "
        "blocked (see above) or not wirable",
    ]


def test_repo_root_is_the_one_owner_of_which_repo_this_is(tmp_path):
    repo = _git_repo(tmp_path)
    nested = repo / "src" / "pkg"
    nested.mkdir(parents=True)
    assert hosts.repo_root(repo) == repo.resolve()
    assert hosts.repo_root(nested) == repo.resolve()
    loose = tmp_path / "loose"
    loose.mkdir()
    assert hosts.repo_root(loose) is None


def test_repo_root_of_a_linked_worktree_is_the_worktree_root(tmp_path):
    wt = tmp_path / "wt"
    (wt / "deep").mkdir(parents=True)
    (wt / ".git").write_text("gitdir: /elsewhere/.git/worktrees/wt\n", encoding="utf-8")
    assert hosts.repo_root(wt / "deep") == wt.resolve()


def test_detection_depends_only_on_the_env_argument(tmp_path, monkeypatch):
    # The environment is an injected input like `home` and `path_env`: an
    # ambient CODEX_HOME must neither leak in nor be needed.
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    ambient = tmp_path / "ambient"
    ambient.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(ambient))
    kw = dict(path_env=_nobin(tmp_path))
    with_env = {h.name: h for h in hosts.detect_hosts(
        tmp_path, None, env={"CODEX_HOME": str(elsewhere)}, **kw)}
    without = {h.name: h for h in hosts.detect_hosts(tmp_path, None, env={}, **kw)}
    default = {h.name: h for h in hosts.detect_hosts(tmp_path, None, **kw)}
    assert with_env["codex"].signal == str(elsewhere)
    assert not without["codex"].present
    assert not default["codex"].present


# --- hook lifecycle comes from the spec (#490) ---------------------------------

def _hook_specs():
    return [s for s in hosts._SPECS if s.hook_ok]


def test_every_hook_wirable_host_has_a_full_lifecycle_in_the_installer():
    from scar import installer
    wirable = _hook_specs()
    # Intentional canary: adding or dropping a hook host should be a conscious
    # edit of this list, next to the spec row that causes it.
    assert [s.name for s in wirable] == ["claude", "codex", "windsurf"]
    for spec in wirable:
        lc = spec.hook_lifecycle
        assert lc is not None, spec.name
        for fn in (lc.install, lc.uninstall, lc.status):
            assert callable(getattr(installer, fn)), (spec.name, fn)


def test_a_host_without_hook_wiring_has_no_lifecycle():
    for spec in hosts._SPECS:
        assert (spec.hook_lifecycle is not None) is spec.hook_ok, spec.name


def test_a_spec_row_with_a_hook_probe_but_no_lifecycle_is_refused():
    import pytest
    with pytest.raises(ValueError):
        hosts._Spec("x", (".x",), "x", True, hook_channel=lambda *a: None)
    with pytest.raises(ValueError):
        hosts._Spec("x", (".x",), "x", True,
                    hook_lifecycle=hosts.HookLifecycle("a", "b", "c"))


def test_runtime_choices_are_derived_from_the_spec():
    assert hosts.hook_runtimes() == tuple(s.name for s in _hook_specs())


def test_the_hook_parser_offers_exactly_the_spec_runtimes():
    import argparse
    from scar import cli
    parser = cli.build_parser()
    subs = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    rt = next(a for a in subs.choices["hook"]._actions if "--runtime" in a.option_strings)
    assert tuple(rt.choices) == hosts.hook_runtimes()


def test_run_hook_dispatches_each_kind_through_the_spec(monkeypatch, tmp_path):
    from scar import installer
    calls = []
    for fn in ("install", "uninstall", "status", "codex_install", "codex_uninstall",
               "codex_status", "cascade_install", "cascade_uninstall", "cascade_status"):
        monkeypatch.setattr(installer, fn,
                            lambda *a, _n=fn, **k: calls.append((_n, a, k)) or 7)
    expect = {"claude": ("", ()), "codex": ("codex_", ()),
              "windsurf": ("cascade_", (tmp_path,))}
    for name, (prefix, lead) in expect.items():
        for kind in ("install", "uninstall", "status"):
            calls.clear()
            assert hosts.run_hook(name, kind, tmp_path, dry=True) == 7
            (fn, args, kw), = calls
            assert fn == prefix + kind and args == lead
            assert kw == ({"dry": True} if kind != "status" else {})


def test_run_hook_rejects_a_host_without_hook_wiring(tmp_path):
    import pytest
    with pytest.raises(KeyError):
        hosts.run_hook("cursor", "install", tmp_path, dry=False)


def test_lifecycle_calling_convention_binds_to_every_installer_function(tmp_path):
    import inspect
    from scar import installer
    for spec in _hook_specs():
        for kind in ("install", "uninstall", "status"):
            fn_name, args, kwargs = hosts.hook_call(spec, kind, tmp_path, True)
            sig = inspect.signature(getattr(installer, fn_name))
            sig.bind(*args, **kwargs)  # TypeError here = row does not fit
            assert (args == (tmp_path,)) is (spec.hook_scope == "repo"), spec.name
            assert kwargs == ({} if kind == "status" else {"dry": True}), spec.name


def test_a_row_whose_installer_functions_do_not_fit_the_convention_fails_to_bind(tmp_path):
    import inspect
    import pytest
    from scar import installer
    # codex_install takes no repo, but this fake row claims repo scope.
    bad = hosts._Spec("x", (".x",), "x", True, hook_scope="repo",
                      hook_channel=lambda *a: None,
                      hook_lifecycle=hosts.HookLifecycle(
                          "codex_install", "codex_uninstall", "codex_status"))
    fn_name, args, kwargs = hosts.hook_call(bad, "install", tmp_path, False)
    with pytest.raises(TypeError):
        inspect.signature(getattr(installer, fn_name)).bind(*args, **kwargs)


# --- Decision.outcome names what an empty install list means (#502) -----------

def test_decide_outcome_distinguishes_the_empty_install_cases():
    two = [_host("claude"), _host("codex")]
    kw = dict(all_flag=False, command="hook")
    assert hosts.decide(two, interactive=False, ask=lambda q: False, **kw).outcome == "needs_choice"
    assert hosts.decide(two, interactive=True, ask=lambda q: False, **kw).outcome == "declined"
    assert hosts.decide(two, interactive=True, ask=lambda q: True, **kw).outcome == "install"
    assert hosts.decide(two, interactive=False, all_flag=True, ask=lambda q: False,
                        command="hook").outcome == "install"
    assert hosts.decide([], interactive=False, ask=lambda q: False, **kw).outcome == "nothing_to_do"
    assert hosts.decide([_host("claude")], interactive=False, ask=lambda q: False,
                        **kw).outcome == "install"


# #500: the plugin channel is a property of the host spec. The refusal and the
# --force guard ask the spec, never the host name, so a synthetic host with a
# plugin probe behaves exactly like a real one.
@pytest.mark.parametrize("has_plugin", [True, False])
def test_plugin_policies_follow_the_spec_not_the_name(has_plugin, tmp_path, monkeypatch, capsys):
    from argparse import Namespace
    from scar import cli

    spec = hosts._Spec("fakehost", (".fakehost",), "fakehost", True,
                       plugin_enabled=(lambda d: True) if has_plugin else None)
    monkeypatch.setattr(hosts, "_SPECS", (*hosts._SPECS, spec))
    monkeypatch.setattr("scar.installer.CLAUDE_DIR", tmp_path / ".claude")

    assert ("fakehost" in hosts.plugin_runtimes()) is has_plugin
    assert hosts.plugin_serves("fakehost", tmp_path) is has_plugin

    guard = cli._lifecycle_flag_guard(
        Namespace(kind="install", runtime="fakehost", force=True, all=False))
    assert guard == (None if has_plugin else 2)
    assert ("--force applies to --runtime" in capsys.readouterr().out) is (not has_plugin)

    rc = cli._cmd_skill_lifecycle(Namespace(
        kind="install", runtime="fakehost", force=False, all=False, dry_run=True))
    out = capsys.readouterr().out
    assert ("fakehost: the scar-authoring skill is provided by the scar plugin" in out) is has_plugin
    if has_plugin:
        assert rc == 0


def test_plugin_serves_unknown_host_is_false(tmp_path):
    assert hosts.plugin_serves("nope", tmp_path) is False
