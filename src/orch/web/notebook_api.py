"""``/api/v1/notebook`` — per-character notebook persistence (Phase 3, Synchroverse).

The companion's notebook (diary + tasks) is in-memory on the client and lost on
reload. This service persists it per character as a small JSON document so diary
entries survive restarts. Same stdlib ``http.server`` style as ``memory_api``.

Routes:
  - ``GET  /api/v1/notebook?character_id=<id>`` -> ``200 {"entries": [...], "tasks": [...]}``
  - ``POST /api/v1/notebook`` JSON ``{character_id, entry}`` -> ``201 {"ok": true}`` (appends entry)
  - missing ``character_id`` -> ``400``; unknown route -> ``404``.
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import parse_qs, urlparse


def _doc_path(base_dir: Path, character_id: str) -> Path:
    return base_dir / f"notebook-{character_id}.json"


def read_notebook(base_dir: Path, character_id: str) -> Dict[str, List[Any]]:
    """Load a character's notebook document, or an empty one if absent/corrupt."""
    path = _doc_path(base_dir, character_id)
    if not path.exists():
        return {"entries": [], "tasks": []}
    try:
        doc = json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"entries": [], "tasks": []}
    return {"entries": doc.get("entries", []), "tasks": doc.get("tasks", [])}


def append_entry(base_dir: Path, character_id: str, entry: Dict[str, Any]) -> None:
    """Append one entry to a character's notebook, persisting atomically enough for dev."""
    base_dir.mkdir(parents=True, exist_ok=True)
    doc = read_notebook(base_dir, character_id)
    doc["entries"].append(entry)
    _doc_path(base_dir, character_id).write_text(json.dumps(doc), "utf-8")


def make_notebook_handler(base_dir: Path):
    """Build a ``BaseHTTPRequestHandler`` subclass persisting under ``base_dir``."""

    class NotebookHandler(BaseHTTPRequestHandler):
        def _send(self, code: int, payload: Any) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/api/v1/notebook":
                return self._send(404, {"error": "not found"})
            character_id = (parse_qs(parsed.query).get("character_id") or [""])[0]
            if not character_id:
                return self._send(400, {"error": "character_id required"})
            self._send(200, read_notebook(base_dir, character_id))

        def do_POST(self) -> None:
            if urlparse(self.path).path != "/api/v1/notebook":
                return self._send(404, {"error": "not found"})
            length = int(self.headers.get("Content-Length", "0") or "0")
            data = json.loads(self.rfile.read(length) or b"{}")
            character_id = data.get("character_id")
            entry = data.get("entry")
            if not character_id or entry is None:
                return self._send(400, {"error": "character_id and entry required"})
            append_entry(base_dir, character_id, entry)
            self._send(201, {"ok": True})

        def log_message(self, *_args) -> None:
            pass

    return NotebookHandler


def serve(host: str = "127.0.0.1", port: int = 6123, base_dir: Path | None = None) -> None:
    """Run the notebook API standalone (for the Phase 3 demo / local dev)."""
    from http.server import ThreadingHTTPServer

    base = base_dir or Path.home() / ".synchroverse" / "notebook"
    base.mkdir(parents=True, exist_ok=True)
    print(f"notebook api on http://{host}:{port}/api/v1/notebook")  # noqa: T201
    ThreadingHTTPServer((host, port), make_notebook_handler(base)).serve_forever()


if __name__ == "__main__":
    serve()
