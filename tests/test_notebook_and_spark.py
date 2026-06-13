"""Tests for the notebook API + spark consolidation bridge (Phase 3, Synchroverse)."""
from __future__ import annotations

import io
import json
from pathlib import Path

from orch.web.notebook_api import append_entry, make_notebook_handler, read_notebook
from orch.web.spark_bridge import build_diary_notify, select_aged_diary_entries

SECONDS_PER_DAY = 86_400


# --- notebook persistence (pure) ---------------------------------------------

def test_notebook_append_then_read_round_trips(tmp_path: Path) -> None:
    append_entry(tmp_path, "aria", {"id": "1", "kind": "diary", "text": "Kyoto trip"})
    append_entry(tmp_path, "aria", {"id": "2", "kind": "note", "text": "buy milk"})
    doc = read_notebook(tmp_path, "aria")
    assert [e["id"] for e in doc["entries"]] == ["1", "2"]
    assert doc["tasks"] == []


def test_notebook_isolated_per_character(tmp_path: Path) -> None:
    append_entry(tmp_path, "aria", {"id": "1", "kind": "diary", "text": "aria only"})
    assert read_notebook(tmp_path, "nova")["entries"] == []


def test_notebook_missing_returns_empty(tmp_path: Path) -> None:
    assert read_notebook(tmp_path, "ghost") == {"entries": [], "tasks": []}


# --- notebook HTTP handler ----------------------------------------------------

class _FakeConn:
    def __init__(self, raw: bytes) -> None:
        self._in = io.BytesIO(raw)
        self.out = io.BytesIO()

    def makefile(self, mode: str = "r", *_a, **_k):
        return self._in if "r" in mode else self.out

    def sendall(self, b: bytes) -> None:
        self.out.write(b)


def _request(handler_cls, raw: bytes):
    conn = _FakeConn(raw)
    handler_cls(conn, ("127.0.0.1", 0), None)
    conn.out.seek(0)
    head, _, body = conn.out.read().partition(b"\r\n\r\n")
    status = int(head.split(b"\r\n", 1)[0].split(b" ")[1])
    return status, (json.loads(body) if body else {})


def test_notebook_http_post_then_get(tmp_path: Path) -> None:
    handler = make_notebook_handler(tmp_path)
    body = json.dumps({"character_id": "aria", "entry": {"id": "9", "kind": "diary", "text": "hi"}}).encode()
    post = (
        f"POST /api/v1/notebook HTTP/1.0\r\nHost: x\r\n"
        f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n"
    ).encode() + body
    status, payload = _request(handler, post)
    assert status == 201 and payload == {"ok": True}

    status, payload = _request(handler, b"GET /api/v1/notebook?character_id=aria HTTP/1.0\r\nHost: x\r\n\r\n")
    assert status == 200
    assert payload["entries"][0]["id"] == "9"


def test_notebook_http_missing_character_id_is_400(tmp_path: Path) -> None:
    handler = make_notebook_handler(tmp_path)
    status, _ = _request(handler, b"GET /api/v1/notebook HTTP/1.0\r\nHost: x\r\n\r\n")
    assert status == 400


# --- spark consolidation bridge (pure) ---------------------------------------

def test_select_aged_diary_picks_old_skips_recent_and_notes() -> None:
    now = 1_000_000_000.0
    entries = [
        {"id": "old", "kind": "diary", "text": "Kyoto", "created_at_ts": now - 2 * SECONDS_PER_DAY},
        {"id": "fresh", "kind": "diary", "text": "today", "created_at_ts": now - 1 * 3600},
        {"id": "note", "kind": "note", "text": "n", "created_at_ts": now - 5 * SECONDS_PER_DAY},
        {"id": "no-ts", "kind": "diary", "text": "x"},
    ]
    aged = select_aged_diary_entries(entries, min_age_days=2, now_ts=now)
    assert [e["id"] for e in aged] == ["old"]


def test_build_diary_notify_matches_spark_notify_shape() -> None:
    msg = build_diary_notify("e42", "We planned a Kyoto trip.")
    assert msg["type"] == "spark:notify"
    assert msg["source"] == "synchroverse:consolidation"
    data = msg["data"]
    assert data["eventId"] == "e42"
    assert data["kind"] == "ping"
    assert data["urgency"] == "soon"
    assert data["note"] == "We planned a Kyoto trip."
    assert data["destinations"] == ["character"]
    assert data["payload"]["diaryEntryId"] == "e42"
