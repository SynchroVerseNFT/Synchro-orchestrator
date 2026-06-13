"""``/api/v1/memory`` — per-character memory read/write over ``MemoryLabManager``.

The companion needs a persistent, per-character brain. ``user_id`` is fixed per
``MemoryLabManager`` instance, so the HTTP layer keeps a small pool of managers
keyed by ``character_id`` (each with ``user_id=character_id`` and a disjoint db
file). Character ``aria`` and character ``nova`` therefore get isolated memory.

Routes:
  - ``GET  /api/v1/memory?character_id=<id>&query=<q>&limit=<n>`` -> ``200 {"hits": [...]}``
  - ``POST /api/v1/memory`` JSON ``{character_id, content, kind, summary, run_id, project, meta}`` -> ``201 {"id": int}``
  - missing ``character_id`` (or ``content`` on POST) -> ``400``; unknown route -> ``404``.
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Callable, Dict
from urllib.parse import parse_qs, urlparse

from ..memorylab_backend import MemoryLabManager


def make_manager_pool(base_dir: Path) -> Callable[[str], MemoryLabManager]:
    """Return a ``get(character_id) -> MemoryLabManager`` with one manager per character.

    Each manager scopes its memory to ``user_id=character_id`` and writes to a
    character-specific db file under ``base_dir``, so characters never see each
    other's memories.
    """
    pool: Dict[str, MemoryLabManager] = {}

    def get(character_id: str) -> MemoryLabManager:
        if character_id not in pool:
            pool[character_id] = MemoryLabManager(
                db_path=base_dir / f"orch-{character_id}.db",
                memorylab_db_path=base_dir / f"memorylab-{character_id}.db",
                user_id=character_id,  # per-character scope
                use_embeddings=False,  # keyword (FTS) search; zero-config, no model download
            )
        return pool[character_id]

    return get


def make_memory_handler(get_manager: Callable[[str], MemoryLabManager]):
    """Build a ``BaseHTTPRequestHandler`` subclass bound to a manager pool.

    Returned as a class (not an instance) so it can be passed straight to
    ``ThreadingHTTPServer``; tests drive it without sockets via a fake socket.
    """

    class MemoryHandler(BaseHTTPRequestHandler):
        def _send(self, code: int, payload: Any) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")  # dev: client is :5173
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/api/v1/memory":
                return self._send(404, {"error": "not found"})
            q = parse_qs(parsed.query)
            character_id = (q.get("character_id") or [""])[0]
            if not character_id:
                return self._send(400, {"error": "character_id required"})
            query = (q.get("query") or [""])[0]
            limit = int((q.get("limit") or ["10"])[0])
            hits = get_manager(character_id).search(query, limit=limit)
            self._send(200, {"hits": hits})

        def do_POST(self) -> None:
            if urlparse(self.path).path != "/api/v1/memory":
                return self._send(404, {"error": "not found"})
            length = int(self.headers.get("Content-Length", "0") or "0")
            data = json.loads(self.rfile.read(length) or b"{}")
            character_id = data.get("character_id")
            content = data.get("content")
            if not character_id or not content:
                return self._send(400, {"error": "character_id and content required"})
            mem_id = get_manager(character_id).add(
                content,
                kind=data.get("kind", "observation"),
                summary=data.get("summary", ""),
                run_id=data.get("run_id", ""),
                project=data.get("project", ""),
                meta=data.get("meta") or {},
            )
            self._send(201, {"id": mem_id})

        def log_message(self, *_args) -> None:  # quiet — no per-request stderr spam
            pass

    return MemoryHandler


def serve(host: str = "127.0.0.1", port: int = 6122, base_dir: Path | None = None) -> None:
    """Run the memory API standalone (for the Phase 3 demo / local dev)."""
    from http.server import ThreadingHTTPServer

    base = base_dir or Path.home() / ".synchroverse" / "memory"
    base.mkdir(parents=True, exist_ok=True)
    handler = make_memory_handler(make_manager_pool(base))
    print(f"memory api on http://{host}:{port}/api/v1/memory")  # noqa: T201
    ThreadingHTTPServer((host, port), handler).serve_forever()


if __name__ == "__main__":
    serve()
