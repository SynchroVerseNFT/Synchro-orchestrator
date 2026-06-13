"""Unit tests for the ``/api/v1/memory`` HTTP handler (Phase 3, Synchroverse).

Drives ``BaseHTTPRequestHandler`` without real sockets via a fake connection,
backed by the real ``MemoryLabManager`` (local store, ``use_embeddings=False``).
"""
from __future__ import annotations

import io
import json
from pathlib import Path

from orch.web.memory_api import make_manager_pool, make_memory_handler


class _FakeConn:
    """Minimal stand-in for a socket.

    ``rfile`` comes from ``makefile('rb')``; the response is written via
    ``sendall`` because ``StreamRequestHandler`` uses ``wbufsize == 0`` (a
    ``_SocketWriter`` that calls ``connection.sendall``), not ``makefile('wb')``.
    """

    def __init__(self, raw: bytes) -> None:
        self._in = io.BytesIO(raw)
        self.out = io.BytesIO()

    def makefile(self, mode: str = "r", *_a, **_k):
        return self._in if "r" in mode else self.out

    def sendall(self, b: bytes) -> None:
        self.out.write(b)


def _request(handler_cls, raw: bytes):
    conn = _FakeConn(raw)
    # BaseHTTPRequestHandler.__init__ runs setup() + handle() synchronously.
    handler_cls(conn, ("127.0.0.1", 0), None)
    conn.out.seek(0)
    head, _, body = conn.out.read().partition(b"\r\n\r\n")
    status = int(head.split(b"\r\n", 1)[0].split(b" ")[1])
    return status, (json.loads(body) if body else {})


def _get(handler_cls, path: str):
    return _request(handler_cls, f"GET {path} HTTP/1.0\r\nHost: x\r\n\r\n".encode())


def _post(handler_cls, path: str, obj: dict):
    body = json.dumps(obj).encode()
    head = (
        f"POST {path} HTTP/1.0\r\nHost: x\r\n"
        f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n"
    ).encode()
    return _request(handler_cls, head + body)


def test_post_then_get_round_trips(tmp_path: Path) -> None:
    handler = make_memory_handler(make_manager_pool(tmp_path))
    status, payload = _post(handler, "/api/v1/memory", {
        "character_id": "aria",
        "content": "The user has a dog named Biscuit.",
        "kind": "fact",
    })
    assert status == 201
    assert isinstance(payload["id"], int)

    status, payload = _get(handler, "/api/v1/memory?character_id=aria&query=Biscuit&limit=5")
    assert status == 200
    contents = [h["content"] for h in payload["hits"]]
    assert any("Biscuit" in c for c in contents)


def test_per_character_isolation(tmp_path: Path) -> None:
    handler = make_memory_handler(make_manager_pool(tmp_path))
    _post(handler, "/api/v1/memory", {
        "character_id": "aria",
        "content": "Aria-only secret token zebra.",
        "kind": "fact",
    })
    # nova must NOT see aria's memory (disjoint user_id + db file)
    status, payload = _get(handler, "/api/v1/memory?character_id=nova&query=zebra&limit=5")
    assert status == 200
    assert payload["hits"] == []


def test_missing_character_id_is_400(tmp_path: Path) -> None:
    handler = make_memory_handler(make_manager_pool(tmp_path))
    status, _ = _get(handler, "/api/v1/memory?query=x")
    assert status == 400
    status, _ = _post(handler, "/api/v1/memory", {"content": "no character"})
    assert status == 400


def test_unknown_route_is_404(tmp_path: Path) -> None:
    handler = make_memory_handler(make_manager_pool(tmp_path))
    status, _ = _get(handler, "/api/v1/other")
    assert status == 404
