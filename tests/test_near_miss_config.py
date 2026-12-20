"""`near_miss.scars` in `.scars/config.json` (#550): which scars have their
near misses captured. Opt-in. A preference key, so an invalid value never
fails `config.load` (the same load gates signing and `scar promote`): it reads
as None, which is capture off, and the problem travels as data."""
import json
import subprocess

import pytest

from scar import config
from scar.cli import main
from scar.config import ConfigError
from scar.store import init_scars

CANDIDATE = '''---
type: fence
title: Cand
severity: low
confidence: 0.5
created: 2026-12-18
authors: ["claude-code"]
anchors:
  - path: payments/
evidence:
  - commit: aaa1111
status: candidate
---

Body.
'''


@pytest.fixture
def scars(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    init_scars(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    return tmp_path / ".scars"


def _write(scars, raw):
    (scars / "config.json").write_text(raw if isinstance(raw, str) else json.dumps(raw))


def test_no_config_and_no_key_mean_capture_off_and_no_problem(scars):
    for cfg in (config.load(scars), (_write(scars, {}), config.load(scars))[1]):
        assert cfg.near_miss_scars is None
        assert cfg.observed_scar_ids() == frozenset()
        assert cfg.problems == ()


def test_a_valid_list_parses_to_a_set_of_ids(scars):
    _write(scars, {"near_miss": {"scars": [19, 3, 19]}})
    cfg = config.load(scars)
    assert cfg.near_miss_scars == frozenset({3, 19})
    assert cfg.observed_scar_ids() == frozenset({3, 19})
    assert cfg.problems == ()


def test_an_empty_list_is_valid_and_captures_nothing(scars):
    _write(scars, {"near_miss": {"scars": []}})
    cfg = config.load(scars)
    assert cfg.near_miss_scars == frozenset()
    assert cfg.problems == ()


def test_extra_keys_inside_near_miss_are_ignored(scars):
    _write(scars, {"near_miss": {"scars": [1], "future": True}})
    assert config.load(scars).near_miss_scars == frozenset({1})


@pytest.mark.parametrize("bad", [
    "scars", ["a"], 7, None, True,                  # near_miss itself is not an object
    {},                                              # no scars key
    {"scars": "19"}, {"scars": 19}, {"scars": None}, {"scars": {"19": 1}},
    {"scars": ["19"]}, {"scars": [19, "x"]}, {"scars": [True]}, {"scars": [1.5]},
    {"scars": [0]}, {"scars": [-3]}, {"scars": [19, None]}, {"scars": [[19]]},
], ids=repr)
def test_an_invalid_value_never_fails_the_load_and_is_a_problem(scars, bad):
    _write(scars, {"near_miss": bad})
    cfg = config.load(scars)            # must not raise
    assert cfg.near_miss_scars is None  # not an empty set: a bad value is not a value
    assert cfg.observed_scar_ids() == frozenset()
    assert len(cfg.problems) == 1 and "near_miss" in cfg.problems[0]


def test_a_bad_near_miss_does_not_disturb_the_other_keys(scars):
    _write(scars, {"near_miss": "x", "candidate_review_after_matches": 4})
    cfg = config.load(scars)
    assert cfg.candidate_review_after_matches == 4
    assert cfg.near_miss_scars is None


def test_signing_keys_still_raise_next_to_a_bad_near_miss_key(scars):
    _write(scars, {"near_miss": "x"})
    assert config.load(scars).problems          # alone: data, not an error
    _write(scars, {"signed_from": "x"})
    with pytest.raises(ConfigError):            # alone: raises, as before
        config.load(scars)
    _write(scars, {"near_miss": "x", "signed_from": "x"})
    with pytest.raises(ConfigError, match="signed_from"):
        config.load(scars)                      # together: the signing key wins


def test_lint_reports_a_bad_value_as_an_error_at_config_json(scars, capsys):
    _write(scars, {"near_miss": {"scars": ["19"]}})
    rc = main(["lint", "--json"])
    findings = json.loads(capsys.readouterr().out)["findings"]
    errs = [f for f in findings if f["level"] == "error" and f["file"].endswith("config.json")]
    assert rc == 1
    assert len(errs) == 1 and "near_miss" in errs[0]["message"]


def test_lint_is_quiet_about_a_valid_or_absent_key(scars, capsys):
    _write(scars, {"near_miss": {"scars": [19]}})
    assert main(["lint", "--json"]) == 0
    findings = json.loads(capsys.readouterr().out)["findings"]
    assert not [f for f in findings if f["file"].endswith("config.json")]


def test_promote_still_succeeds_with_a_bad_near_miss_value(scars, capsys):
    (scars / "candidates").mkdir(exist_ok=True)
    (scars / "candidates" / "a.md").write_text(CANDIDATE)
    _write(scars, {"near_miss": {"scars": "x"}})
    rc = main(["promote", "a.md", "--reviewer", "t"])
    out = capsys.readouterr()
    assert rc == 0, out.out + out.err
    assert any(p.name.startswith("0001-") for p in scars.glob("*.md"))


def test_experiments_key_has_one_parser():
    """One parser: these config key names are spelled in config.py and nowhere else
    in src. The near-miss row kind and the old harvest directory (#106)
    are values, never lookups in a config object."""
    import ast
    from pathlib import Path
    src = Path(config.__file__).parent
    for path in sorted(src.glob("*.py")):
        if path.name == "config.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        kind_values = {id(n.value) for n in ast.walk(tree)
                       if isinstance(n, ast.Assign) and path.name == "firing_log.py"
                       and any(isinstance(t, ast.Name) and t.id == "NEAR_MISS_KIND"
                               for t in n.targets)}
        old_path = {id(n.args[0]) for n in ast.walk(tree) if path.name == "cli.py"
                    and isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                    and n.func.id == "Path" and len(n.args) == 1
                    and isinstance(n.args[0], ast.Constant) and n.args[0].value == "experiments"}
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and node.value in ("near_miss", "experiments")
                    and id(node) not in kind_values | old_path):
                raise AssertionError(f"{path.name}:{node.lineno} spells the {node.value} key")
