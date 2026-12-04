"""The hook CLI reaches every host through hosts.run_hook (#490): a spec row is
the only thing that decides which installer serves a host."""
import pytest

from scar import cli, hosts


@pytest.fixture
def calls(monkeypatch, tmp_path):
    log = []
    monkeypatch.setattr(hosts, "run_hook",
                        lambda name, kind, repo, dry: log.append((name, kind, dry)) or 0)
    # The claude plugin check reads the real ~/.claude; never let a test do that.
    monkeypatch.setattr(hosts, "claude_plugin_enabled", lambda *a, **k: False)
    monkeypatch.chdir(tmp_path)
    return log


@pytest.mark.parametrize("name", hosts.hook_runtimes())
@pytest.mark.parametrize("kind", ["install", "uninstall", "status"])
@pytest.mark.parametrize("dry", [True, False])
def test_runtime_reaches_run_hook_with_name_kind_and_dry(calls, name, kind, dry):
    argv = ["hook", kind, "--runtime", name] + (["--dry-run"] if dry else [])
    assert cli.main(argv) == 0
    assert calls == [(name, kind, dry)]


def _present(name):
    return hosts.Host(name, True, "x", True)


def test_install_all_reaches_run_hook_for_every_detected_host(calls, monkeypatch, tmp_path):
    names = list(hosts.hook_runtimes())
    monkeypatch.setattr(cli, "_detect", lambda kind: ([_present(n) for n in names], tmp_path))
    assert cli.main(["hook", "install", "--all"]) == 0
    assert calls == [(n, "install", False) for n in names]


def test_bare_install_reaches_run_hook_for_the_chosen_hosts(calls, monkeypatch, tmp_path):
    names = list(hosts.hook_runtimes())
    monkeypatch.setattr(cli, "_detect", lambda kind: ([_present(n) for n in names], tmp_path))
    monkeypatch.setattr(hosts, "is_interactive", lambda: True)
    monkeypatch.setattr(hosts, "ask_yes_no", lambda q: True)
    assert cli.main(["hook", "install", "--dry-run"]) == 0
    assert calls == [(n, "install", True) for n in names]


def test_a_failing_host_wins_the_exit_code(monkeypatch, tmp_path):
    names = list(hosts.hook_runtimes())
    monkeypatch.setattr(hosts, "run_hook", lambda name, kind, repo, dry: 3 if name == names[0] else 0)
    monkeypatch.setattr(cli, "_detect", lambda kind: ([_present(n) for n in names], tmp_path))
    assert cli.main(["hook", "install", "--all"]) == 3
