"""A key that is present but empty is not its default (#528 review, round 3).

`type:`, `severity:`, `confidence:` and `status:` each carry a default that
means something (deadend, medium, 0.5, active). Reading an empty one as that
default made a scar nobody had vetted look vetted: it linted clean and fired.
The released parser read the empty value as the NEXT line (so it was refused as
invalid); the owner now reads it as empty and records the field as unreadable.
An absent key keeps its default, as before.
"""

import json

import pytest

from scar.cli import main
from scar.lint import lint_text
from scar.mcp import _handle
from scar.model import parse_scar_text
from scar.store import ScarStore, init_scars

FIELDS = ("status", "type", "severity", "confidence")


def text(**blank):
    values = {"id": "9", "type": "deadend", "title": "T", "severity": "medium",
              "confidence": "0.7", "created": "2026-01-01", "status": "active"}
    values.update({k: "" for k in blank})
    lines = [f"{k}:{(' ' + v) if v else ''}" for k, v in values.items()]
    return ("---\n" + "\n".join(lines[:-1]) + '\nauthors: ["claude-code"]\n'
            "anchors:\n  - path: src/b.py\nevidence:\n  - commit: abc1234\n"
            + lines[-1] + "\n---\n\nbody\n")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    init_scars(tmp_path)
    monkeypatch.chdir(tmp_path)
    return ScarStore.discover(tmp_path)


def put(repo, body, where=""):
    path = repo.root / ".scars" / where / ("0009-x.deadend.md" if not where else "c.md")
    path.write_text(body)
    return path


@pytest.mark.parametrize("name", FIELDS)
def test_an_empty_value_is_empty_and_recorded_unreadable(name):
    scar = parse_scar_text(text(**{name: 1}))
    assert name in scar.unreadable_fields
    if name != "confidence":
        assert getattr(scar, name) == ""


@pytest.mark.parametrize("name", FIELDS)
def test_an_absent_key_keeps_its_default_and_is_not_unreadable(name):
    body = "".join(ln + "\n" for ln in text().splitlines() if not ln.startswith(name + ":"))
    scar = parse_scar_text(body)
    assert scar.unreadable_fields == []
    assert getattr(scar, name) == {"status": "active", "type": "deadend",
                                   "severity": "medium", "confidence": 0.5}[name]


@pytest.mark.parametrize("name", FIELDS)
def test_lint_names_the_empty_field(name):
    errors = [f.message for f in lint_text(text(**{name: 1})) if f.level == "error"]
    assert any(name in e and "empty" in e for e in errors), errors


@pytest.mark.parametrize("name", FIELDS)
def test_an_empty_field_never_fires(repo, name, capsys):
    put(repo, text(**{name: 1}))
    assert repo.firing() == []
    assert repo.scan()[0] == []
    assert main(["inject", "--path", "src/b.py"]) == 0
    assert "deadend #9" not in capsys.readouterr().out
    capsys.readouterr()
    main(["check", "src/b.py", "--json"])
    assert json.loads(capsys.readouterr().out)["scars"] == []
    out = _handle("tools/call", {"name": "scar_query", "arguments": {
        "repo": str(repo.root), "path": "src/b.py"}})
    assert "#9" not in json.dumps(out) and '"id": 9' not in json.dumps(out)


def test_a_vetted_scar_still_fires(repo):
    put(repo, text())
    assert [s.id for _, s in repo.firing()] == [9]


def _candidate(repo, name):
    body = text(**{name: 1}).replace("id: 9\n", "").replace(
        "status: active", "status: candidate")
    return put(repo, body, "candidates")


@pytest.mark.parametrize("name", FIELDS)
def test_a_candidate_with_an_empty_field_is_not_promoted(repo, name):
    cand = _candidate(repo, name)
    before = cand.read_bytes()
    assert main(["promote", str(cand), "--reviewer", "R"]) == 1
    assert cand.read_bytes() == before


def test_a_candidate_with_an_empty_status_cannot_be_archived(repo):
    cand = put(repo, text(status=1).replace("id: 9\n", ""), "candidates")
    before = cand.read_bytes()
    assert main(["archive", str(cand), "--reason", "x", "--reviewer", "R"]) == 1
    assert cand.read_bytes() == before


def test_an_amendment_of_a_target_with_an_empty_field_is_refused(repo):
    from scar.lint import amendment_verdict
    target = put(repo, text(severity=1))
    assert target.exists()
    cand = put(repo, text().replace("id: 9\n", "").replace(
        "status: active", "status: amendment").replace(
        "---\n", "---\namends: 9\n", 1), "candidates")
    verdict = amendment_verdict(parse_scar_text(cand.read_text()),
                                [parse_scar_text(target.read_text())])
    assert any("empty field (severity)" in e for e in verdict.errors), verdict


# -- indent is measured in columns (main read these through `\s*`) ------------

TAB = ("---\nid: 1\ntype: fence\ntitle: T\nseverity: medium\nstatus: active\n"
       "anchors:\n  - path:\n\tsrc/a.py\nevidence:\n  - commit: abc1234\n---\n\nb\n")


def test_a_tab_indented_continuation_is_read_as_main_reads_it():
    assert parse_scar_text(TAB).path_anchors == ["src/a.py"]
    flat = TAB.replace("\tsrc/a.py", "    src/a.py")
    assert parse_scar_text(flat).path_anchors == ["src/a.py"]


def test_a_tab_continuation_survives_a_rewrite(repo):
    path = put(repo, TAB)
    assert main(["challenge", "1", "--reason", "x", "--reviewer", "R"]) == 0
    assert parse_scar_text(path.read_text()).path_anchors == ["src/a.py"]
    assert [s.id for _, s in repo.scars_for_path("src/a.py")] == [1]


# -- an amendment outside candidates/ is an error (M1) -----------------------

def test_an_amendment_outside_candidates_is_a_lint_error(repo, capsys):
    body = text().replace("status: active", "status: amendment").replace(
        "---\n", "---\namends: 3\n", 1)
    put(repo, body)
    assert main(["lint"]) == 1
    out = capsys.readouterr().out
    assert "amendment" in out and "candidates/" in out


# -- one key pattern for lookup and duplicate count (M2) ---------------------

@pytest.mark.parametrize("indent", ["", " ", "\t", "\xa0", "\x0c"])
def test_a_repeated_amends_is_a_duplicate_whatever_the_indent(indent):
    body = ("---\namends: 3\n" + indent + "amends: 4\ntype: deadend\ntitle: T\n"
            "status: amendment\n---\n\nb\n")
    scar = parse_scar_text(body)
    assert scar.amends is None and "amends_duplicate" in scar.unreadable_fields
