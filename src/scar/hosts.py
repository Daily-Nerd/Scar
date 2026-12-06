"""Which agent hosts exist on this machine, and which channel already serves
each one. Pure detection: no writes, no prompts, no network (#303).

`present` is a filesystem or PATH fact about this machine, the same for hooks
and skills (#484); where a hook is written is a separate capability. `channel` is filled by
resolve_channels() from the installer's own ownership checks. A missing or
unreadable registry never counts as "plugin": missing is not a value.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal
from collections.abc import Mapping


@dataclass
class Host:
    name: str
    present: bool
    signal: str
    wirable: bool
    channel: str = "none"
    hint: str | None = None
    # Why a present, wirable host is still not a candidate right now. Scope is
    # a capability of the hook, not a fact about presence (#484).
    blocker: str | None = None


# Channel probes: (host name, installer, claude_dir, repo) -> channel or None.
# They are the one place a host's own ownership check is named; resolve_channels
# just calls whatever the spec carries.
def _probe_skill_settings(name, installer, claude_dir, repo):
    return "settings" if installer.skill_present(name) else None


def _probe_claude_skill(name, installer, claude_dir, repo):
    if claude_plugin_enabled(claude_dir):
        return "plugin"
    return _probe_skill_settings(name, installer, claude_dir, repo)


def _probe_claude_hooks(name, installer, claude_dir, repo):
    if claude_plugin_enabled(claude_dir):
        return "plugin"
    return "settings" if installer.claude_hooks_present() else None


def _probe_codex_hooks(name, installer, claude_dir, repo):
    return "settings" if installer.codex_hooks_present() else None


def _probe_cascade_hooks(name, installer, claude_dir, repo):
    if repo is not None and installer.cascade_hooks_present(repo):
        return "settings"
    return None


CODEX_HOME_ENV = "CODEX_HOME"

HookScope = Literal["home", "repo"]


@dataclass(frozen=True)
class HookLifecycle:
    """The installer functions that serve one host's hooks, by name.

    Names, not callables: hosts.py stays free of an installer import at module
    load, and run_hook() looks the attribute up at call time, so a patched
    installer function is the one that runs. A host whose `hook_scope` is
    "repo" gets the repo as first argument; every host's install and uninstall
    take `dry`, status takes nothing else.
    """
    install: str
    uninstall: str
    status: str


@dataclass(frozen=True)
class _Spec:
    """Everything the detector and the channel resolver know about one host.

    `present` is computed from the home-scoped install signals alone
    (`home_dirs`, or the directory named by the `home_env` variable when it is
    set and non-empty, or `binary` on PATH), identically for hooks and skills.
    `hook_scope` says where the hook config is written, "home" or "repo"; it
    gates candidacy, never presence. A host is hook-wirable exactly when it
    carries a `hook_channel` probe.
    """
    name: str
    home_dirs: tuple[str, ...]
    binary: str
    skill_ok: bool
    hook_scope: HookScope = "home"
    home_env: str | None = None
    hook_channel: Callable | None = None
    skill_channel: Callable = _probe_skill_settings
    hook_lifecycle: HookLifecycle | None = None
    # The probe for a plugin channel that can already serve this host: given
    # the host's config dir, is that plugin installed and enabled. None means
    # the host has no plugin channel at all, so `--force` has nothing to
    # override (#500). Claude Code is the only host with one today.
    plugin_enabled: Callable[[Path], bool] | None = None

    def __post_init__(self) -> None:
        if self.hook_scope not in ("home", "repo"):
            raise ValueError(f"{self.name}: unknown hook_scope {self.hook_scope!r}")
        if (self.hook_channel is None) != (self.hook_lifecycle is None):
            raise ValueError(f"{self.name}: hook_channel and hook_lifecycle "
                             "must be set together")

    @property
    def hook_ok(self) -> bool:
        return self.hook_channel is not None


_SPECS = (
    _Spec("claude", (".claude",), "claude", True,
          hook_channel=_probe_claude_hooks, skill_channel=_probe_claude_skill,
          hook_lifecycle=HookLifecycle("install", "uninstall", "status"),
          plugin_enabled=lambda claude_dir: claude_plugin_enabled(claude_dir)),
    _Spec("codex", (".codex",), "codex", True,
          home_env=CODEX_HOME_ENV, hook_channel=_probe_codex_hooks,
          hook_lifecycle=HookLifecycle("codex_install", "codex_uninstall",
                                       "codex_status")),
    _Spec("windsurf", (".codeium/windsurf",), "windsurf", True,
          hook_scope="repo", hook_channel=_probe_cascade_hooks,
          hook_lifecycle=HookLifecycle("cascade_install", "cascade_uninstall",
                                       "cascade_status")),
    _Spec("cursor", (".cursor",), "cursor", True),
    _Spec("opencode", (".config/opencode",), "opencode", True),
)

_NEEDS_REPO = "needs a git repo"


def hook_runtimes() -> tuple[str, ...]:
    """The `--runtime` names for hooks: every hook-wirable host, spec order."""
    return tuple(s.name for s in _SPECS if s.hook_ok)


def plugin_runtimes() -> tuple[str, ...]:
    """The hosts that have a plugin channel, spec order."""
    return tuple(s.name for s in _SPECS if s.plugin_enabled is not None)


def plugin_serves(name: str, claude_dir: Path) -> bool:
    """True when `name` has a plugin channel and it is installed and enabled.
    A host without one, or an unknown name, is False: nothing to refuse."""
    spec = next((s for s in _SPECS if s.name == name), None)
    return bool(spec and spec.plugin_enabled and spec.plugin_enabled(claude_dir))


def hook_call(spec: _Spec, kind: str, repo: Path, dry: bool) -> tuple[str, tuple, dict]:
    """The one calling convention for a host's lifecycle functions: (installer
    function name, positional args, keyword args). Repo first for a repo-scoped
    host, `dry=` for install and uninstall, nothing else for status."""
    lead = (repo,) if spec.hook_scope == "repo" else ()
    kwargs = {} if kind == "status" else {"dry": dry}
    return getattr(spec.hook_lifecycle, kind), lead, kwargs


def run_hook(name: str, kind: str, repo: Path, dry: bool) -> int:
    """Run one host's hook install, uninstall or status. KeyError when the
    host is unknown or has no hook wiring. The installer import is lazy."""
    from . import installer
    spec = next((s for s in _SPECS if s.name == name and s.hook_lifecycle), None)
    if spec is None:
        raise KeyError(name)
    fn_name, args, kwargs = hook_call(spec, kind, repo, dry)
    return getattr(installer, fn_name)(*args, **kwargs)


def repo_root(start: Path) -> Path | None:
    """The one answer to "which repo is this": the nearest ancestor of `start`
    (itself included) holding a `.git` entry, or None. It is a directory in a
    normal clone and a file in a linked worktree, so existence is the test.
    Stdlib only, no subprocess: detection runs on every install."""
    try:
        here = start.resolve()
    except OSError:
        return None
    for parent in (here, *here.parents):
        if (parent / ".git").exists():
            return parent
    return None


def _signal(spec: _Spec, home: Path, which_path: str, env: Mapping[str, str]) -> str:
    """The install signal for one host, or "" when none. Home-scoped only."""
    env_dir = env.get(spec.home_env) if spec.home_env else None
    cfgs = [Path(env_dir)] if env_dir else [home / rel for rel in spec.home_dirs]
    for cfg in cfgs:
        if cfg.is_dir():
            return str(cfg)
    if shutil.which(spec.binary, path=which_path):
        return f"{spec.binary} on PATH"
    return ""


def detect_hosts(
    home: Path,
    repo: Path | None,
    *,
    kind: str = "hook",
    path_env: str | None = None,
    env: Mapping[str, str] | None = None,
) -> list[Host]:
    """Pure: every input is an argument. `env` is the environment mapping the
    caller reads host variables from (the CLI passes os.environ); None means
    an empty one, so an ambient variable can never change a result."""
    environ = env if env is not None else {}
    which_path = path_env if path_env is not None else os.environ.get("PATH", "")
    found: list[Host] = []
    for spec in _SPECS:
        signal = _signal(spec, home, which_path, environ)
        wirable = spec.skill_ok if kind == "skill" else spec.hook_ok
        hint = None
        if not wirable:
            hint = (
                f"scar skill install for {spec.name} is not supported yet"
                if kind == "skill"
                else f"scar agent config {spec.name}"
            )
        blocker = None
        if kind != "skill" and spec.hook_scope == "repo" and not (
                repo is not None and repo_root(repo) is not None):
            blocker = _NEEDS_REPO
        found.append(Host(spec.name, bool(signal), signal, wirable, hint=hint, blocker=blocker))
    return found


def claude_plugin_enabled(claude_dir: Path, ref: str = "scar@scar") -> bool:
    """Installed in installed_plugins.json AND not explicitly disabled in
    settings.json enabledPlugins. Unreadable or missing means False: a
    missing registry never counts as "plugin"."""
    reg = claude_dir / "plugins" / "installed_plugins.json"
    try:
        plugins = json.loads(reg.read_text(encoding="utf-8")).get("plugins") or {}
    except (OSError, ValueError, AttributeError):
        return False
    if ref not in plugins:
        return False
    try:
        enabled = (json.loads((claude_dir / "settings.json").read_text(encoding="utf-8"))
                   .get("enabledPlugins") or {}).get(ref)
    except (OSError, ValueError, AttributeError):
        enabled = None
    return enabled is not False


def resolve_channels(
    found: list[Host], *, claude_dir: Path, repo: Path | None, kind: str = "hook"
) -> list[Host]:
    from . import installer  # lazy: installer binds paths at import

    specs = {s.name: s for s in _SPECS}
    for h in found:
        if not (h.present and h.wirable) or h.blocker:
            continue
        spec = specs[h.name]
        probe = spec.skill_channel if kind == "skill" else spec.hook_channel
        if probe is not None:
            h.channel = probe(h.name, installer, claude_dir, repo) or "none"
    return found


def render_table(found: list[Host]) -> str:
    lines = []
    for h in found:
        state = "present" if h.present else "absent"
        tail = f"channel={h.channel}" if h.wirable else f"not wirable, {h.hint}"
        if h.present and h.wirable and h.blocker:
            tail += f", {h.blocker}"
        line = f"{h.name:9} {state:8} {tail}"
        if h.present:
            line += f"  ({h.signal})"
        lines.append(line)
    return "\n".join(lines)


@dataclass
class Decision:
    """What a bare `install` should do. `outcome` carries the meaning; the
    `install` list alone cannot, because an empty list is the shape of three
    different answers (#502):

    - "install": write to `install` (never empty in this outcome).
    - "nothing_to_do": no host needs writing; a real success.
    - "declined": hosts were offered and the user answered no to all; their
      explicit answer is honored, so it is a success too.
    - "needs_choice": several hosts and no terminal to ask on; the command
      refused to guess and wrote nothing. The caller must not report success.
    """
    install: list[str]
    lines: list[str]
    outcome: Literal["install", "nothing_to_do", "declined", "needs_choice"]


def is_interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def ask_yes_no(question: str) -> bool:
    try:
        answer = input(f"{question} [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


def decide(found: list[Host], *, interactive: bool, all_flag: bool,
           ask: Callable[[str], bool], command: str) -> Decision:
    # Re-running install is the documented post-upgrade step: the installed
    # skill is a static copy and hooks re-bind the scar binary path, so a
    # host already served by `settings` must stay reachable through the
    # no-flag path. Only `plugin` takes a host out of the running: the
    # plugin channel is a different distribution entirely, not something
    # `scar hook`/`scar skill` writes over.
    candidates = [h for h in found
                  if h.present and h.wirable and not h.blocker and h.channel != "plugin"]
    plugin_served = [h for h in found if h.present and h.wirable and h.channel == "plugin"]
    lines = [f"{h.name}: already served by plugin, not asked" for h in plugin_served]
    lines += [f"{h.name}: {h.blocker}, not installed"
              for h in found if h.present and h.wirable and h.blocker]
    if not candidates:
        # An empty machine and a machine whose hosts are all served are two
        # different answers. Blaming the plugin when nothing was detected
        # sends the reader looking for a plugin that is not there.
        if not any(h.present for h in found):
            lines.append("nothing to install: no agent host detected on this machine")
        elif any(h.blocker for h in found if h.present and h.wirable):
            lines.append("nothing to install: every detected host is served by the "
                         "plugin, blocked (see above) or not wirable")
        else:
            lines.append("nothing to install: every detected host is served by "
                         "the plugin or not wirable")
        return Decision([], lines, "nothing_to_do")
    names = [h.name for h in candidates]
    if all_flag:
        return Decision(names, lines, "install")
    if interactive:
        chosen = []
        for h in candidates:
            question = (f"{h.name} is already wired, refresh?" if h.channel == "settings"
                       else f"wire {h.name}?")
            if ask(question):
                chosen.append(h.name)
        return Decision(chosen, lines, "install" if chosen else "declined")
    if len(candidates) == 1:
        only = candidates[0]
        if only.channel == "settings":
            lines.append(f"{only.name}: only host detected, refreshing without asking "
                         f"(no terminal to ask on)")
        else:
            lines.append(f"{only.name}: only unserved host detected, installing without asking "
                         f"(no terminal to ask on)")
        return Decision([only.name], lines, "install")
    lines.append("several hosts detected and no terminal to ask on; nothing written. Run one of:")
    lines.extend(f"  scar {command} install --runtime {n}" for n in names)
    lines.append(f"  scar {command} install --all")
    return Decision([], lines, "needs_choice")
