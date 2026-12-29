"""#544 item 3: `scar gc` trims rows without discarding what they counted.

The property: for any log and any N, running gc changes none of the unwindowed
counts, in any scope. Rows are folded into `kind: rollup` rows at the head of
the same file, so one atomic replace covers both."""
import io
import json
import random

import pytest

from scar import atomic, firing_log, output
from scar.cli import main
from scar.hooks import firing_log_path
from scar.review import firing_reviews
from scar.store import ScarStore, init_scars

HERE = "@here"
INVARIANT_KEYS = ("total_firings", "last_fired", "armed_firings", "armed_unknown",
                  "most_fired", "never_fired", "advisories", "per_scar")
COMPLIANCE_KEYS = ("F", "V", "rate", "violations_unmatched", "top_scar")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = (tmp_path / "repo").resolve()
    root.mkdir()
    init_scars(root)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.chdir(root)
    # Nothing here may reach a real log: a gc on one would destroy it.
    assert firing_log_path() == tmp_path / "state" / "firing-log.jsonl"
    return root


def _line(row) -> bytes:
    return row if isinstance(row, bytes) else json.dumps(row).encode()


def _write(rows) -> None:
    path = firing_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"".join(_line(r) + b"\n" for r in rows))


def _lines() -> list[bytes]:
    return firing_log_path().read_bytes().split(b"\n")[:-1]


def _rollups() -> list[dict]:
    return [json.loads(ln) for ln in _lines() if ln.startswith(b'{"kind": "rollup"')]


def _fire(repo, ts, ids, armed=None, target="a.py", **extra):
    rec = {"ts": ts, "repo": str(repo), "target": target,
           "scar_ids": ids, "count": len(ids), **extra}
    if armed is not None:
        rec["armed_ids"] = armed
    return rec


def _violate(repo, ts, ids, target="a.py", **extra):
    return {"ts": ts, "repo": str(repo), "target": target, "violation_ids": ids,
            "count": len(ids), "verdict_observed": True, **extra}


def _json(capsys, *argv) -> dict:
    capsys.readouterr()
    assert main([*argv, "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def _gc(capsys, n, *extra) -> dict:
    return _json(capsys, "gc", "--max-firings", str(n), *extra)


def _pick(block, keys):
    return {k: block[k] for k in keys if k in block}


def _invariants(capsys, repo) -> dict:
    """Everything gc must leave alone, in all three scopes."""
    def of(block):
        return (_pick(block, INVARIANT_KEYS),
                _pick(block["compliance"], COMPLIANCE_KEYS))

    all_repos = _json(capsys, "stats", "--all-repos")
    return {"default": of(_json(capsys, "stats")),
            "all": {g["repo"]: of(g) for g in all_repos["repos"]},
            "set": of(_json(capsys, "stats", "--repo", str(repo)))}


# --- the property ------------------------------------------------------------

TS = [f"2026-01-{d:02d}T10:00:0{s}" for d in (1, 2, 3, 9) for s in (0, 1)]
ODD_TS = [None, "", "garbage", 7, "2026-01-02T10:00:00+00:00"]


def _random_row(rng, repo):
    name = rng.choice([str(repo)] * 6 + ["/other/repo", "(unknown)", "", None, 5, ["x"]])
    ts = rng.choice(TS * 3 + ODD_TS)
    target = rng.choice(["a.py", "b.py", f"{repo}/c d.py"])
    ids = [rng.choice([1, 2, 3, 3, True, -4]) for _ in range(rng.choice([0, 1, 1, 2]))]
    if rng.random() < 0.05:
        ids = rng.choice(["1", None, {"a": 1}, [1.5, "2"]])
    row = {"ts": ts, "repo": name, "target": rng.choice([target] * 9 + [None, 3])}
    if name is None and rng.random() < 0.5:
        del row["repo"]
    if rng.random() < 0.3:
        row["violation_ids"] = rng.choice([[1], [2, 3], [1, 1], [True], "x", ["1"]])
        row["verdict_observed"] = True
    else:
        row["scar_ids"] = ids
        if rng.random() < 0.8:
            row["armed_ids"] = rng.choice(
                [[], ids, ids, [i for i in ids if i == 3]
                 if isinstance(ids, list) else [], "bad", [True, "1"]])
        kind = rng.choice(["edit", "edit", None, "command"])
        if kind:
            row["anchor_kind"] = kind
        if kind == "command":
            row["target"] = "rg secret-token"
    if rng.random() < 0.4:
        row["edit_id"] = f"e{rng.randrange(6)}"
    return row


def _random_log(rng, repo):
    rows = []
    for _ in range(rng.randrange(1, 16)):
        roll = rng.random()
        if roll < 0.06:
            rows.append(rng.choice([b"null", b"[]", b"{bad", b"\xff\xfe", b"",
                                    b'{"kind": "near_miss", "repo": "x"}']))
        elif roll < 0.2 and rows:
            rows.append(rng.choice(rows))  # a second delivery, anywhere later
        else:
            rows.append(_random_row(rng, repo))
    return rows


@pytest.mark.parametrize("seed", range(250))
def test_gc_changes_no_unwindowed_count(repo, capsys, seed):
    rng = random.Random(seed)
    rows = _random_log(rng, repo)
    _write(rows)
    before = _invariants(capsys, repo)
    misses = _json(capsys, "stats")["retrieval_misses"]

    for n in [rng.randrange(0, len(rows) + 1) for _ in range(3)] + [0]:
        _gc(capsys, n)
        assert _invariants(capsys, repo) == before, (seed, n)
        left = _json(capsys, "stats")["retrieval_misses"]
        # A join across the cut never turns into a new retrieval miss.
        assert left is None or misses is None or left <= misses, (seed, n)


@pytest.mark.parametrize("seed", range(40))
def test_gc_with_appends_between_runs(repo, capsys, seed):
    """Two identical logs, one trimmed as it grows: same counts at the end."""
    rng = random.Random(1000 + seed)
    first, second = _random_log(rng, repo), _random_log(rng, repo)
    # A fresh edit id, so the appended rows are not late deliveries.
    for row in second:
        if isinstance(row, dict) and "edit_id" in row and row not in first:
            row["edit_id"] = "late-" + row["edit_id"]
    second = [r for r in second if r not in first]
    _write(first + second)
    want = _invariants(capsys, repo)

    _write(first)
    _gc(capsys, rng.randrange(0, 4))
    with firing_log_path().open("ab") as f:
        f.write(b"".join(_line(r) + b"\n" for r in second))
    _gc(capsys, rng.randrange(0, 4))

    got = _invariants(capsys, repo)
    if not any(b'"violation_ids"' in _line(r) for r in second):
        assert got == want, seed
    else:
        # A violation appended later is judged against the rolled-up pairs.
        assert got["default"] == want["default"], seed


# --- the cases by name -------------------------------------------------------

def test_a_kept_violation_joins_a_folded_armed_firing(repo, capsys):
    _write([_fire(repo, TS[0], [1], [1]), _violate(repo, TS[2], [1])])
    _gc(capsys, 1)
    data = _json(capsys, "stats")
    assert (data["compliance"]["F"], data["compliance"]["V"]) == (1, 1)
    assert data["retrieval_misses"] == 0


def test_a_violation_no_firing_explains_still_raises_the_alarm(repo, capsys):
    """The rollup must not hide a precheck hook that stopped recording."""
    _write([_fire(repo, TS[0], [1], [1]), _violate(repo, TS[2], [1], target="b.py")])
    _gc(capsys, 1)
    assert _json(capsys, "stats")["instrument_disconnected"] is True


def test_a_folded_violation_is_judged_against_a_kept_firing(repo, capsys):
    _write([_violate(repo, TS[2], [1]), _fire(repo, TS[0], [1], [1])])
    _gc(capsys, 1)
    assert _json(capsys, "stats")["compliance"]["V"] == 1


def test_a_double_delivery_across_the_cut_counts_once(repo, capsys):
    row = _fire(repo, TS[0], [1], [1], edit_id="e1")
    _write([row, row, row])
    for n in (2, 1, 0):
        _gc(capsys, n)
        assert _json(capsys, "stats")["total_firings"] == 1, n


def test_an_existing_rollup_is_merged_and_is_not_a_line(repo, capsys):
    _write([_fire(repo, TS[i], [1], [1]) for i in range(4)])
    assert _gc(capsys, 2)["dropped_firings"] == 2
    again = _gc(capsys, 2)
    assert (again["dropped_firings"], again["folded_firings"]) == (0, 0)
    merged = _gc(capsys, 1)
    assert (merged["dropped_firings"], merged["folded_firings"]) == (1, 1)
    [row] = _rollups()
    assert row["scars"]["1"]["count"] == 3
    assert len(_lines()) == 2


def test_nothing_to_drop_writes_nothing(repo, capsys):
    _write([_fire(repo, TS[0], [1], [1]), _fire(repo, TS[1], [1], [1])])
    _gc(capsys, 1)
    before = (firing_log_path().read_bytes(), firing_log_path().stat().st_ino)
    assert _gc(capsys, 1)["dropped_firings"] == 0
    assert (firing_log_path().read_bytes(), firing_log_path().stat().st_ino) == before


def test_kept_lines_are_written_back_unchanged(repo, capsys):
    kept = [b"\xff not utf-8", b'{"ts":  "x", "odd":"\xe2\x80\xa8"}']
    _write([_fire(repo, TS[0], [1]), *kept])
    _gc(capsys, 2)
    assert _lines()[1:] == kept


def test_max_zero_leaves_only_the_rollup(repo, capsys):
    _write([_fire(repo, TS[0], [1], [1]), _violate(repo, TS[1], [1]), b"junk"])
    before = _invariants(capsys, repo)
    assert _gc(capsys, 0)["dropped_firings"] == 3
    assert all(ln.startswith(b'{"kind": "rollup"') for ln in _lines())
    assert _invariants(capsys, repo) == before


def test_dry_run_writes_nothing_and_reports_the_same_numbers(repo, capsys):
    _write([_fire(repo, TS[0], [1, 2], [1]), _fire(repo, TS[1], [1], [1])])
    raw = firing_log_path().read_bytes()
    dry = _gc(capsys, 1, "--dry-run")
    assert firing_log_path().read_bytes() == raw
    wet = _gc(capsys, 1)
    keys = ("dropped_firings", "folded_firings")
    assert _pick(dry, keys) == _pick(wet, keys) == {"dropped_firings": 1,
                                                    "folded_firings": 2}


@pytest.mark.parametrize("bad", [
    b'{"kind": "rollup", "version": 2, "repo": "/r", "shape": "new"}',
    b'{"kind": "rollup", "version": 1, "repo": "/r", "scars": {"1": {"count": -1}}}',
    b'{"kind": "rollup", "version": 1, "repo": "/r", "sca',
    b'{"kind": "rollup", "version": 1, "repo": "\xff"}',
])
def test_an_unreadable_rollup_is_preserved_and_reported(repo, capsys, bad):
    _write([bad, _fire(repo, TS[0], [1]), _fire(repo, TS[1], [1])])
    raw = firing_log_path().read_bytes()
    report = _gc(capsys, 1)
    assert report["rollup_unreadable"] == 1
    assert report["dropped_firings"] == 0
    assert firing_log_path().read_bytes() == raw
    data = _json(capsys, "stats")
    assert data["rollup"]["unreadable"] == 1
    assert data["total_firings"] == 2
    capsys.readouterr()
    assert main(["gc", "--max-firings", "1"]) == 0
    assert "cannot read" in capsys.readouterr().out


@pytest.mark.parametrize("path,value", [
    (("repo",), ""),
    (("repo",), None),
    (("seen",), "abc"),
    (("seen",), [1]),
    (("undated_rows",), -1),
    (("undated_rows",), True),
    (("last_fired",), 7),
    (("through",), "garbage"),
    (("through",), None),
    (("scars", "x"), {}),
    (("scars", "1"), {"count": 1}),
    (("scars", "1", "count"), 1.5),
    (("scars", "1", "last_fired"), 7),
    (("targets", "a.py"), {"x": [None, None]}),
    (("targets", "a.py", "1"), [None]),
    (("targets", "a.py", "1"), [7, None]),
    (("extra",), 1),
], ids=lambda v: ".".join(v) if isinstance(v, tuple) else repr(v))
def test_one_damaged_field_makes_the_whole_rollup_unreadable(repo, capsys, path, value):
    """Counts are never read around a field that cannot be trusted."""
    _write([_fire(repo, TS[0], [1], [1]), _fire(repo, TS[1], [1], [1])])
    _gc(capsys, 1)
    [row] = _rollups()
    into = row
    for key in path[:-1]:
        into = into[key]
    into[path[-1]] = value
    _write([row, *_lines()[1:], _fire(repo, TS[2], [1], [1])])
    raw = firing_log_path().read_bytes()

    report = _gc(capsys, 1)
    assert (report["rollup_unreadable"], report["dropped_firings"]) == (1, 0)
    assert firing_log_path().read_bytes() == raw
    assert _json(capsys, "stats")["total_firings"] == 2
    capsys.readouterr()
    assert main(["stats"]) == 0
    assert "1 row(s) this version of Scar cannot read" in capsys.readouterr().out


def test_rollup_rows_hold_no_command_text(repo, capsys):
    _write([_fire(repo, TS[0], [1], [1], target="curl -H hunter2",
                  anchor_kind="command"),
            _fire(repo, TS[0], [1], [1], target="export T=hunter2")])
    _gc(capsys, 0)
    assert b"hunter2" not in firing_log_path().read_bytes()


def test_rollup_rows_are_not_firings_to_any_reader(repo, capsys):
    _write([_fire(repo, TS[0], [1])])
    _gc(capsys, 0)
    assert firing_log.read_firing_log_records(firing_log_path()) == []


def test_stats_say_how_much_comes_from_the_rollup(repo, capsys):
    _write([_fire(repo, TS[0], [1], [1], block_capable=False),
            _fire(repo, TS[2], [1], [1], block_capable=False)])
    assert _json(capsys, "stats")["rollup"] == {
        "firings": 0, "left_out": 0, "left_out_violations": 0,
        "counted_since": None, "through": None, "unreadable": 0}
    _gc(capsys, 1)
    data = _json(capsys, "stats")
    assert data["rollup"] == {"firings": 1, "left_out": 0, "left_out_violations": 0,
                              "counted_since": TS[0], "through": TS[0],
                              "unreadable": 0}
    assert data["per_scar"][0]["counted_since"] == TS[0]
    # Per-row measures cover the log only, and add up to what is left in it.
    assert (data["firings_block_capable"] + data["firings_advisory"]
            + data["firings_block_unknown"]) == 1
    capsys.readouterr()
    assert main(["stats"]) == 0
    text = capsys.readouterr().out
    assert "1 of 2 firing(s) come from the gc rollup" in text
    assert "every firing still in the log was ADVISORY" in text


@pytest.mark.parametrize("argv", [("stats",), ("stats", "--all-repos")])
def test_the_terminal_view_says_it_too(repo, capsys, monkeypatch, argv):
    _write([_fire(repo, TS[0], [1]), _fire(repo, TS[2], [1])])
    _gc(capsys, 1)
    tty = io.StringIO()
    tty.isatty = lambda: True
    monkeypatch.setattr(output.sys, "stdout", tty)
    monkeypatch.setenv("COLUMNS", "400")
    assert main(list(argv)) == 0
    assert "come from the gc rollup" in tty.getvalue()


def test_a_window_leaves_the_rollup_out_and_says_so(repo, capsys):
    _write([_fire(repo, TS[0], [1], [1]), _violate(repo, TS[1], [1]),
            _fire(repo, TS[6], [1], [1]), _violate(repo, TS[7], [1])])
    later = ("stats", "--since", "2026-01-05")
    after_cut = _json(capsys, *later)
    _gc(capsys, 2)
    data = _json(capsys, *later)
    assert data["rollup"]["left_out"] == 0
    for key in ("total_firings", "per_scar", "compliance"):
        assert data[key] == after_cut[key], key

    overlap = _json(capsys, "stats", "--since", "2026-01-01")
    assert overlap["total_firings"] == 1
    assert overlap["rollup"]["firings"] == 0
    assert (overlap["rollup"]["left_out"], overlap["rollup"]["left_out_violations"]) == (1, 1)
    capsys.readouterr()
    assert main(["stats", "--since", "2026-01-01"]) == 0
    assert "left out" in capsys.readouterr().out


def test_undated_folded_rows_can_fall_in_any_window(repo, capsys):
    _write([_fire(repo, None, [1]), _fire(repo, TS[6], [1])])
    _gc(capsys, 1)
    assert _json(capsys, "stats", "--since", "2027-01-01")["rollup"]["left_out"] == 1


def test_a_window_with_an_offset_cannot_rule_the_rollup_out(repo, capsys):
    """Rows are naive local time, so an aware bound places none of them."""
    _write([_fire(repo, TS[0], [1]), _fire(repo, TS[1], [1])])
    _gc(capsys, 1)
    data = _json(capsys, "stats", "--since", "2027-01-01T00:00:00+00:00")
    assert data["rollup"]["left_out"] == 1


def test_a_rollup_of_rows_where_nothing_fired_is_never_left_out(repo, capsys):
    _write([_fire(repo, TS[0], []), _fire(repo, TS[1], [1])])
    _gc(capsys, 1)
    data = _json(capsys, "stats", "--since", "2026-01-01")
    assert (data["rollup"]["left_out"], data["rollup"]["left_out_violations"]) == (0, 0)
    assert data["total_firings"] == 1


def test_verdict_completeness_says_it_covers_the_log_only(repo, capsys):
    owed = {"verdict_expected": True}
    _write([_fire(repo, TS[0], [1], [1], edit_id="e1", **owed),
            _fire(repo, TS[2], [1], [1], edit_id="e2", **owed)])
    _gc(capsys, 1)
    capsys.readouterr()
    assert main(["stats"]) == 0
    assert "verdicts 0/1 resolved (0.0%) among rows still in the log" in capsys.readouterr().out


# --- review_after_firings ----------------------------------------------------

def _armed_scar(repo, after):
    (repo / ".scars" / "0001-x.fence.md").write_text(
        "---\nid: 1\ntype: fence\ntitle: x\nseverity: low\nconfidence: 0.5\n"
        "created: 2026-01-01\nauthors: [\"a\"]\nanchors:\n  - path: a.py\n"
        "evidence:\n  - note: n\nstatus: active\n"
        f"review_after_firings: {after}\n---\n\nbody\n", encoding="utf-8")
    return ScarStore.discover(repo / "a.py")


def _review(store, monkeypatch, since):
    from scar import review, tally

    monkeypatch.setattr(review, "last_revised",
                        lambda root, rels: {} if since is None
                        else {rel: since for rel in rels})
    records, rolled = [], tally.Rolled()
    from scar.cli import _read_firing_log

    records = _read_firing_log(firing_log_path(), rolled=rolled)
    return firing_reviews(store, records, rolled)


@pytest.mark.parametrize("since,count,unsplit", [
    (None, 3, 0),                     # lifetime: every folded firing counts
    ("2025-01-01T00:00:00", 3, 0),    # all folded firings are after it
    ("2026-01-05T00:00:00", 1, 0),    # all folded firings are before it
    ("2026-01-02T00:00:00", 1, 2),    # straddles: not added, reported
])
def test_review_counts_folded_firings_only_when_they_can_be_placed(
        repo, capsys, monkeypatch, since, count, unsplit):
    store = _armed_scar(repo, 1)
    _write([_fire(repo, TS[0], [1]), _fire(repo, TS[2], [1]), _fire(repo, TS[6], [1])])
    _gc(capsys, 1)
    [got] = _review(store, monkeypatch, since)
    assert (got.count, got.folded_unplaced) == (count, unsplit)
    assert ("the count is a floor" in got.reason()) is bool(unsplit)


# --- concurrency and the other capped file -----------------------------------

def test_a_row_appended_while_gc_writes_survives(repo, capsys, monkeypatch):
    _write([_fire(repo, TS[0], [1]), _fire(repo, TS[1], [1])])
    real = atomic.os.fdopen
    appended = []

    def fdopen(fd, *a, **k):
        if not appended:
            appended.append(1)
            with firing_log_path().open("ab") as f:
                f.write(_line(_fire(repo, TS[2], [2])) + b"\n")
        return real(fd, *a, **k)

    # A scoped patch: monkeypatch.undo() would also drop the state redirect.
    with monkeypatch.context() as patch:
        patch.setattr(atomic.os, "fdopen", fdopen)
        report = _gc(capsys, 1)
    assert report["log_busy"] is False
    assert not list(firing_log_path().parent.glob("*.tmp"))
    assert b'"scar_ids": [2]' in firing_log_path().read_bytes()


def test_gc_gives_up_on_a_log_that_never_settles(repo, capsys, monkeypatch):
    _write([_fire(repo, TS[0], [1]), _fire(repo, TS[1], [1])])
    real = atomic.os.fdopen

    def fdopen(fd, *a, **k):
        with firing_log_path().open("ab") as f:
            f.write(b"noise\n")
        return real(fd, *a, **k)

    # A scoped patch: monkeypatch.undo() would also drop the state redirect.
    with monkeypatch.context() as patch:
        patch.setattr(atomic.os, "fdopen", fdopen)
        report = _gc(capsys, 1)
        assert main(["gc", "--max-firings", "1"]) == 0
    assert "nothing trimmed: the firing log kept changing" in capsys.readouterr().out
    assert (report["log_busy"], report["dropped_firings"]) == (True, 0)
    assert not _rollups()
    assert not list(firing_log_path().parent.glob("*.tmp"))


def test_candidate_activity_is_still_only_trimmed(repo, capsys):
    path = firing_log.candidate_activity_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"a\nb\nc\n")
    assert _gc(capsys, 1)["dropped_candidate_rows"] == 2
    assert path.read_bytes() == b"c\n"


def test_gc_terminal_view_reports_the_kept_counts(repo, capsys, monkeypatch):
    _write([_fire(repo, TS[0], [1]), _fire(repo, TS[1], [1])])
    tty = io.StringIO()
    tty.isatty = lambda: True
    monkeypatch.setattr(output.sys, "stdout", tty)
    monkeypatch.setenv("COLUMNS", "200")
    assert main(["gc", "--max-firings", "1"]) == 0
    assert "from those lines kept as per-scar" in tty.getvalue()
