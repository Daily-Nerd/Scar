"""#544: a scar that could not be judged reads "not measurable", never 0.

Judgeability belongs to each firing (the row's own `armed_ids`), and the
per-scar numbers come from the same tallies as `stats.compliance`."""
import io
import json

import pytest

from scar import output
from scar.cli import main
from scar.store import init_scars


def _fire(repo, ts, scar_ids, armed=None, target="a.py", **extra):
    rec = {"ts": ts, "repo": str(repo), "target": target,
           "scar_ids": scar_ids, "count": len(scar_ids), **extra}
    if armed is not None:
        rec["armed_ids"] = armed
    return rec


def _violate(repo, ts, ids, target="a.py"):
    return {"ts": ts, "repo": str(repo), "target": target,
            "violation_ids": ids, "count": len(ids), "verdict_observed": True}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = (tmp_path / "repo").resolve()
    root.mkdir()
    init_scars(root)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.chdir(root)
    return root


@pytest.fixture
def log(tmp_path):
    def write(records):
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        (state / "firing-log.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return write


def _stats(capsys, *argv):
    capsys.readouterr()
    assert main(["stats", "--json", *argv]) == 0
    return json.loads(capsys.readouterr().out)


def _by_id(block):
    return {e["id"]: e for e in block["per_scar"]}


def _assert_agrees_with_compliance(block):
    c, per_scar = block["compliance"], block["per_scar"]
    assert sum(e["armed_firings"] for e in per_scar) == c["F"]
    assert sum(e["violations"] for e in per_scar if e["violations"] is not None) == c["V"]
    assert sum(e["violations_unmatched"] for e in per_scar) == c["violations_unmatched"]
    assert sum(e["armed_unknown"] for e in per_scar) == block["armed_unknown"]


def _mixed_rows(repo):
    """1: armed only later. 2: never armed. 3: rows too old to say.
    4: violated, never fired. 5: armed and clean."""
    return [
        _fire(repo, "2026-08-01T09:00:00", [1], []),
        _violate(repo, "2026-08-01T09:00:30", [1]),            # before arming
        _fire(repo, "2026-08-02T09:00:00", [1], [1]),
        _violate(repo, "2026-08-02T09:00:30", [1]),
        _fire(repo, "2026-08-03T09:00:00", [2, 5], [5]),
        _violate(repo, "2026-08-03T09:00:30", [2]),
        _fire(repo, "2026-08-04T09:00:00", [3]),
        _violate(repo, "2026-08-05T09:00:00", [4], target="z.py"),
    ]


def test_entries_say_what_could_be_judged(repo, log, capsys):
    log(_mixed_rows(repo))
    data = _stats(capsys)
    e = _by_id(data)
    assert e[1] == {"id": 1, "count": 2, "command_count": 0, "armed_firings": 1, "armed_unknown": 0,
                    "violations": 1, "violations_unmatched": 1,
                    "last_fired": "2026-08-02T09:00:00",
                    "counted_since": "2026-08-01T09:00:00"}
    assert e[2] == {"id": 2, "count": 1, "command_count": 0, "armed_firings": 0, "armed_unknown": 0,
                    "violations": None, "violations_unmatched": 1,
                    "last_fired": "2026-08-03T09:00:00",
                    "counted_since": "2026-08-03T09:00:00"}
    assert e[3] == {"id": 3, "count": 1, "command_count": 0, "armed_firings": 0, "armed_unknown": 1,
                    "violations": None, "violations_unmatched": 0,
                    "last_fired": "2026-08-04T09:00:00",
                    "counted_since": "2026-08-04T09:00:00"}
    assert e[4] == {"id": 4, "count": 0, "command_count": 0, "armed_firings": 0, "armed_unknown": 0,
                    "violations": None, "violations_unmatched": 1,
                    "last_fired": None,
                    "counted_since": "2026-08-05T09:00:00"}
    assert e[5]["violations"] == 0 and e[5]["armed_firings"] == 1
    _assert_agrees_with_compliance(data)


def test_todays_scar_files_do_not_decide_armedness(repo, log, capsys):
    (repo / ".scars" / "0002-b.deadend.md").write_text(
        "---\nid: 2\ntype: deadend\ntitle: t\nseverity: low\nconfidence: 0.5\n"
        "created: 2026-06-10\nauthors: [k]\nanchors:\n  - path: a.py\n"
        "evidence:\n  - commit: abc1234\nviolation: \"boom\"\nstatus: active\n"
        "---\n\nBody.\n", encoding="utf-8")
    log([_fire(repo, "2026-08-01T09:00:00", [2], [])])
    assert _by_id(_stats(capsys))[2]["violations"] is None


def test_withheld_matches_are_neither_firings_nor_armed_firings(repo, log, capsys):
    held = {"scar_id": 2, "experiment": "x", "arm": "held_out", "armed": True}
    log([_fire(repo, "2026-08-01T09:00:00", [1], [1], holdout=[held])])
    data = _stats(capsys)
    assert [e["id"] for e in data["per_scar"]] == [1]
    _assert_agrees_with_compliance(data)


def test_malformed_values_do_not_hide_valid_neighbors(repo, log, capsys):
    log([
        _fire(repo, "2026-08-01T09:00:00", [1, "x", None], [1, "x", None]),
        _fire(repo, "2026-08-02T09:00:00", [1], "garbage"),
        {"ts": 7, "repo": str(repo), "target": "a.py", "scar_ids": [1], "armed_ids": [1]},
        _violate(repo, "2026-08-03T09:00:00", ["x", 1]),
        _violate(repo, None, [1]),
    ])
    data = _stats(capsys)
    assert _by_id(data)[1] == {
        "id": 1, "count": 3, "command_count": 0, "armed_firings": 2, "armed_unknown": 1,
        "violations": 1, "violations_unmatched": 1,
        "last_fired": "2026-08-02T09:00:00",
                    "counted_since": "2026-08-01T09:00:00"}
    _assert_agrees_with_compliance(data)


def test_window_applies_to_every_per_scar_number(repo, log, capsys):
    log(_mixed_rows(repo))
    # The armed firing falls outside: its violation has nothing to join.
    data = _stats(capsys, "--since", "2026-08-02T09:00:10", "--until", "2026-08-03")
    e = _by_id(data)
    assert e[1]["violations"] is None and e[1]["violations_unmatched"] == 1
    assert e[1]["last_fired"] is None
    _assert_agrees_with_compliance(data)


def test_all_repos_keeps_the_same_id_apart(repo, log, capsys):
    log([
        _fire("/work/a", "2026-08-01T09:00:00", [1], [1]),
        _violate("/work/a", "2026-08-01T09:00:30", [1]),
        _fire("/work/b", "2026-08-02T09:00:00", [1], []),
    ])
    groups = {g["repo"]: g for g in _stats(capsys, "--all-repos")["repos"]}
    assert _by_id(groups["/work/a"])[1]["violations"] == 1
    assert _by_id(groups["/work/b"])[1]["violations"] is None
    for g in groups.values():
        _assert_agrees_with_compliance(g)


POINTER = "scar agent skill"


def _terminal(monkeypatch):
    from rich.console import Console
    buf = io.StringIO()
    monkeypatch.setattr(output, "is_tty", lambda: True)
    monkeypatch.setattr(output, "console", Console(file=buf, width=400))
    return buf


@pytest.mark.parametrize("tty", [False, True], ids=["plain", "rich"])
@pytest.mark.parametrize("argv", [[], ["--all-repos"]], ids=["repo", "all-repos"])
def test_text_says_not_measurable_and_points_once(repo, log, capsys, monkeypatch,
                                                  tty, argv):
    log(_mixed_rows(repo))
    buf = _terminal(monkeypatch) if tty else None
    capsys.readouterr()
    assert main(["stats", *argv]) == 0
    out = buf.getvalue() if tty else capsys.readouterr().out
    assert "violations: not measurable, no tripwire when fired" in out
    assert "violations: not measurable, rows too old to say" in out
    assert "violations: not measurable, no recorded firing" in out
    assert "violations: x1; unmatched violations: x1" in out
    assert out.count(POINTER) == 1
    # The total still counts every observed violation, joined or not.
    assert "enforcement: 4 violation(s) / 5 firing(s)" in out


def test_text_has_no_pointer_when_every_scar_is_judgeable(repo, log, capsys):
    log([_fire(repo, "2026-08-01T09:00:00", [1], [1])])
    capsys.readouterr()
    assert main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "not measurable" not in out and POINTER not in out


def test_text_names_both_reasons_when_rows_are_mixed(repo, log, capsys):
    log([_fire(repo, "2026-08-01T09:00:00", [1]),
         _fire(repo, "2026-08-02T09:00:00", [1], [])])
    capsys.readouterr()
    assert main(["stats"]) == 0
    assert ("violations: not measurable, no tripwire or rows too old to say"
            in capsys.readouterr().out)


def test_the_pointer_leads_to_a_section_that_exists(repo, capsys):
    """`stats` sends the reader to `scar agent skill`; the text must be there."""
    capsys.readouterr()
    assert main(["agent", "skill"]) == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "## Arming a Violation Tripwire" in text
    assert "what makes a scar judgeable" in text
