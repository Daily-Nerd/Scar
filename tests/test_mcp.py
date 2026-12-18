"""MCP tool dispatch."""

import json

import pytest

import scar.mcp as scar_mcp
from scar.mcp import TOOLS

from scar.mcp import _handle
from scar.store import init_scars

FENCE = """\
---
id: 1
type: fence
title: Sleep is 7s for vendor window
severity: critical
confidence: 0.9
created: 2026-06-09
authors: [mara]
anchors:
  - path: payments/
evidence:
  - commit: aaa1111
status: active
---

Do not lower the sleep.
"""


@pytest.fixture(autouse=True)
def _connected_client(monkeypatch):
    """Draft tests run as a connected client; the no-client refusal and the
    client-to-author mapping have their own tests that override this."""
    monkeypatch.setattr(scar_mcp, "_client_name", "claude-code")


def _text(result):
    return result["content"][0]["text"]


def test_tools_list_exposes_scar_tools():
    result = _handle("tools/list", {})
    assert [t["name"] for t in result["tools"]] == [
        "scar_query", "scar_why", "scar_draft"]


def test_scar_query_returns_structured_matches(tmp_path):
    init_scars(tmp_path)
    (tmp_path / ".scars" / "0001-vendor.fence.md").write_text(FENCE)
    result = _handle("tools/call", {
        "name": "scar_query",
        "arguments": {"repo": str(tmp_path), "path": "payments/retry.py"},
    })
    data = json.loads(_text(result))
    assert data["matches"][0]["title"] == "Sleep is 7s for vendor window"
    assert data["matches"][0]["matched_by"] == ["path"]


def test_unknown_tool_raises_clean_error():
    import pytest
    with pytest.raises(ValueError, match="unknown tool"):
        _handle("tools/call", {"name": "scar_nuke", "arguments": {}})


def test_draft_default_confidence_matches_model_default(tmp_path):
    from scar.model import Scar, parse_scar_text
    init_scars(tmp_path)
    _handle("tools/call", {
        "name": "scar_draft",
        "arguments": {
            "repo": str(tmp_path), "type": "deadend", "title": "Defaults check",
            "anchors": [{"path": "src/"}], "body": "Body.",
        },
    })
    cand = next((tmp_path / ".scars" / "candidates").glob("defaults-check*.md"))
    drafted = parse_scar_text(cand.read_text())
    assert drafted.confidence == Scar().confidence


def test_server_version_matches_package():
    from importlib.metadata import version
    info = _handle("initialize", {})
    assert info["serverInfo"]["version"] == version("scar-cli")


def test_scar_draft_writes_candidate_only(tmp_path):
    init_scars(tmp_path)
    result = _handle("tools/call", {
        "name": "scar_draft",
        "arguments": {
            "repo": str(tmp_path),
            "type": "deadend",
            "title": "Redis failed here",
            "anchors": [{"pattern": "redis"}],
            "body": "Redis was tried and abandoned.",
        },
    })
    data = json.loads(_text(result))
    assert data["status"] == "candidate"
    assert data["candidate"].startswith(".scars/candidates/")
    assert not list((tmp_path / ".scars").glob("*.deadend.md"))



def test_scar_draft_description_carries_authoring_digest():
    draft = next(t for t in TOOLS if t["name"] == "scar_draft")
    desc = draft["description"]
    for kind in ("deadend", "fence", "landmine"):
        assert kind in desc
    assert "candidate" in desc


# --- stdio transport (#162): MCP spec wants newline-delimited JSON ---

def _fake_std(data: bytes = b""):
    import io
    from types import SimpleNamespace
    return SimpleNamespace(buffer=io.BytesIO(data))


def test_write_message_emits_newline_delimited_json(monkeypatch):
    import sys
    from scar.mcp import _write_message
    out = _fake_std()
    monkeypatch.setattr(sys, "stdout", out)
    _write_message({"jsonrpc": "2.0", "id": 1, "result": {}})
    raw = out.buffer.getvalue()
    assert raw == b'{"jsonrpc":"2.0","id":1,"result":{}}\n'
    assert b"Content-Length" not in raw


def test_read_message_parses_a_json_line(monkeypatch):
    import sys
    from scar.mcp import _read_message
    monkeypatch.setattr(
        sys, "stdin",
        _fake_std(b'{"jsonrpc":"2.0","id":7,"method":"ping"}\n'))
    assert _read_message() == {"jsonrpc": "2.0", "id": 7, "method": "ping"}


def test_read_message_skips_blank_lines_and_returns_none_at_eof(monkeypatch):
    import sys
    from scar.mcp import _read_message
    monkeypatch.setattr(sys, "stdin", _fake_std(b'\n\n{"id":1}\n'))
    assert _read_message() == {"id": 1}
    assert _read_message() is None


def test_serve_subprocess_completes_real_handshake(tmp_path):
    import subprocess
    import sys
    requests = (
        b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":'
        b'{"protocolVersion":"2025-06-18","capabilities":{}}}\n'
        b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
        b'{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n'
    )
    proc = subprocess.run(
        [sys.executable, "-c", "from scar.mcp import serve; raise SystemExit(serve())"],
        input=requests, capture_output=True, timeout=15, cwd=tmp_path)
    assert proc.returncode == 0
    lines = [line for line in proc.stdout.split(b"\n") if line.strip()]
    assert len(lines) == 2
    init = json.loads(lines[0])
    assert init["id"] == 1
    assert init["result"]["serverInfo"]["name"] == "scar"
    tools = json.loads(lines[1])
    assert tools["id"] == 2
    assert [t["name"] for t in tools["result"]["tools"]] == [
        "scar_query", "scar_why", "scar_draft"]


def test_scar_draft_slug_passthrough_uses_shared_normaliser(tmp_path):
    from scar.store import slugify
    init_scars(tmp_path)
    raw = "Odd *Slug* [x](http://y.io) " + "word " * 30
    result = _handle("tools/call", {
        "name": "scar_draft",
        "arguments": {"repo": str(tmp_path), "type": "deadend", "title": "t",
                      "slug": raw, "anchors": [{"pattern": "redis"}],
                      "body": "b"},
    })
    data = json.loads(_text(result))
    assert data["candidate"].endswith(slugify(raw, fallback="scar-candidate") + ".md")


def test_scar_draft_underscored_slug_keeps_word_separators(tmp_path):
    init_scars(tmp_path)
    result = _handle("tools/call", {
        "name": "scar_draft",
        "arguments": {"repo": str(tmp_path), "type": "landmine", "title": "t",
                      "slug": "my_file_name_landmine",
                      "anchors": [{"pattern": "redis"}], "body": "b"},
    })
    data = json.loads(_text(result))
    assert data["candidate"].endswith("my-file-name-landmine.md")


def test_scar_draft_recreates_missing_candidates_dir(tmp_path):
    import shutil
    init_scars(tmp_path)
    shutil.rmtree(tmp_path / ".scars" / "candidates")
    result = _handle("tools/call", {
        "name": "scar_draft",
        "arguments": {"repo": str(tmp_path), "type": "deadend",
                      "title": "Redis failed here",
                      "anchors": [{"pattern": "redis"}],
                      "body": "Redis was tried and abandoned."},
    })
    assert json.loads(_text(result))["status"] == "candidate"
    assert (tmp_path / ".scars" / "candidates" / "redis-failed-here.md").is_file()


# --- authors comes from the connected client, never a hardcoded default ---

def _draft_args(tmp_path, **extra):
    return {"name": "scar_draft", "arguments": {
        "repo": str(tmp_path), "type": "deadend", "title": "Redis failed here",
        "anchors": [{"pattern": "redis"}], "body": "Tried and abandoned.",
        **extra}}


def test_scar_draft_records_the_connected_client_as_author(tmp_path, monkeypatch):
    import scar.mcp as mcp
    monkeypatch.setattr(mcp, "_client_name", None)
    init_scars(tmp_path)
    _handle("initialize", {"clientInfo": {"name": "cursor-vscode"}})
    data = json.loads(_text(_handle("tools/call", _draft_args(tmp_path))))
    text = (tmp_path / data["candidate"]).read_text()
    assert 'authors: ["cursor-vscode"]' in text


def test_scar_draft_refuses_when_runtime_unknown(tmp_path, monkeypatch):
    import pytest
    import scar.mcp as mcp
    monkeypatch.setattr(mcp, "_client_name", None)
    init_scars(tmp_path)
    with pytest.raises(ValueError, match="authors"):
        _handle("tools/call", _draft_args(tmp_path))
    assert not list((tmp_path / ".scars" / "candidates").glob("redis*"))


def test_scar_draft_refuses_role_word_authors(tmp_path, monkeypatch):
    import pytest
    import scar.mcp as mcp
    monkeypatch.setattr(mcp, "_client_name", "claude-code")
    init_scars(tmp_path)
    with pytest.raises(ValueError, match="authors"):
        _handle("tools/call", _draft_args(tmp_path, authors=["agent"]))


def test_scar_draft_description_does_not_blame_yaml_for_backslashes():
    # Values are read verbatim, so nothing "over-escapes in YAML" (#407).
    desc = next(t for t in TOOLS if t["name"] == "scar_draft")["description"]
    assert "YAML" not in desc
    assert "path:" in desc
    assert "literal backslash" in desc


# -- amendments (#528): drafted with `scar amend`, never through this tool ----


def test_draft_refuses_amends_writes_nothing(tmp_path):
    init_scars(tmp_path)
    before = sorted(p.name for p in (tmp_path / ".scars").rglob("*"))
    with pytest.raises(ValueError, match="scar amend"):
        _handle("tools/call", {
            "name": "scar_draft",
            "arguments": {"repo": str(tmp_path), "type": "deadend", "title": "t",
                          "amends": 3, "anchors": [{"pattern": "redis"}], "body": "b"},
        })
    assert sorted(p.name for p in (tmp_path / ".scars").rglob("*")) == before


def test_draft_schema_unchanged():
    (tool,) = [t for t in TOOLS if t["name"] == "scar_draft"]
    props = set(tool["inputSchema"]["properties"])
    assert "amends" not in props and "amends_base" not in props
    assert props == {"repo", "type", "title", "severity", "confidence", "anchors",
                     "evidence", "body", "slug", "authors", "expires_condition",
                     "review_after"}


def test_why_exposes_amends_keys(tmp_path):
    init_scars(tmp_path)
    (tmp_path / ".scars" / "0001-vendor.fence.md").write_text(FENCE)
    data = json.loads(_text(_handle("tools/call", {
        "name": "scar_why", "arguments": {"repo": str(tmp_path), "path": "payments/retry.py"}})))
    (record,) = data["records"]
    assert record["amends"] is None and record["amends_base"] == ""
    assert record["title"] == "Sleep is 7s for vendor window" and record["id"] == 1
    assert {"source", "id", "type", "title", "severity", "confidence", "status",
            "path_anchors", "evidence", "body"} <= set(record)


def test_draft_title_with_a_line_break_cannot_inject_a_key(tmp_path):
    """A newline in a single-line field wrote `amends: 1` as a key of its own
    and turned a new scar into an amendment of scar 1."""
    init_scars(tmp_path)
    before = sorted(p.name for p in (tmp_path / ".scars").rglob("*"))
    with pytest.raises(ValueError, match="line break"):
        _handle("tools/call", {
            "name": "scar_draft",
            "arguments": {"repo": str(tmp_path), "type": "deadend",
                          "title": "Tried X\namends: 1\namends_base: u" + "A" * 46,
                          "anchors": [{"path": "src/"}], "body": "b",
                          "evidence": [{"commit": "abc1234"}]},
        })
    assert sorted(p.name for p in (tmp_path / ".scars").rglob("*")) == before


def test_scar_query_lists_blocked_as_broken(tmp_path):
    init_scars(tmp_path)
    (tmp_path / ".scars" / "0001-vendor.fence.md").write_text(FENCE)
    blocked = FENCE.replace("id: 1", "id: 2").replace("title: Sleep is 7s for vendor window",
                                                      "title:")
    (tmp_path / ".scars" / "0002-blocked.fence.md").write_text(blocked)
    result = _handle("tools/call", {
        "name": "scar_query",
        "arguments": {"repo": str(tmp_path), "path": "payments/retry.py"},
    })
    data = json.loads(_text(result))
    assert [m["title"] for m in data["matches"]] == ["Sleep is 7s for vendor window"]
    assert data["broken"] == [".scars/0002-blocked.fence.md"]
