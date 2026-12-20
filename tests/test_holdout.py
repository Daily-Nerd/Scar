"""Stable session assignment and replayable precheck metadata (#563)."""
import ast
import hashlib
from pathlib import Path

import pytest

from scar import disposition, firing_log, hooks


def session(i):
    return hooks.hash_session_key(hooks.CLAUDE_CODE_RUNTIME, f"example-{i}")


def entry(**changes):
    return dict({"experiment": "retry-v1", "arm": "held_out", "assign": "v1",
                 "share": 0.25, "prereg_sha256": "ab" * 32, "armed": True}, **changes)


def test_v1_vectors_and_stability():
    assert session(2) == "0410eb12563913b86475d6c4488de9a94cc32f0d72f217e66df8fd21652add46"
    for _ in range(2):
        assert disposition.assign_arm("retry-v1", session(2), 1, 0.25) == "held_out"
        assert disposition.assign_arm("retry-v1", session(7), 1, 0.25) == "treated"
    assert disposition.assign_arm("retry-v1", session(2), 1, 0.03) == "treated"


@pytest.mark.parametrize(("value", "arm"), [(2**62 - 1, "held_out"), (2**62, "treated")])
def test_v1_uses_strict_integer_comparison_of_the_first_64_bits(monkeypatch, value, arm):
    key = session(2)

    class Digest:
        def digest(self):
            return value.to_bytes(8, "big") + b"\xff" * 24

    def sha256(data):
        assert data == b"scar-holdout-v1\0retry-v1\0" + key.encode() + b"\0" + b"1"
        return Digest()

    monkeypatch.setattr(hashlib, "sha256", sha256)
    assert disposition.assign_arm("retry-v1", key, 1, 0.25) == arm


def test_v1_uses_the_requested_share_across_sessions():
    count = sum(disposition.assign_arm("retry-v1", session(i), 1, 0.5) == "held_out"
                for i in range(10_000))
    assert abs(count - 5_000) <= 4 * 50  # four binomial standard deviations
    assert count == 4995  # pin this version even if a new algorithm also looks balanced


def test_absent_is_unknown_and_empty_is_measured():
    assert firing_log.holdout_entries({}) is None
    assert firing_log.holdout_entries({"holdout": {}}) == {}
    assert not firing_log.held_out_ids({})


def test_read_held_ids_including_an_unarmed_one():
    raw = {"1": entry(), "2": entry(armed=False), "3": entry(arm="treated"),
           "4": entry(arm="unassigned")}
    row = {"holdout": raw}
    assert firing_log.holdout_entries(row) == {int(k): v for k, v in raw.items()}
    assert firing_log.held_out_ids(row) == {1, 2}
    assert firing_log.held_out_ids(row, armed_only=True) == {1}


@pytest.mark.parametrize("bad", [None, [], True, {}, entry(arm=[]), entry(arm="none"),
                                 entry(experiment=""), entry(share=2), entry(assign="v2"),
                                 entry(armed=1), entry(prereg_sha256=False)])
def test_bad_entry_cannot_spoil_another_assignment(bad):
    row = {"holdout": {"0": entry(), "01": entry(), "2": bad, "3": entry(), "x": entry()}}
    assert firing_log.holdout_entries(row) == {2: None, 3: entry()}
    assert firing_log.held_out_ids(row) == {3}


def test_oversized_decimal_id_does_not_hide_other_entries():
    row = {"holdout": {"9" * 10_000: entry(), "1": entry()}}
    assert firing_log.holdout_entries(row)[1] == entry()


def test_missing_pin_can_only_identify_the_study_for_a_problem_report():
    bad = entry()
    del bad["prereg_sha256"]
    row = {"holdout": {"1": bad}}
    assert firing_log.holdout_entries(row) == {1: None}
    assert firing_log.held_out_ids(row) == set()
    assert firing_log.holdout_entries(row, allow_missing_pin=True) == {
        1: entry(prereg_sha256=None)}


@pytest.mark.parametrize("malformed", [[], 1, True, "wrong", None])
def test_bad_map_is_unknown(malformed):
    assert firing_log.holdout_entries({"holdout": malformed}) is None
    assert not firing_log.held_out_ids({"holdout": malformed})


def test_no_scar_specific_code():
    """The example scar is an input to a study, never a source constant."""
    src = Path(disposition.__file__).parent
    for name in ("disposition", "config", "firing_log", "hooks", "codex", "cascade",
                 "near_miss", "holdout_stats"):
        tree = ast.parse((src / f"{name}.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant):
                assert node.value not in (19, "19"), f"{name}:{node.lineno}"
