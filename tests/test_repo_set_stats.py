"""#568: the `--repo` view reports per-scar counts and the stage fields for the
chosen set. Ids stay per repo, rates come from pooled counts, and what cannot
be pooled is reported per repository."""
import json

import pytest

from scar.cli import HEALTH_KEYS, STAGE_KEYS, main
from scar.hooks import firing_log_path
from scar.store import init_scars

PER_REPO_ONLY = ("most_fired", "never_fired", "advisories")
NAMES = ("repo-a", "repo-b", "repo-empty", "secret-client")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    repos = {}
    for name in NAMES:
        root = (tmp_path / name).resolve()
        root.mkdir()
        init_scars(root)
        for sid in (19, 40):
            (root / ".scars" / f"{sid:04d}-s.fence.md").write_text(
                f"---\nid: {sid}\ntype: fence\ntitle: t{sid}\nstatus: active\n"
                "anchors:\n  - path: a.py\n---\n\nbody\n", encoding="utf-8")
        repos[name] = root
    monkeypatch.chdir(repos["repo-a"])
    assert firing_log_path() == tmp_path / "state" / "firing-log.jsonl"
    return repos


def _write(rows):
    path = firing_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _edit(repo, ts, ids, edit_id, armed=(), **extra):
    return {"ts": ts, "repo": str(repo), "target": "a.py", "scar_ids": list(ids),
            "count": len(ids), "armed_ids": list(armed), "anchor_kind": "edit",
            "edit_id": edit_id, "verdict_expected": bool(armed),
            "matched": {"total": len(ids), "content": len(ids), "path_only": 0},
            **extra}


def _command(repo, ts, ids, armed=()):
    return {"ts": ts, "repo": str(repo), "target": "rm x", "scar_ids": list(ids),
            "count": len(ids), "armed_ids": list(armed), "anchor_kind": "command"}


def _verdict(repo, ts, ids, edit_id):
    return {"ts": ts, "repo": str(repo), "target": "a.py", "violation_ids": list(ids),
            "count": len(ids), "verdict_observed": True, "edit_id": edit_id}


def _big(repo, day="2026-09-01"):
    """30 edits showing scar 19 plus 10 zero-hit edits, so rate 0.75."""
    rows = [_edit(repo, f"{day}T09:{i:02d}:00", [19], f"b{i}", armed=[19],
                  block_capable=False, context_bytes=5) for i in range(30)]
    rows += [_edit(repo, f"{day}T10:{i:02d}:00", [], f"z{i}") for i in range(10)]
    rows += [_verdict(repo, f"{day}T09:00:30", [19], "b0"),
             _verdict(repo, f"{day}T09:01:30", [], "b1"),
             _verdict(repo, f"{day}T11:00:00", [40], "never-shown"),
             _command(repo, f"{day}T11:01:00", [19], armed=[19]),
             {"ts": f"{day}T11:02:00", "repo": str(repo), "target": "old.py",
              "scar_ids": [19], "count": 1, "demoted_ids": [19, 40],
              "demotion_reasons": {"19": "path-only"}}]
    return rows


def _small(repo, day="2026-09-02"):
    """1 edit showing scar 19, three scars matched, 3 zero-hit edits: rate 0.25."""
    rows = [_edit(repo, f"{day}T09:00:00", [19], "s0", block_capable=True,
                  demoted_ids=[19], demotion_reasons={"19": "cooldown"})]
    rows[0]["matched"] = {"total": 3, "content": 2, "path_only": 1}
    rows += [_edit(repo, f"{day}T09:0{i}:00", [], f"sz{i}") for i in range(1, 4)]
    return rows


def _json(capsys, *argv):
    capsys.readouterr()
    assert main([*argv, "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def _set(capsys, *roots, extra=()):
    args = [a for root in roots for a in ("--repo", str(root))]
    return _json(capsys, "stats", *args, *extra)


def _by_repo(data):
    return {g["repo"]: g for g in data["per_repo"]}


def test_shared_ids_stay_apart_and_rates_come_from_pooled_counts(env, capsys):
    a, b = env["repo-a"], env["repo-b"]
    _write(_big(a) + _small(b))
    data = _set(capsys, a, b)
    nineteen = {e["repo"]: e["count"] for e in data["per_scar"] if e["id"] == 19}
    assert nineteen == {str(a): 32, str(b): 1}
    assert [(-e["count"], e["id"], e["repo"]) for e in data["per_scar"]] == sorted(
        (-e["count"], e["id"], e["repo"]) for e in data["per_scar"])
    assert data["edits_observed"] == 44
    assert data["injection_rate"] == round(31 / 44, 3)  # not mean(0.75, 0.25)
    assert data["cofires_per_edit"] == 33 / 31          # not mean(1, 3)
    assert data["path_only_ratio"] == 1 / 33            # not mean(0, 1/3)
    assert data["armed_firings"] == 30 and data["command_firings"] == 1
    assert data["demotions"] == 3 and data["demotions_path_only"] == 1
    assert data["demotions_cooldown"] == 1 and data["demotions_reason_unknown"] == 1
    assert data["retrieval_misses"] == 1
    # one repo saw a block-capable firing, so the claim is false for the set
    assert data["all_firings_advisory"] is False
    assert _by_repo(data)[str(a)]["all_firings_advisory"] is False  # an unknown row


@pytest.mark.parametrize("window", [(), ("--since", "2026-09-01", "--until", "2026-09-01")],
                         ids=["all", "window"])
@pytest.mark.parametrize("trim", [None, "3", "0"], ids=["no-gc", "gc3", "gc0"])
def test_one_repo_equals_the_plain_view_for_every_key(env, capsys, window, trim):
    a = env["repo-a"]
    _write(_big(a) + _small(a) + _big(env["secret-client"]))
    if trim is not None:
        _json(capsys, "gc", "--max-firings", trim)
    plain = _json(capsys, "stats", *window)
    chosen = _set(capsys, a, extra=window)
    (group,) = chosen["per_repo"]
    assert group["repo"] == plain.pop("repo") == str(a)
    per_scar = [{k: v for k, v in e.items() if k != "repo"} for e in chosen["per_scar"]]
    assert per_scar == plain.pop("per_scar")
    for key, value in plain.items():
        if key in PER_REPO_ONLY:
            assert group[key] == value, key
            assert key not in chosen
        else:
            assert chosen[key] == value, key
            if key in group:
                assert group[key] == value, key


def test_every_stage_and_health_key_reaches_both_levels(env, capsys):
    a, b = env["repo-a"], env["repo-b"]
    _write(_big(a) + _small(b))
    data = _set(capsys, a, b)
    for block in (data, *data["per_repo"]):
        assert STAGE_KEYS | HEALTH_KEYS <= block.keys()


def test_every_stage_and_health_key_has_a_pooling_rule():
    from scar.cli import ANY_KEYS, RECOMPUTED_KEYS, SUMMED_KEYS
    groups = (SUMMED_KEYS, ANY_KEYS, RECOMPUTED_KEYS)
    assert sum(map(len, groups)) == len(STAGE_KEYS | HEALTH_KEYS)
    assert SUMMED_KEYS | ANY_KEYS | RECOMPUTED_KEYS == STAGE_KEYS | HEALTH_KEYS


def test_a_repo_without_records_adds_nothing(env, capsys, tmp_path):
    a, empty = env["repo-a"], env["repo-empty"]
    bare = (tmp_path / "no-store").resolve()
    _write(_big(a))
    alone, data = _set(capsys, a), _set(capsys, a, empty, bare)
    for key in STAGE_KEYS | HEALTH_KEYS:
        assert data[key] == alone[key], key
    assert data["per_scar"] == alone["per_scar"]
    groups = _by_repo(data)
    assert groups[str(empty)]["never_fired"] == [19, 40]
    assert groups[str(empty)]["most_fired"] is None
    assert groups[str(empty)]["injection_rate"] is None
    assert groups[str(bare)]["never_fired"] is None  # no store to read, not []


def test_only_empty_repos_give_null_rates(env, capsys):
    _write([])
    data = _set(capsys, env["repo-empty"])
    for key in ("injection_rate", "cofires_per_edit", "path_only_ratio",
                "last_fired_age_days"):
        assert data[key] is None, key
    assert data["per_scar"] == []


def test_mixed_zero_hit_logging_refuses_the_pooled_rate(env, capsys):
    a, b = env["repo-a"], env["repo-b"]
    _write(_big(a) + [_edit(b, "2026-09-02T09:00:00", [19], "n1")])
    data = _set(capsys, a, b)
    assert data["injection_rate"] is None
    assert data["edits_observed"] == 41
    rates = {r: g["injection_rate"] for r, g in _by_repo(data).items()}
    assert rates == {str(a): 0.75, str(b): None}


def test_a_broken_install_in_one_repo_is_not_hidden_by_the_others(env, capsys):
    a, b = env["repo-a"], env["repo-b"]
    silent = [_edit(a, "2026-09-02T09:00:00", [19], "p1", armed=[19])]
    _write(silent + [_verdict(b, "2026-09-02T09:00:00", [19], "v1")])
    data = _set(capsys, a, b)
    assert data["instrument_disconnected"] is True
    assert data["posttool_silent"] is True
    assert data["retrieval_misses"] is None  # never 0 for the refused repo
    assert _by_repo(data)[str(a)]["retrieval_misses"] == 0


def test_command_only_scars_stay_not_measurable(env, capsys):
    a, b = env["repo-a"], env["repo-b"]
    _write([_command(a, "2026-09-01T09:00:00", [19], armed=[19]),
            _command(b, "2026-09-01T09:00:00", [19], armed=[19])])
    data = _set(capsys, a, b)
    assert [(e["count"], e["command_count"], e["violations"])
            for e in data["per_scar"]] == [(1, 1, None), (1, 1, None)]
    assert data["command_firings"] == 2 and data["armed_firings"] == 0
    assert data["compliance"]["rate"] is None


def test_findings_that_need_one_store_stay_per_repo(env, capsys):
    a, b = env["repo-a"], env["repo-b"]
    _write(_big(a) + _small(b))
    data = _set(capsys, a, b)
    assert not set(PER_REPO_ONLY) & data.keys()
    groups = _by_repo(data)
    assert [adv["id"] for adv in groups[str(a)]["advisories"]] == [19]
    assert groups[str(b)]["advisories"] == []
    assert groups[str(b)]["most_fired"] == 19
    assert groups[str(b)]["never_fired"] == [40]


def test_nothing_outside_the_set_is_named(env, capsys):
    a, secret = env["repo-a"], env["secret-client"]
    rows = _big(a) + _big(secret) + [_edit(secret, "2026-09-03T09:00:00", [987654], "x")]
    _write(rows)
    _json(capsys, "gc", "--max-firings", "5")
    for extra in ((), ("--since", "2026-09-01")):
        args = ["stats", "--repo", str(a), *extra]
        capsys.readouterr()
        assert main(args) == 0
        assert main([*args, "--json"]) == 0
        out = capsys.readouterr()
        assert "secret-client" not in out.out + out.err
        assert "987654" not in out.out.replace(str(a.parent), "")


def test_plain_output_lists_scars_per_repo_and_pooled_stages(env, capsys):
    a, b = env["repo-a"], env["repo-b"]
    _write(_big(a) + _small(b))
    capsys.readouterr()
    assert main(["stats", "--repo", str(a), "--repo", str(b)]) == 0
    text = capsys.readouterr().out
    lines = text.splitlines()
    first, second = lines.index(f"  {a}"), lines.index(f"  {b}")
    assert any(ln.startswith("    #19: 32 fire(s)") for ln in lines[first:second])
    assert any(ln.startswith("    #19: 1 fire(s)") for ln in lines[second:])
    assert "    never fired: #40" in lines
    assert "    advisory: #19 = 100% of firings" in text
    assert "  retrieval: 70.5% of 44 observed edit(s)" in text
    assert "  demotions: 3 scar(s)" in text
    assert "retrieval is a LOWER BOUND" in text
