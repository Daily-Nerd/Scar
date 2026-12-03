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
from typing import Callable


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


@dataclass(frozen=True)
class _Spec:
    """Everything the detector and the channel resolver know about one host.

    `present` is computed from the home-scoped install signals alone
    (`home_dirs`, `binary` on PATH, `binary` inside `bin_dirs`), identically
    for hooks and skills. `hook_scope` says where the hook config is written:
    "home" or "repo"; it gates candidacy, never presence.
    """
    name: str
    home_dirs: tuple[str, ...]
    binary: str
    hook_ok: bool
    skill_ok: bool
    hook_scope: str = "home"
    bin_dirs: tuple[str, ...] = ()
    hook_channel: Callable | None = None
    skill_channel: Callable = _probe_skill_settings


_SPECS = (
    _Spec("claude", (".claude",), "claude", True, True,
          hook_channel=_probe_claude_hooks, skill_channel=_probe_claude_skill),
    _Spec("codex", (".codex",), "codex", True, True, hook_channel=_probe_codex_hooks),
    _Spec("windsurf", (".codeium/windsurf",), "windsurf", True, True,
          hook_scope="repo", bin_dirs=(".codeium/windsurf/bin",),
          hook_channel=_probe_cascade_hooks),
    _Spec("cursor", (".cursor",), "cursor", False, True),
    _Spec("opencode", (".config/opencode",), "opencode", False, True),
)

_NEEDS_REPO = "needs a git repo"


def in_git_repo(start: Path) -> bool:
    """Walk up from `start` looking for a `.git` entry. It is a directory in a
    normal clone and a file in a linked worktree, so existence is the test."""
    try:
        here = start.resolve()
    except OSError:
        return False
    for parent in (here, *here.parents):
        if (parent / ".git").exists():
            return True
    return False


def _signal(spec: _Spec, home: Path, which_path: str, home_dirs: tuple[str | Path, ...]) -> str:
    """The install signal for one host, or "" when none. Home-scoped only."""
    for rel in home_dirs:
        cfg = home / rel
        if cfg.is_dir():
            return str(cfg)
    if shutil.which(spec.binary, path=which_path):
        return f"{spec.binary} on PATH"
    for rel in spec.bin_dirs:
        exe = home / rel / spec.binary
        if exe.is_file() and os.access(exe, os.X_OK):
            return str(exe)
    return ""


def detect_hosts(
    home: Path,
    repo: Path | None,
    *,
    kind: str = "hook",
    path_env: str | None = None,
    dir_overrides: dict[str, Path] | None = None,
) -> list[Host]:
    """`dir_overrides` maps a host name to the config directory that replaces
    its `home_dirs` (codex honours $CODEX_HOME)."""
    which_path = path_env if path_env is not None else os.environ.get("PATH", "")
    overrides = dir_overrides or {}
    found: list[Host] = []
    for spec in _SPECS:
        dirs = (overrides[spec.name],) if spec.name in overrides else spec.home_dirs
        signal = _signal(spec, home, which_path, dirs)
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
                repo is not None and in_git_repo(repo)):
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
    install: list[str]
    lines: list[str]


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
        else:
            lines.append("nothing to install: every detected host is served by "
                         "the plugin or not wirable")
        return Decision([], lines)
    names = [h.name for h in candidates]
    if all_flag:
        return Decision(names, lines)
    if interactive:
        chosen = []
        for h in candidates:
            question = (f"{h.name} is already wired, refresh?" if h.channel == "settings"
                       else f"wire {h.name}?")
            if ask(question):
                chosen.append(h.name)
        return Decision(chosen, lines)
    if len(candidates) == 1:
        only = candidates[0]
        if only.channel == "settings":
            lines.append(f"{only.name}: only host detected, refreshing without asking "
                         f"(no terminal to ask on)")
        else:
            lines.append(f"{only.name}: only unserved host detected, installing without asking "
                         f"(no terminal to ask on)")
        return Decision([only.name], lines)
    lines.append("several hosts detected and no terminal to ask on; nothing written. Run one of:")
    lines.extend(f"  scar {command} install --runtime {n}" for n in names)
    lines.append(f"  scar {command} install --all")
    return Decision([], lines)
