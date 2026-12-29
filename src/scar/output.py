"""3-way output dispatch for the human-facing read commands (Issue #78).

Each read command builds a structured data object, then routes it here:

1. machine channel     → ``json.dumps(data, indent=2)``, the stable machine contract.
2. ``sys.stdout.isatty()`` → the Rich renderer (Table/Panel/colour). Pretty path.
3. otherwise (piped / captured / non-tty) → the plain renderer, whose lines
   ``say`` writes straight to stdout, byte-for-byte what a bare print gave.

Critical invariant: Rich must NEVER run in the non-tty branch. Rich wraps and
truncates to ~80 cols, which would break the long-path substring assertions the
test suite (and CI consumers) rely on. The plain renderer is the source of truth
for non-tty; Rich is strictly additive on top of a real terminal.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any, Callable

# One shared console for every Rich-rendered surface, keeps width/colour policy
# in a single place. It is built on first use, not at import: scar.output is
# imported by modules the hook hot path reaches (installer), and the hot path
# stays stdlib-only. ``file`` is resolved lazily by Rich at print time, so tests
# that swap sys.stdout (capsys) still capture output; tests may also replace
# ``output.console`` outright.

def __getattr__(name: str) -> Any:
    if name == "console":
        from rich.console import Console

        globals()["console"] = Console()
        return globals()["console"]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _console() -> Any:
    return globals().get("console") or __getattr__("console")


def is_tty() -> bool:
    """True when stdout is an interactive terminal. Pulled out as a function so
    tests can monkeypatch the branch without faking a real tty."""
    return sys.stdout.isatty()


# --- A reader that leaves early (#551) ------------------------------------------
#
# A BrokenPipeError says that some pipe lost its reader, not which one. Only one
# from stdout means "head has seen enough"; from anything else it is a failure.
# So stdout itself is wrapped for the length of a command and marks its own.

CLOSED_READER_STATUS = 141  # 128 + SIGPIPE; 1 already means "findings"


class StdoutClosed(BrokenPipeError):
    """A write to stdout found its reader gone."""


class _Stdout:
    """``sys.stdout`` (or its ``.buffer``), remembering that the reader left.
    The memory matters: argparse, rich and `scar mcp` catch the error."""

    def __init__(self, stream: Any, owner: "_Stdout | None" = None) -> None:
        self._stream = stream
        self._owner = owner or self
        self.reader_gone = False

    def _call(self, name: str, *args: Any) -> Any:
        try:
            return getattr(self._stream, name)(*args)
        except BrokenPipeError as exc:
            self._owner.reader_gone = True
            raise StdoutClosed(*exc.args) from None

    def write(self, data: Any) -> Any:
        return self._call("write", data)

    def writelines(self, lines: Any) -> None:
        self._call("writelines", lines)

    def flush(self) -> None:
        self._call("flush")

    @property
    def buffer(self) -> "_Stdout":
        return _Stdout(self._stream.buffer, self._owner)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)

    def silence(self) -> None:
        """Point the dead descriptor at devnull: what is still buffered is
        flushed again at interpreter shutdown, which would complain."""
        try:
            stdout_fd = self._stream.fileno()  # first: it is what can be missing
            devnull = os.open(os.devnull, os.O_WRONLY)
            try:
                os.dup2(devnull, stdout_fd)
            finally:
                os.close(devnull)
        except (AttributeError, OSError, ValueError):
            pass  # no real descriptor behind it


def run_until_reader_leaves(command: Callable[[], int]) -> int:
    """Run one command; if the reader of stdout leaves (``| head``), end it
    quietly with CLOSED_READER_STATUS. ``sys.stdout`` is wrapped only for this
    call, and nothing else changes unless the reader did leave."""
    original = sys.stdout
    if original is None:
        return command()
    watched = _Stdout(original)
    sys.stdout = watched
    status = 0
    try:
        try:
            status = command()
        except SystemExit:  # --help, --version, usage errors
            watched.flush()
            raise
        watched.flush()  # small output is still buffered: fail here, not at exit
    except StdoutClosed:
        pass
    except SystemExit:  # rich and argparse exit on their own
        if not watched.reader_gone:
            raise
    finally:
        sys.stdout = original
        if watched.reader_gone:
            watched.silence()
    return CLOSED_READER_STATUS if watched.reader_gone else status


# --- Output channels (#481) ----------------------------------------------------
#
# Every subcommand declares once, where its subparser is registered, whether its
# output is for a person or for a machine (cli.Channel). ``main`` binds the
# resolved channel here for the length of the command, and this module refuses
# to cross it: ``say`` / ``show`` are the human writers, ``machine`` is the
# plain one that never touches rich (scar 0008). Unbound (a library caller, a
# test calling a handler directly) nothing is refused.

class ChannelError(RuntimeError):
    """A command wrote to the channel it did not declare."""


_bound: str | None = None


def bind(channel: str | None) -> None:
    """Set the channel of the running command ("human", "machine"), or None."""
    global _bound
    _bound = channel


def bound() -> str | None:
    return _bound


def _only(channel: str) -> None:
    if _bound is not None and _bound != channel:
        raise ChannelError(
            f"{channel} output written by a command bound to the {_bound} channel")


def machine(text: str = "", *, end: str = "\n") -> None:
    """Plain stdout for a machine reader (JSON, hook output, markdown a CI step
    parses). Never rich: no wrapping, no markup, no colour."""
    _only("machine")
    sys.stdout.write(text + end)


def diagnostic(text: str) -> None:
    """An advisory line for a person at a terminal, on stderr, on either channel
    (#494). It is neither output nor a refusal: stdout carries the contract and
    a consumer ignores stderr. Never stdout, never rich; nothing when there is
    no stderr. It records nothing: a caller that must keep the fact does that."""
    err = sys.stderr
    if err is not None:
        err.write(text + "\n")


def render(
    *,
    data: Any,
    tty: Callable[[], None],
    plain: Callable[[], None],
) -> None:
    """Dispatch one command's output the 3 ways. The machine branch is chosen
    only by the bound channel (``bind``), never by an argument: a caller that
    never bound one (a direct call from a test or a library) gets the human
    branches. ``data`` is the structured
    object (only consumed by the JSON branch); ``tty`` and ``plain`` are
    zero-arg renderers that close over the shared console / legacy print lines."""
    if _bound == "machine":
        machine(json.dumps(data, indent=2))
        return
    if is_tty():
        tty()
        return
    plain()


# --- Formatted printing (#414) -------------------------------------------------
#
# Rich reads square brackets in any str it renders as style tags, so a value
# such as "[#5]", "app/[id]/page.tsx" or "x[/]y" is eaten, mangled or raises
# MarkupError. Markup and data are kept apart here, in one place:
#
# * a bare ``str`` handed to any helper below is DATA and prints literally;
# * markup is only ever built with ``fmt()``, whose first argument is a literal
#   written at the call site and whose values are data;
# * ``Markup`` marks a fragment that is already safe to hand to rich.
#
# Emoji codes are the same hazard: rich turns ":fire:" into a picture while it
# parses markup, and has no escape for it, so a title, a path or a slice such
# as "a[0:x:2]" would change. Every parse here passes emoji=False. No template
# in scar writes an emoji code, so nothing is lost.
#
# A value is never escaped with backslashes: that scheme breaks at the edges
# (a trailing backslash or bracket combines with the literal that follows it).
# Instead its "[" and "\" are swapped for private-use stand-ins, so the markup
# parser sees no bracket that came from data, and the stand-ins are swapped
# back after parsing. The swap is one character for one character, so the
# style spans stay where they were.
#
# tests/test_rich_markup_values.py fails if a call site builds a dynamic string
# for ``console.print`` or for these helpers instead of going through ``fmt``.

_LBRACKET = "\ue000"
_BACKSLASH = "\ue001"
_STAND_INS = str.maketrans({"[": _LBRACKET, "\\": _BACKSLASH,
                            _LBRACKET: "\ufffd", _BACKSLASH: "\ufffd"})
_RESTORE = str.maketrans({_LBRACKET: "[", _BACKSLASH: "\\"})


class Markup(str):
    """Rich markup that is safe to render: built by ``fmt``, ``plain`` or
    ``ref`` from a literal plus data, never from raw data."""

    __slots__ = ()


def _lit(value: Any) -> Any:
    """A value as it may sit inside markup. Numbers are left alone so format
    specs such as ``{:>3}`` work; Markup passes through; the rest is data."""
    if isinstance(value, Markup):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    return str(value).translate(_STAND_INS)


def fmt(markup: str, *values: Any, **named: Any) -> Markup:
    """Fill ``{}`` fields in a literal markup string. The literal is trusted
    (it is written in the source); every value is data."""
    return Markup(markup.format(*(_lit(v) for v in values),
                                **{k: _lit(v) for k, v in named.items()}))


def plain(value: Any) -> Markup:
    """One value, rendered literally."""
    return Markup(_lit(value))


def styled(style: str, value: Any) -> Markup:
    """One value, rendered literally, in a rich style. ``style`` is a name
    written at the call site ("red", "bold"), never data."""
    return Markup(f"[{style}]{_lit(value)}[/]")


def bracketed(value: Any) -> Markup:
    """One value inside literal square brackets, e.g. a status like ``[active]``."""
    return plain(f"[{value}]")


def label(scar_id: Any, file: str) -> str:
    """How a scar is named for a human: ``#7``, or its repo-relative file when
    it has no id (#499). The one place an id is formatted for display, so an
    id-less scar can never render as ``#None``."""
    return f"#{scar_id}" if scar_id is not None else str(file)


def ref(scar_id: Any, file: str) -> Markup:
    """The ``[#N]`` label a scar carries in a line of output (``[file]`` when
    it has no id)."""
    return plain(f"[{label(scar_id, file)}]")


def block(lines: Any, sep: str = "\n") -> Markup:
    """Join fragments into one body. Each item is a Markup or literal data."""
    return Markup(sep.join(_lit(x) for x in lines))


def _render(value: Any, highlight: bool = False) -> Any:
    """What rich is given for an argument: a str or Markup becomes a Text (a
    bare str is data, a Markup is parsed), anything else is already a rich
    renderable and passes through. ``say`` highlights, as ``console.print`` did
    for a markup string; panels and tables never did."""
    if value is None or not isinstance(value, str):
        return value
    from rich.text import Text

    text = Text.from_markup(value, emoji=False) if isinstance(value, Markup) else Text(value)
    text.plain = text.plain.translate(_RESTORE)
    return _console().highlighter(text) if highlight else text


def _plain_text(value: Any) -> str:
    """The text a pipe receives for a value: what a bare print gave it. A
    Markup is stripped of its tags, a bare str is data and passes untouched,
    anything else renders as its own text."""
    if value is None:
        return ""
    if isinstance(value, str):
        if isinstance(value, Markup):
            from rich.text import Text

            value = Text.from_markup(value, emoji=False).plain
        return value.translate(_RESTORE)
    return getattr(value, "plain", None) or str(value)


def say(value: Any = "", **kwargs: Any) -> None:
    """Print one line. On a terminal it goes through the shared console, with
    colour. When stdout is not a terminal it is written as plain text straight
    to stdout, rich never involved (scar 0008): no wrapping, no colour, no
    tab expansion, byte for byte what a bare print gave a pipe."""
    _only("human")
    if not is_tty():
        sys.stdout.write(_plain_text(value) + kwargs.get("end", "\n"))
        return
    kwargs.setdefault("soft_wrap", True)
    _console().print(_render(value, highlight=True), **kwargs)


def show(renderable: Any, **kwargs: Any) -> None:
    """Print a rich object built by ``table`` / ``panel``. A bare string is
    refused: use ``say`` for text. Off a terminal, rich text is written as its
    plain text; tables and panels are only built by the terminal renderers."""
    if isinstance(renderable, str):
        raise TypeError("show() takes a rich renderable; use say() for text")
    _only("human")
    if not is_tty() and hasattr(renderable, "plain"):
        sys.stdout.write(renderable.plain + kwargs.get("end", "\n"))
        return
    _console().print(renderable, **kwargs)


def panel(body: Any, *, title: Any = None, subtitle: Any = None, fit: bool = False,
          **kwargs: Any) -> Any:
    from rich.panel import Panel

    build = Panel.fit if fit else Panel
    return build(_render(body), title=_render(title), subtitle=_render(subtitle), **kwargs)


def table(title: Any, columns: Any, rows: Any, **kwargs: Any) -> Any:
    """``columns`` are names or ``(name, options)`` pairs; every cell is data
    unless it is a Markup."""
    from rich.table import Table

    heading = _render(title)
    if hasattr(heading, "stylize"):
        # rich styles a str title itself; a Text title has to be styled here.
        heading.stylize("table.title")
    t = Table(title=heading, **kwargs)
    for col in columns:
        name, opts = (col, {}) if isinstance(col, str) else col
        t.add_column(_render(name), **opts)
    for row in rows:
        t.add_row(*(_render(cell) for cell in row))
    return t
