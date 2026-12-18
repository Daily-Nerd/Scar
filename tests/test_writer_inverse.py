"""The writer is the exact inverse of the reader (#532, ruling 2).

For every single-line field `Scar.to_text` writes the value bare only if the
reader reads that bare text back as the same value, quotes it when that reads
back, and refuses when no spelling does. One rule for all fields, proven here
over the whole parity corpus and a seeded fuzz of values, not per character.
"""
import dataclasses
import random
import subprocess
import sys
from pathlib import Path

import pytest

from scar.cli import main
from scar.model import (LineBreakInField, Scar, UnreadableValue, parse_scar_text)
from scar.store import init_scars

sys.path.insert(0, str(Path(__file__).resolve().parent))
from parity import snapshot  # noqa: E402

corpus = snapshot.sibling("corpus")

# Compared after a round trip. `unreadable_fields` and `amends_raw` describe how a
# text was read, not what it says; the body is stripped on both sides.
SKIP = ("unreadable_fields", "amends_raw")


def readable_fields(scar: Scar) -> dict:
    out = {f.name: getattr(scar, f.name) for f in dataclasses.fields(Scar) if f.name not in SKIP}
    out["body"] = out["body"].strip()
    return out


@pytest.mark.parametrize("case", [c for c in corpus.build_cases()], ids=lambda c: c.case_id)
def test_a_readable_scar_reads_back_as_itself_after_to_text(case):
    scar = parse_scar_text(case.text)
    if scar.unreadable_fields:
        pytest.skip("an unreadable field is refused, not written (tests/test_unreadable_refusal.py)")
    try:
        text = scar.to_text()
    except UnreadableValue as exc:  # only a scar with no title, or one holding blanks
        assert "missing" in str(exc) or "blank" in str(exc) or "unreadable" in str(exc), exc
        return
    assert readable_fields(parse_scar_text(text)) == readable_fields(scar)


ALPHABET = list("ab x#\"':-[],\u00a0\t") + ["  #", " # ", "\"a\"", "'b'", "#x", ": "]
SCALARS = ("type", "title", "severity", "created", "promoted_by", "promoted_by_source",
           "promoted_from", "promotion_act", "promotion_receipt", "review_after", "status",
           "amends_base")
QUOTED = ("violation", "revives_if", "expires_condition")
LISTS = ("path_anchors", "symbol_anchors", "pattern_anchors", "command_anchors")


def _text(rng: random.Random) -> str:
    return "".join(rng.choice(ALPHABET) for _ in range(rng.randint(0, 6)))


def _scar(rng: random.Random) -> Scar:
    scar = Scar(id=7, title="T", type="landmine", severity="high", status="active",
                path_anchors=["src/a.py"], created="2026-01-01")
    for name in SCALARS + QUOTED:
        if rng.random() < 0.7:
            # promoted_by_source is None when absent, never ""
            setattr(scar, name, _text(rng) or (None if name == "promoted_by_source" else ""))
    for name in LISTS:
        setattr(scar, name, [_text(rng) for _ in range(rng.randint(0, 2))])
    scar.authors = [_text(rng) for _ in range(rng.randint(0, 2))]
    scar.evidence = [f"{rng.choice(['note', 'pr', 'issue', 'url'])}: {_text(rng)}"
                     for _ in range(rng.randint(0, 2))]
    scar.body = "Body."
    return scar


def test_fuzzed_values_read_back_as_themselves_or_are_refused():
    rng = random.Random(532)
    written = refused = 0
    for _ in range(1500):
        scar = _scar(rng)
        try:
            text = scar.to_text()
        except (UnreadableValue, LineBreakInField):
            refused += 1
            continue
        written += 1
        back = parse_scar_text(text)
        assert back.unreadable_fields == [] or back.unreadable_fields == scar.unreadable_fields, (
            text, back.unreadable_fields)
        assert readable_fields(back) == readable_fields(scar), text
    assert written > 100 and refused > 100  # blanks are refused, the rest is written


@pytest.mark.parametrize("name,value", [
    ("promoted_by", "#sec-team"), ("promoted_by", " Alice "), ("promoted_by", "Alice #1"),
    ("promoted_by", "'x'"), ("severity", "#x"), ("type", "#t"), ("created", "#d"),
    ("promoted_from", "#c.md"), ("review_after", "#2027"), ("title", " T "), ("title", "#T"),
    ("status", "#s"), ("promotion_act", "AAA # x"), ("promotion_receipt", "'r'"),
])
def test_a_value_a_bare_write_would_misread_is_written_quoted(name, value):
    scar = Scar(id=7, title="T", type="landmine", severity="high", status="active",
                path_anchors=["src/a.py"])
    setattr(scar, name, value)
    back = parse_scar_text(scar.to_text())
    assert getattr(back, name) == value
    assert back.unreadable_fields == []


@pytest.mark.parametrize("value", [
    '"a" and "b"', "''", '""', "'x' y", '"looks fine (by Alice, explicit)"', "'x'", '"x"',
    "plain", "a # b", '"a" # c',
])
def test_an_evidence_value_is_held_as_the_value_and_written_to_read_back_as_itself(value):
    """Evidence is ONE form (the value, its quote pair removed): a hand-written
    value that itself starts and ends in quotes is not 'already written'."""
    scar = Scar(id=7, title="T", type="landmine", severity="high", status="active",
                path_anchors=["src/a.py"], evidence=[f"note: {value}", f"issue: {value}"])
    back = parse_scar_text(scar.to_text())
    assert back.evidence == scar.evidence
    assert back.unreadable_fields == []


def test_a_promoter_source_without_a_promoter_is_kept():
    scar = Scar(id=7, title="T", path_anchors=["src/a.py"], promoted_by_source="explicit")
    assert parse_scar_text(scar.to_text()).promoted_by_source == "explicit"


@pytest.mark.parametrize("field", ["promoted_by", "severity"])
def test_challenge_keeps_a_value_that_starts_with_a_hash(tmp_path, monkeypatch, field):
    """D1 and D2: `promoted_by: '#sec-team'` and `severity: '#x'` survive the
    rewrite `scar challenge` does; the bare write read back as empty."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    init_scars(tmp_path)
    text = (corpus.render(corpus.LINES).replace("id: 7", "id: 1")
            .replace("promoted_by: Alice", "promoted_by: '#sec-team'" if field == "promoted_by"
                     else "promoted_by: Alice")
            .replace("severity: high", "severity: '#x'" if field == "severity" else "severity: high"))
    f = tmp_path / ".scars" / "0001-x.landmine.md"
    f.write_text(text)
    before = parse_scar_text(text)
    assert main(["challenge", "1", "--reason", "r", "--reviewer", "rv"]) == 0
    after = parse_scar_text(f.read_text())
    assert getattr(after, field) == getattr(before, field)
    assert after.unreadable_fields == []
