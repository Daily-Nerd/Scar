"""Classify an explicit Bash check without running it or logging its words."""
from __future__ import annotations

import os
import shlex
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from . import clock, firing_log
from .disposition import COMMAND, EDIT
from .match import MAX_ANCHOR_SCAN, _path_anchor_overlaps

WINDOW_SECONDS = 30 * 60


class RecentFiring(NamedTuple):
    seconds: int
    arm: str | None


def _prior_arms(row: dict) -> dict[int, str | None]:
    """A showing needs a shown id. A hidden match needs a valid assignment.
    A known nonexperimental showing is distinct from missing evidence."""
    ids = row.get("scar_ids")
    if not isinstance(ids, list):
        return {}
    entries = firing_log.holdout_entries(row)
    arms = {sid: None if entries is None else "none" for sid in ids if type(sid) is int}
    for sid, entry in (entries or {}).items():
        if sid in arms:
            arms[sid] = "treated" if entry and entry["arm"] == "treated" else None
        elif entry and entry["arm"] == "held_out":
            arms[sid] = "held_out"
    return arms


def recent_firings(rows: list[dict], *, repo: str, session_key: str,
                   edit_id: str | None, observed: frozenset[int], now: str) -> dict[int, RecentFiring]:
    """Elapsed time and arm from the latest distinct event for each scar.
    A one-liner is a showing too. Armedness and post-tool verdicts answer a
    different question. A duplicate channel cannot restart the clock (#250)."""
    recent: dict[int, RecentFiring] = {}
    calls: dict[tuple[str | int, int], RecentFiring] = {}
    checked_at = clock.parse_timestamp(now)
    if checked_at is None:
        raise ValueError("invalid check timestamp")
    for index, row in enumerate(rows):
        call = row.get("edit_id")
        if (row.get("repo") != repo or row.get("session_key") != session_key
                or row.get("anchor_kind") not in (EDIT, COMMAND)
                or row.get("verdict_observed") or (edit_id and call == edit_id)):
            continue
        fired_at = clock.parse_timestamp(row.get("ts"))
        if fired_at is None or fired_at > checked_at:
            continue
        age = int((checked_at - fired_at).total_seconds())
        for scar_id, arm in _prior_arms(row).items():
            if scar_id not in observed:
                continue
            # Keep the first delivery time even when a retry changes the
            # demotion. A second hook can still have shown a withheld rule.
            key = (call if isinstance(call, str) and call else index, scar_id)
            first = calls.setdefault(key, RecentFiring(age, arm))
            if first.arm != arm:
                calls[key] = RecentFiring(first.seconds, None)
    for (_, scar_id), prior in calls.items():
        # In append order, a later distinct call wins ties.
        if prior.seconds <= WINDOW_SECONDS and (
                scar_id not in recent or prior.seconds <= recent[scar_id].seconds):
            recent[scar_id] = prior
    return recent


class CommandCheck(NamedTuple):
    command_class: str
    grade: str | None
    path_overlap_count: int


@dataclass(frozen=True, repr=False)
class ParsedCommand:
    """Transient input shared by all observed scars in one hook. Never cached
    or serialized. Only the fields of CommandCheck can reach the writer."""
    command_class: str
    paths: tuple[str, ...]
    texts: tuple[str, ...]


_UNPARSED = ParsedCommand("unparsed", (), ())


def _first_command(command: str) -> list[str]:
    """Only the first simple command. A redirection, a pipeline or another
    command must not donate a path to this one. Never evaluate shell text."""
    # shlex's comment handling consumes the newline too. Give it only the
    # first line so a trailing comment cannot join two commands.
    operators = "();<>|&"
    lexer = shlex.shlex(command.partition("\n")[0], posix=True, punctuation_chars=operators)
    lexer.whitespace_split = True
    words = []
    for word in lexer:
        if word and all(c in operators for c in word):
            break
        words.append(word)
    return words


_CLASSES = {
    "rg": "search", "grep": "search", "git grep": "search", "find": "search", "fd": "search",
    "cat": "read", "head": "read", "tail": "read", "less": "read", "sed": "read",
    "scar check": "scar", "scar inject": "scar", "scar lint": "scar",
}


# Option values are not paths to check. In particular a glob, a search term
# and a sed script can all look exactly like a path anchor.
_CONTEXT_VALUES = {
    "-A", "-B", "-C", "-m", "--after-context", "--before-context", "--context",
    "--max-count",
}
_VALUES = {
    "rg": _CONTEXT_VALUES | {
        "-g", "--glob", "-G", "--glob-not", "--iglob", "-t", "--type", "-T", "--type-not",
        "-r", "--replace", "--ignore-file", "--type-add", "--type-clear", "-d", "--max-depth",
        "--color", "--colors", "--sort", "--sortr", "-j", "--threads", "-E", "--encoding",
        "--max-filesize", "-M", "--max-columns", "--engine", "--pre", "--pre-glob",
        "--dfa-size-limit", "--regex-size-limit", "--max-bytes", "--context-separator",
        "--field-context-separator", "--field-match-separator", "--path-separator",
        "--hostname-bin", "--hyperlink-format", "--in",
    },
    "grep": _CONTEXT_VALUES | {
        "--include", "--exclude", "--exclude-dir", "--exclude-from", "-d", "--directories",
        "-D", "--devices", "--binary-files", "--label", "--group-separator",
    },
    "git grep": _CONTEXT_VALUES | {"--max-depth", "--threads"},
    "head": {"-n", "-c", "--lines", "--bytes"},
    "tail": {"-n", "-c", "--lines", "--bytes", "-s", "--sleep-interval", "--pid"},
    "fd": {"-e", "--extension", "-t", "--type", "-d", "--max-depth", "-E", "--exclude"},
    "scar check": {"--content", "--diff", "--top-k"},
    "scar inject": {"--content", "--command", "--diff", "--top-k", "--hook-event"},
}


def _paths(tool: str, args: list[str]) -> Iterator[str]:
    if tool == "find":
        # Starting points end at the first expression (including -name).
        for arg in args:
            if arg.startswith("-") or arg in ("!", "("):
                break
            yield arg
        return

    accepts_pattern = tool in ("rg", "grep", "git grep", "sed")
    needs_pattern = accepts_pattern or tool == "fd"
    # Before a git grep separator, operands after the pattern are revisions.
    # A separator following flags alone still leaves the pattern to consume.
    git_separator = tool == "git grep" and "--" in args
    takes_value = _VALUES.get(tool, ())
    options = True
    rest = iter(args)
    for arg in rest:
        if options and arg == "--":
            options = False
        elif options and arg.startswith("-"):
            flag, eq, value = arg.partition("=")
            if flag == "--path" and tool == "scar inject":
                yield value if eq else next(rest, "")
            elif flag == "--files" and tool == "rg":
                needs_pattern = False
            elif accepts_pattern and (flag in ("--regexp", "--file", "--expression")
                                      or flag.startswith(("-e", "-f"))):
                needs_pattern = False
                if not eq and (len(flag) == 2 or flag.startswith("--")):
                    next(rest, None)
            elif flag in takes_value:
                if not eq:
                    next(rest, None)
        elif needs_pattern:
            needs_pattern = False
        elif tool != "scar inject" and not (git_separator and options):
            yield arg


def _relative_paths(paths: Iterator[str], root: Path, cwd: Path) -> Iterator[str]:
    """Lexical only: no filesystem probes, glob expansion or symlink resolution."""
    for path in paths:
        if not path or path == "-":
            continue
        absolute = Path(os.path.normpath(cwd / path))
        try:
            rel = absolute.relative_to(root).as_posix()
        except ValueError:
            continue
        if rel != ".." and not rel.startswith("../"):
            yield rel


def parse_command(command: str | Sequence[str], *, root: Path = Path("."),
                  cwd: Path | None = None) -> ParsedCommand:
    """Preserve argv boundaries. Only shell source goes through shlex, once
    per call. Never classify a truncated prefix as if it were a full command."""
    texts = (command,) if isinstance(command, str) else tuple(command)
    if sum(map(len, texts)) + len(texts) - 1 > MAX_ANCHOR_SCAN:
        return _UNPARSED
    try:
        words = _first_command(command) if isinstance(command, str) else list(command)
        if (len(words) >= 3 and os.path.basename(words[0]) in ("bash", "sh", "zsh")
                and words[1] in ("-c", "-lc")):
            words = _first_command(words[2])
    except ValueError:  # shlex: unterminated quoting or a dangling escape
        return _UNPARSED
    if not words:
        return _UNPARSED
    tool, args = os.path.basename(words[0]), words[1:]
    pinned = None
    if tool == "scar" and args:
        if args[0] == "--root" and len(args) >= 2:
            pinned, args = args[1], args[2:]
        elif args[0].startswith("--root="):
            pinned, args = args[0].partition("=")[2], args[1:]
    if tool in ("git", "scar") and args:
        tool += " " + args.pop(0)
    kind = _CLASSES.get(tool, "other")
    if tool == "sed" and ("-n" not in args or any(a.startswith("-i") for a in args)):
        kind = "other"
    if kind == "other":
        return ParsedCommand(kind, (), texts)
    base = cwd or root
    if pinned is not None:
        # --root selects both a store and the base of its relative paths.
        if not pinned or Path(os.path.normpath(base / pinned)) != root:
            return ParsedCommand(kind, (), texts)
        base = root
    if tool == "scar lint":
        return ParsedCommand(kind, (".",) if pinned else (), texts)
    paths = tuple(_relative_paths(_paths(tool, args), root, base))
    return ParsedCommand(kind, paths, texts)


def classify_command(command: str | Sequence[str] | ParsedCommand, path_anchors: Sequence[str],
                     *scar_patterns: str) -> CommandCheck:
    """Grade a command against one scar. A literal echo wins a tie. Sources
    are never executed as regexes against command text."""
    if not isinstance(command, ParsedCommand):
        command = parse_command(command)
    count = sum(any(_path_anchor_overlaps(anchor, path) for anchor in path_anchors)
                for path in command.paths)
    echo = any(source and source in text for source in scar_patterns for text in command.texts)
    grade = "echo" if echo else "area_check" if count else None
    return CommandCheck(command.command_class, grade, count)
