"""The 3-way output dispatch: JSON, Rich-tty, plain non-tty.

The non-tty branch must call the plain renderer verbatim (byte-preserving for
CI/substring consumers); Rich must NEVER render there. Only the tty branch uses
Rich. JSON short-circuits both.
"""

import json

import pytest
from rich.console import Console

from scar import output


@pytest.fixture(autouse=True)
def _unbound():
    yield
    output.bind(None)


def test_machine_channel_emits_indented_json_and_skips_renderers(capsys):
    calls = []
    output.bind("machine")
    output.render(
        data={"a": 1, "b": ["x"]},
        tty=lambda: calls.append("tty"),
        plain=lambda: calls.append("plain"),
    )
    out = capsys.readouterr().out
    assert json.loads(out) == {"a": 1, "b": ["x"]}
    assert "\n  " in out  # indent=2 pretty print
    assert calls == []  # neither renderer ran


def test_non_tty_calls_plain_renderer_only(monkeypatch, capsys):
    output.bind("human")
    monkeypatch.setattr(output, "is_tty", lambda: False)
    calls = []
    output.render(
        data={"a": 1},
        tty=lambda: calls.append("tty"),
        plain=lambda: calls.append("plain"),
    )
    assert calls == ["plain"]


def test_tty_calls_tty_renderer_only(monkeypatch):
    output.bind("human")
    monkeypatch.setattr(output, "is_tty", lambda: True)
    calls = []
    output.render(
        data={"a": 1},
        tty=lambda: calls.append("tty"),
        plain=lambda: calls.append("plain"),
    )
    assert calls == ["tty"]


# --- scar 0008: a pipe gets the plain text, byte for byte, whatever rich would do ---

@pytest.fixture
def colour_console(monkeypatch):
    """A console that would colour, expand and strip if it were ever used, as
    FORCE_COLOR=1 makes the real one."""
    from scar import output as out
    monkeypatch.setattr(out, "console", Console(force_terminal=True, color_system="standard"))
    monkeypatch.setattr(out, "is_tty", lambda: False)
    return out


@pytest.mark.parametrize("text", ["plain", "a\tb", "a\rb", "bell\x07", "x" * 300, "", "[#5] [bold]"])
def test_say_writes_a_bare_string_unchanged_when_stdout_is_not_a_terminal(colour_console, capsys, text):
    colour_console.say(text)
    assert capsys.readouterr().out == text + "\n"


def test_say_writes_markup_as_its_plain_text_when_stdout_is_not_a_terminal(colour_console, capsys):
    colour_console.say(colour_console.fmt("[red]VIOLATION[/] scar #{} on {}", 5, "app/[id]/x\ty"))
    assert capsys.readouterr().out == "VIOLATION scar #5 on app/[id]/x\ty\n"


def test_say_honours_end_when_stdout_is_not_a_terminal(colour_console, capsys):
    colour_console.say("a", end="")
    assert capsys.readouterr().out == "a"


def test_say_still_colours_on_a_terminal(monkeypatch, capsys):
    import io
    from scar import output as out
    buf = io.StringIO()
    monkeypatch.setattr(out, "console", Console(file=buf, force_terminal=True, color_system="standard"))
    monkeypatch.setattr(out, "is_tty", lambda: True)
    out.say(out.fmt("[red]x[/]"))
    assert "\x1b[" in buf.getvalue()


# --- data is never markup and never an emoji code (#481, scar 0031) ----------------

EMOJI_LIKE = [":fire:", "keep :fire: path alive", "body :smile: and :fire:", "a[0:x:2]",
              "t:100:", "slice a[0:x:2] and t:100:", ":+1: :-1:"]


@pytest.mark.parametrize("value", EMOJI_LIKE)
def test_a_value_survives_fmt_off_a_terminal_without_emoji(colour_console, capsys, value):
    colour_console.say(colour_console.fmt("{}", value))
    assert capsys.readouterr().out == value + "\n"


@pytest.mark.parametrize("value", EMOJI_LIKE)
def test_a_value_survives_fmt_on_a_terminal_without_emoji(monkeypatch, value):
    import io
    import re
    from scar import output as out
    buf = io.StringIO()
    monkeypatch.setattr(out, "console", Console(file=buf, force_terminal=True,
                                                color_system="standard", width=200))
    monkeypatch.setattr(out, "is_tty", lambda: True)
    out.say(out.fmt("[red]label[/] {}", value))
    out.show(out.panel(out.fmt("{}", value), title=out.fmt("{}", value)))
    text = re.sub(r"\x1b\[[0-9;]*m", "", buf.getvalue())
    assert text.count(value) == 3, text
