"""Only explicit, unambiguous opt-ins can suppress a reminder (#563)."""
import json
import subprocess

import pytest

from scar import config
from scar.cli import main
from scar.store import init_scars


def experiment(**changes):
    return dict({"id": "retry-v1", "scars": [1, 2], "share": 0.25, "assign": "v1",
                 "prereg_sha256": "ab" * 32, "enabled": True}, **changes)


def write(scars, experiments, **other):
    raw = {"experiments": experiments, **other}
    (scars / "config.json").write_text(json.dumps(raw), encoding="utf-8")
    return config.load(scars)


def test_no_experiment_is_the_default(tmp_path):
    assert config.load(tmp_path).holdout == ()
    for raw in ({}, {"future": []}, {"holdout": []}):
        assert write(tmp_path, raw) == config.Config()


def test_typed_experiments_extend_only_the_observed_set(tmp_path):
    enabled = experiment(id="0" + "a" * 60 + ".-_", scars=[1, 2, 2])
    disabled = experiment(id="b", scars=[2, 3], enabled=False)
    cfg = write(tmp_path, {"holdout": [enabled, disabled]}, near_miss={"scars": [2, 4]})
    assert cfg.holdout == (
        config.HoldoutExperiment(enabled["id"], frozenset({1, 2}), 0.25, "v1", "ab" * 32, True),
        config.HoldoutExperiment("b", frozenset({2, 3}), 0.25, "v1", "ab" * 32, False),
    )
    assert cfg.near_miss_scars == {2, 4}
    assert cfg.observed_scar_ids() == {1, 2, 4}
    assert cfg.problems == ()


@pytest.mark.parametrize("raw", [None, [], "x", {"holdout": None}, {"holdout": {}},
                                 {"holdout": ["x"]}, {"holdout": [[]]}])
def test_wrong_shape_is_a_lint_problem(tmp_path, raw):
    cfg = write(tmp_path, raw)
    assert cfg.holdout == () and not cfg.observed_scar_ids()
    assert len(cfg.problems) == 1 and "experiments" in cfg.problems[0]


@pytest.mark.parametrize("key", experiment())
def test_every_field_is_required(tmp_path, key):
    missing = experiment()
    del missing[key]
    cfg = write(tmp_path, {"holdout": [missing]})
    assert cfg.holdout == () and key in cfg.problems[0]


@pytest.mark.parametrize(("key", "value"), [
    ("id", ""), ("id", "a" * 65), ("id", "_a"), ("id", "a|b"), ("id", "A"),
    ("id", []), ("id", "a\n"), ("id", "x\x00y"),
    ("scars", []), ("scars", [True]), ("scars", [0]), ("scars", [-1]),
    ("scars", ["1"]), ("scars", [1.0]), ("scars", [[1]]), ("scars", 1),
    ("share", 0), ("share", -1), ("share", 1), ("share", 2), ("share", "0.5"),
    ("share", True), ("share", None), ("share", float("nan")), ("share", float("inf")),
    ("assign", "v2"), ("assign", ["v1"]), ("enabled", 1), ("enabled", "false"),
    ("prereg_sha256", "A" * 64), ("prereg_sha256", "g" * 64), ("prereg_sha256", "f" * 63),
    ("prereg_sha256", None),
])
def test_invalid_entry_never_hides_a_scar_or_disables_an_unrelated_study(tmp_path, key, value):
    entries = [experiment(**{key: value}), experiment(id="ok", scars=[6])]
    cfg = write(tmp_path, {"holdout": entries}, candidate_review_after_matches=9)
    assert [e.id for e in cfg.holdout] == ["ok"]
    assert cfg.observed_scar_ids() == {6}
    assert cfg.candidate_review_after_matches == 9
    assert len(cfg.problems) == 1
    assert "experiments.holdout[0]" in cfg.problems[0] and key in cfg.problems[0]


@pytest.mark.parametrize("other", [
    experiment(scars=[3], enabled=False),  # duplicate id, even if disabled
    experiment(id="overlap", scars=[2, 3]),  # two enabled claims on one scar
    experiment(id="broken", scars=[1], prereg_sha256=""),  # ambiguous even with a typo
    experiment(id="partial", scars=[1, "2"]),  # malformed list still claims 1
    experiment(id="partial", scars=[1, False]),
    experiment(id="partial", scars=[1, 0]),
])
def test_conflicts_drop_both_entire_entries_in_either_order(tmp_path, other):
    for pair in ([experiment(), other], [other, experiment()]):
        cfg = write(tmp_path, {"holdout": pair + [experiment(id="ok", scars=[4])]})
        assert [e.id for e in cfg.holdout] == ["ok"]
        assert cfg.observed_scar_ids() == {4}
        assert cfg.problems


def test_a_chain_of_overlaps_has_no_winner(tmp_path):
    entries = [experiment(), experiment(id="b", scars=[2, 3]), experiment(id="c", scars=[3])]
    cfg = write(tmp_path, {"holdout": entries})
    assert cfg.holdout == () and cfg.problems


def test_a_boolean_cannot_claim_a_different_studys_numeric_id(tmp_path):
    cfg = write(tmp_path, {"holdout": [experiment(), experiment(id="bad", scars=[True])]})
    assert [e.id for e in cfg.holdout] == ["retry-v1"]
    assert cfg.problems


def test_signing_errors_still_raise(tmp_path):
    with pytest.raises(config.ConfigError, match="signed_from"):
        write(tmp_path, {"holdout": [experiment(share=2)]}, signed_from="x")


def test_lint_surfaces_a_missing_pin_as_a_config_error(tmp_path, monkeypatch, capsys):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    init_scars(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    missing = experiment()
    del missing["prereg_sha256"]
    write(tmp_path / ".scars", {"holdout": [missing]})
    assert main(["lint", "--json"]) == 1
    findings = json.loads(capsys.readouterr().out)["findings"]
    (error,) = [f for f in findings if f["level"] == "error"]
    assert error["file"].endswith("config.json") and "prereg_sha256" in error["message"]
