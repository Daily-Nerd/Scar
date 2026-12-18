"""Shapes with two readings fail closed (#532, owner ruling 1).

A dash alone on its line, `key: # comment` over a deeper line, a `- key:` item
whose value is the next item, and a quoted-blank act or receipt: the reader
takes neither reading. The field is recorded unreadable, `scar lint` names it,
the scar is held back as broken instead of firing on a guess (or on a default),
and no command rewrites it. Where 0.40.0 read a value that a bare `#` made
data (violation, revives_if, condition), the reader still does.
"""
import pytest

from scar.lint import lint_text
from scar.model import UnreadableValue, parse_scar_text

HEAD = ["id: 7", "type: landmine", "title: Do not touch the cache", "severity: high",
        "confidence: 0.8", "created: 2026-01-01", 'authors: ["claude-code"]']


def doc(*mid: str, tail=("status: active",)) -> str:
    return "---\n" + "\n".join([*HEAD, *mid, *tail]) + "\n---\n\nBody.\n"


ANCHORS = ["anchors:", "  - path: src/cache.py"]
KINDS = {"path": ("path_anchors", "src/cache.py"), "pattern": ("pattern_anchors", '"cache_x"'),
         "symbol": ("symbol_anchors", "Cache.get"), "command": ("command_anchors", '"rm -rf"')}


def errors(text: str) -> list[str]:
    return [f.message for f in lint_text(text, today="2026-12-17") if f.level == "error"]


def assert_closed(text: str, *names: str, fires: bool = False):
    s = parse_scar_text(text)
    for name in names:
        assert name in s.unreadable_fields, (name, s.unreadable_fields)
        assert any(m.startswith(f"{name} ") for m in errors(text)), (name, errors(text))
    assert s.fires is fires
    with pytest.raises(UnreadableValue):
        s.to_text()
    return s


@pytest.mark.parametrize("kind", sorted(KINDS))
@pytest.mark.parametrize("indent", ["  ", " ", ""], ids=["same", "shallower", "col0"])
def test_dash_alone_before_a_key_that_is_not_deeper_is_unreadable_not_dropped(kind, indent):
    field, value = KINDS[kind]
    s = assert_closed(doc("anchors:", "  - path: src/cache.py", "  -", f"{indent}{kind}: {value}"),
                      field)
    assert s.blocked


def test_dash_alone_before_a_not_deeper_evidence_key_is_unreadable():
    assert_closed(doc(*ANCHORS, "evidence:", "  -", "  pr: 12"), "evidence", fires=True)


@pytest.mark.parametrize("key,line,default", [
    ("status", "status: archived", "active"), ("severity", "severity: low", "medium"),
    ("type", "type: fence", "deadend"), ("title", "title: Other", ""),
])
def test_dash_alone_before_a_deeper_scalar_is_unreadable_never_the_default(key, line, default):
    head = [h for h in HEAD if not h.startswith(f"{key}:")]
    text = ("---\n" + "\n".join([*head, "anchors:", "  - path: src/cache.py", "  -",
                                 f"    {line}", "status: active" if key != "status" else ""])
            + "\n---\n\nBody.\n")
    s = parse_scar_text(text)
    assert key in s.unreadable_fields
    assert getattr(s, key) != default or default == ""
    assert not s.fires  # never newly firing: the scalar is unreadable and the list too
    assert "path_anchors" in s.unreadable_fields  # the block it sits in is unreadable as well
    assert any(m.startswith(f"{key} ") for m in errors(text))
    with pytest.raises(UnreadableValue):
        s.to_text()


@pytest.mark.parametrize("key", ["severity", "status", "type", "created", "promoted_by",
                                 "promoted_from", "review_after", "confidence", "id"])
def test_comment_over_a_deeper_line_is_unreadable_not_the_deeper_line(key):
    value = {"confidence": "0.4", "id": "9"}.get(key, "critical")
    head = [h for h in HEAD if not h.startswith(f"{key}:")]
    tail = ["status: active"] if key != "status" else []
    mid = [*ANCHORS, f"{key}: # tuned later", f"    {value}"]
    s = parse_scar_text("---\n" + "\n".join([*head, *mid, *tail]) + "\n---\n\nBody.\n")
    assert key in s.unreadable_fields
    assert str(getattr(s, key)) not in (value, "0.4", 9)


@pytest.mark.parametrize("key", ["title", "violation", "revives_if"])
def test_a_hash_value_is_data_for_the_fields_that_keep_it(key):
    head = [h for h in HEAD if not h.startswith(f"{key}:")]
    text = ("---\n" + "\n".join([*head, *ANCHORS, f"{key}: # tuned later", "    next line",
                                 "status: active"]) + "\n---\n\nBody.\n")
    s = parse_scar_text(text)
    assert getattr(s, key) == "# tuned later"
    assert s.unreadable_fields == []


def test_a_condition_that_starts_with_a_hash_is_data():
    s = parse_scar_text(doc(*ANCHORS, "expires:", "  condition: #later"))
    assert s.expires_condition == "#later" and s.unreadable_fields == []


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_an_item_whose_value_is_the_next_item_is_unreadable(kind):
    field, value = KINDS[kind]
    text = doc("anchors:", f"  - {kind}:", f"    - {kind}: {value}")
    assert_closed(text, field)


@pytest.mark.parametrize("key", ["promotion_act", "promotion_receipt"])
@pytest.mark.parametrize("value", ['""', "''", '" "', "' '"])
def test_a_quoted_blank_act_or_receipt_is_unreadable_everywhere(key, value):
    text = doc(*ANCHORS, f"{key}: {value}")
    s = parse_scar_text(text)
    assert key in s.unreadable_fields and getattr(s, key) == ""
    assert any(m.startswith(f"{key} ") for m in errors(text))
    with pytest.raises(UnreadableValue):
        s.to_text()
