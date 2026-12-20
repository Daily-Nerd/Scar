"""The pure show/demote/block decision (#545, slice 1a, batch B).

Expectations are read off the batch A goldens (tests/fixtures/golden/
disposition.json), which captured what each host does on unmodified main.
The call sites now route through this module; tests/test_disposition_golden.py
pins their output and tests/test_disposition_census.py pins the single owner.
This file pins the owner in isolation.
"""

import json
from pathlib import Path

import pytest

from scar import disposition as d
from scar.disposition import (
    BLOCK, DEMOTED, FULL, HELD_OUT, SURFACE_ONLY, Disposition, dispose,
    render_inputs, row_fields, unblock,
)
from scar.match import ScarMatch
from scar.model import Scar

GOLDEN = json.loads((Path(__file__).resolve().parent / "fixtures" / "golden"
                     / "disposition.json").read_text(encoding="utf-8"))

CONTENT = ("path", "content_pattern")
PATH_ONLY = ("path",)


def m(scar_id, matched_by=CONTENT):
    scar = Scar(type="fence", title=f"Scar {scar_id}", id=scar_id,
                severity="high", confidence=0.9, status="active", body="Body.")
    return ScarMatch(scar=scar, source=Path("x"), rank=1.0, anchor_strength=1.0,
                     matched_by=tuple(matched_by), path="payments/a.py")


def kinds(result):
    return [(x.match.scar.id, x.kind, x.reason) for x in result]


def shown(*ids):
    return lambda match: match.scar.id in ids


# --- group 1: the outcome table, per channel ---------------------------------

def test_reason_codes_and_prose_are_owned_here():
    assert d.DEMOTED_PATH_ONLY == "path-only"
    assert d.DEMOTED_COOLDOWN == "cooldown"
    assert d.DEMOTION_PROSE == {"path-only": "path-only match",
                                "cooldown": "already shown in the last 4h"}


@pytest.mark.parametrize("channel", ["edit", "pull"])
def test_edit_and_pull_content_match_is_full(channel):
    # golden claude_edit_full_and_path_only, inject_full_and_path_only
    assert kinds(dispose([m(1)], channel)) == [(1, FULL, None)]


@pytest.mark.parametrize("channel", ["edit", "pull"])
def test_edit_and_pull_path_only_is_demoted_with_the_path_only_code(channel):
    assert kinds(dispose([m(3, PATH_ONLY)], channel)) == [(3, DEMOTED, "path-only")]


def test_edit_cooldown_demotes_a_content_match():
    # golden claude_edit_cooldown, second step: #1 cooldown, #3 still path-only
    result = dispose([m(1), m(3, PATH_ONLY)], "edit", already_shown=shown(1, 3))
    assert kinds(result) == [(1, DEMOTED, "cooldown"), (3, DEMOTED, "path-only")]


def test_edit_path_only_wins_over_cooldown():
    assert kinds(dispose([m(3, PATH_ONLY)], "edit", already_shown=shown(3))) == [
        (3, DEMOTED, "path-only")]


def test_pull_has_no_cooldown():
    # golden inject_after_hook_firing: a recently fired scar renders in full
    assert kinds(dispose([m(1)], "pull", already_shown=shown(1))) == [(1, FULL, None)]


def test_command_is_full_then_cooldown_and_never_path_only():
    # goldens claude_command_full / claude_command_cooldown
    assert kinds(dispose([m(2, ("command",))], "command")) == [(2, FULL, None)]
    assert kinds(dispose([m(2, ("command",))], "command", already_shown=shown(2))) == [
        (2, DEMOTED, "cooldown")]
    # today's command path never asks for a content signal
    assert kinds(dispose([m(2, PATH_ONLY)], "command")) == [(2, FULL, None)]


def test_windsurf_content_match_blocks_and_path_only_is_surface_only():
    # golden windsurf_write_block: #1 blocks, #3 goes to stdout only
    result = dispose([m(1), m(3, PATH_ONLY)], "windsurf")
    assert kinds(result) == [(1, BLOCK, None), (3, SURFACE_ONLY, None)]


def test_windsurf_already_fired_is_surface_only_and_never_demoted():
    # goldens windsurf_write_retry / windsurf_command_retry
    assert kinds(dispose([m(1)], "windsurf", already_shown=shown(1))) == [
        (1, SURFACE_ONLY, None)]


def test_order_is_preserved_and_every_match_gets_one_disposition():
    ms = [m(5), m(3, PATH_ONLY), m(1), m(4, PATH_ONLY)]
    for channel in ("edit", "command", "windsurf", "pull"):
        assert [x.match for x in dispose(ms, channel)] == ms


def test_empty_matches_give_empty_result():
    assert dispose([], "edit") == []


def test_unknown_channel_is_a_programming_error():
    with pytest.raises(ValueError):
        dispose([m(1)], "codex")


def test_dispose_is_pure():
    ms = [m(1)]
    called = []
    dispose(ms, "edit", already_shown=lambda x: called.append(x) or False)
    assert called == ms  # asked once per match, nothing else observable


# --- group 2: apply holdout only to reminders the host would deliver ----------

def assignment(arm="held_out"):
    return d.Assignment("retry-v1", arm, 0.25, "v1", "ab" * 32)

def test_pull_rejects_an_arm_resolver():
    with pytest.raises(ValueError):
        dispose([m(1)], "pull", arm_of=lambda match: assignment("treated"))


@pytest.mark.parametrize(("channel", "kinds_in", "recent"), [
    ("edit", CONTENT, False), ("edit", PATH_ONLY, False), ("edit", CONTENT, True),
    ("command", ("command",), False), ("command", ("command",), True),
    ("windsurf", CONTENT, False),
])
def test_holdout_suppresses_an_eligible_match_and_its_demotion(channel, kinds_in, recent):
    match = m(1, kinds_in)
    called = []
    ds = dispose([match], channel, already_shown=lambda _: recent,
                 arm_of=lambda item: called.append(item) or assignment())
    assert called == [match]
    assert kinds(ds) == [(1, HELD_OUT, None)]
    assert ds[0].arm == "held_out"
    assert d.visible_matches(ds) == []
    assert row_fields(ds) == {
        "demoted_ids": [], "demotion_reasons": {},
        "holdout": {"1": {"experiment": "retry-v1", "arm": "held_out", "share": 0.25,
                          "assign": "v1", "prereg_sha256": "ab" * 32, "armed": False}},
    }


def test_surface_only_never_asks_for_an_arm():
    ds = dispose([m(1), m(2, PATH_ONLY)], "windsurf", already_shown=shown(1),
                 arm_of=lambda _: pytest.fail("surface-only is not an exposure"))
    assert kinds(ds) == [(1, SURFACE_ONLY, None), (2, SURFACE_ONLY, None)]
    assert all(x.arm is None for x in ds)
    assert row_fields(ds)["holdout"] == {}
    assert d.visible_matches(ds) == []


@pytest.mark.parametrize("arm", ["treated", "unassigned"])
def test_shown_experimental_match_keeps_the_normal_demotion(arm):
    match = m(1, PATH_ONLY)
    ds = dispose([match], "edit", arm_of=lambda _: assignment(arm))
    assert kinds(ds) == [(1, DEMOTED, "path-only")]
    assert d.visible_matches(ds) == [match]
    assert row_fields(ds)["holdout"]["1"]["arm"] == arm
    assert row_fields(ds)["demotion_reasons"] == {"1": "path-only"}


@pytest.mark.parametrize("channel", ["edit", "windsurf"])
def test_header_excludes_the_hidden_slot_even_at_the_cap(channel):
    from scar.cascade import _block_text
    from scar.render import injection_context
    ds = dispose([m(1), m(2)], channel, arm_of=lambda x: assignment() if x.scar.id == 1 else None)
    assert [x.scar.id for x in d.visible_matches(ds)] == [2]
    visible = render_inputs(ds, 2)
    if channel == "windsurf":
        text = _block_text(visible.block, visible.visible_total)
    else:
        text = injection_context(visible.full, [], Path(".scars"), matched_total=visible.visible_total)
    assert "of 2" not in text and "Scar 1" not in text and "Scar 2" in text
    # Two top slots, one hidden. A third (capped) scar never takes its place.
    capped = render_inputs(ds, 3)
    assert capped.visible_total == 2
    assert len(capped.block + capped.full) == 1


@pytest.mark.parametrize("channel", ["edit", "command", "windsurf", "pull"])
def test_no_experiment_produces_no_held_out(channel):
    ms = [m(1), m(3, PATH_ONLY), m(2, ("command",))]
    for shown_ids in ((), (1, 2, 3)):
        assert all(x.kind != HELD_OUT
                   for x in dispose(ms, channel, already_shown=shown(*shown_ids)))


# --- group 3: render inputs, row fields, unblock -----------------------------

def test_render_inputs_split_full_demoted_block():
    ds = dispose([m(1), m(3, PATH_ONLY)], "edit")
    r = render_inputs(ds, 2)
    assert [s.id for s in r.full] == [1]
    assert [(s.id, p) for s, p in r.demoted] == [(3, "path-only match")]
    assert r.block == []
    assert r.visible_total == 2


def test_render_inputs_windsurf_block_list():
    r = render_inputs(dispose([m(1), m(3, PATH_ONLY)], "windsurf"), 2)
    assert [s.id for s in r.block] == [1]
    assert r.full == [] and r.demoted == []


def test_cooldown_prose_matches_the_golden_text():
    r = render_inputs(dispose([m(1)], "edit", already_shown=shown(1)), 1)
    step = GOLDEN["claude_edit_cooldown"]["steps"][1]["stdout"]
    assert r.demoted[0][1] in step
    assert r.demoted[0][1] == "already shown in the last 4h"


def test_visible_total_never_counts_a_held_out_match():
    ds = [Disposition(m(1), FULL, None, None),
          Disposition(m(2), HELD_OUT, None, assignment())]
    assert render_inputs(ds, 2).visible_total == 1
    assert render_inputs(ds, 5).visible_total == 4


def test_visible_total_none_stays_none():
    assert render_inputs(dispose([m(1)], "edit"), None).visible_total is None


def test_a_held_out_match_is_in_no_render_list():
    ds = [Disposition(m(1), HELD_OUT, None, assignment())]
    r = render_inputs(ds, 1)
    assert r.full == [] and r.demoted == [] and r.block == []


@pytest.mark.parametrize("golden,ms,channel,shown_ids,step_row", [
    ("claude_edit_full_and_path_only", [m(1), m(3, PATH_ONLY)], "edit", (), 0),
    ("claude_edit_cooldown", [m(1), m(3, PATH_ONLY)], "edit", (1,), 1),
    ("claude_command_cooldown", [m(2, ("command",))], "command", (2,), 1),
    ("codex_patch_two_targets", [m(1), m(3, PATH_ONLY)], "edit", (), 0),
    ("windsurf_write_block", [m(1), m(3, PATH_ONLY)], "windsurf", (), 0),
])
def test_row_fields_equal_what_the_golden_rows_carry(golden, ms, channel, shown_ids, step_row):
    row = GOLDEN[golden]["rows"][step_row]
    got = row_fields(dispose(ms, channel, already_shown=shown(*shown_ids)))
    assert got == {"demoted_ids": row["demoted_ids"],
                   "demotion_reasons": row["demotion_reasons"], "holdout": {}}


def test_row_fields_only_report_what_was_demoted():
    ds = [Disposition(m(1), HELD_OUT, "cooldown", assignment()),
          Disposition(m(3, PATH_ONLY), SURFACE_ONLY, "path-only", None),
          Disposition(m(4), FULL, None, None),
          Disposition(m(5, PATH_ONLY), DEMOTED, "path-only", None)]
    assert row_fields(ds)["demoted_ids"] == [5]
    assert row_fields(ds)["demotion_reasons"] == {"5": "path-only"}


def test_row_fields_skip_a_scar_without_an_id_in_the_reasons():
    ds = dispose([m(None, PATH_ONLY)], "edit")
    assert row_fields(ds)["demotion_reasons"] == {}


def test_unblock_turns_every_block_into_surface_only():
    # the Windsurf remember-failure fallback, golden windsurf_write_remember_failure
    ds = dispose([m(1), m(3, PATH_ONLY)], "windsurf")
    out = unblock(ds)
    assert kinds(out) == [(1, SURFACE_ONLY, None), (3, SURFACE_ONLY, None)]
    assert render_inputs(out, 2).block == []
    golden = GOLDEN["windsurf_write_remember_failure"]
    assert golden["rows"] == []
    assert "scar [#1]" in golden["steps"][0]["stdout"]


def test_the_module_imports_only_stdlib_and_match():
    import ast
    import sys
    src = Path(d.__file__).read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                assert node.module == "match"
            else:
                assert node.module.split(".")[0] in sys.stdlib_module_names
        elif isinstance(node, ast.Import):
            assert all(a.name.split(".")[0] in sys.stdlib_module_names for a in node.names)
