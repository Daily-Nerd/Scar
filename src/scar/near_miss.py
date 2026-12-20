"""Classify an explicit Bash check without running it or retaining its words."""
from __future__ import annotations

import os
import shlex
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import NamedTuple

from .match import _path_anchor_overlaps


class CommandCheck(NamedTuple):
    command_class: str
    grade: str | None
    path_overlap_count: int


def _first_command(command: str) -> list[str]:
    """Only the first simple command. A redirection, a pipeline or another
    command must not donate a path to this one. Never evaluate shell text."""
    operators = "();<>|&\n"
    lexer = shlex.shlex(command, posix=True, punctuation_chars=operators)
    lexer.whitespace_split = True
    lexer.whitespace = " \t\r"
    words = []
    for word in lexer:
        if word and all(c in operators for c in word):
            break
        words.append(word)
    return words


def _command_class(tool: str, args: list[str]) -> str:
    if tool in ("rg", "grep", "git grep", "find", "fd"):
        return "search"
    if tool in ("cat", "head", "tail", "less") or (tool == "sed" and "-n" in args):
        return "read"
    if tool in ("scar check", "scar inject", "scar lint"):
        return "scar"
    return "other"


# Option values are not paths to check. In particular a glob, a search term
# and a sed script can all look exactly like a path anchor.
_TAKES_VALUE = {
    "-g", "--glob", "--iglob", "-t", "--type", "-T", "--type-not",
    "--include", "--exclude", "--exclude-dir", "--exclude-from", "--ignore-file",
    "-A", "-B", "-C", "-m", "--after-context", "--before-context", "--context",
    "--max-count", "--max-depth", "--color", "--content", "--command", "--diff",
    "--hook-event", "--top-k",
}


def _paths(tool: str, args: list[str]) -> Iterator[str]:
    if tool == "find":
        # Starting points end at the first expression (including -name).
        for arg in args:
            if arg.startswith("-") or arg in ("!", "("):
                break
            yield arg
        return

    needs_pattern = tool in ("rg", "grep", "git grep", "fd", "sed")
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
            elif flag in ("-e", "-f", "--regexp", "--file", "--expression"):
                if tool != "fd":  # fd -e takes an extension, not the search term
                    needs_pattern = False
                if not eq:
                    next(rest, None)
            elif not eq and (flag in _TAKES_VALUE or
                             (tool in ("head", "tail") and flag in ("-n", "-c", "--lines", "--bytes"))):
                next(rest, None)
        elif needs_pattern:
            needs_pattern = False
        else:
            yield arg


def classify_command(command: str, path_anchors: Sequence[str], *scar_patterns: str,
                     root: Path = Path("."), cwd: Path | None = None) -> CommandCheck:
    """Grade one command against one scar. Sources are literal strings, never
    regexes to run against the command. A literal echo wins a tie. Paths are
    lexical: no filesystem probes, glob expansion or symlink resolution."""
    try:
        words = _first_command(command)
    except ValueError:  # shlex: unterminated quoting or a dangling escape
        words = []
    if not words:
        return CommandCheck("unparsed", None, 0)
    tool, *args = words
    if tool in ("git", "scar") and args:
        tool += " " + args.pop(0)
    kind = _command_class(tool, args)
    count = 0
    if kind != "other" and path_anchors:
        for path in _paths(tool, args):
            if not path or path == "-":
                continue
            absolute = Path(os.path.normpath((cwd or root) / path))
            try:
                rel = absolute.relative_to(root).as_posix()
            except ValueError:
                continue
            if rel != ".." and not rel.startswith("../") and any(
                    _path_anchor_overlaps(anchor, rel) for anchor in path_anchors):
                count += 1
    echo = any(source and source in command for source in scar_patterns)
    return CommandCheck(kind, "echo" if echo else "area_check" if count else None, count)
