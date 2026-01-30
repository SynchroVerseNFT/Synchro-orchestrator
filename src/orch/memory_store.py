"""Local persistent memory store using SQLite + FTS5.

All data stays on disk at .orchestrator/memory.db — nothing leaves the machine.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class MemoryStore:
    """SQLite-backed memory with full-text search (FTS5) and vector-ready columns."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._bootstrap()

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------
    def _bootstrap(self) -> None:
        c = self._conn
        c.executescript("""
            CREATE TABLE IF NOT EXISTS memories (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                content     TEXT    NOT NULL,
                summary     TEXT    NOT NULL DEFAULT '',
                project     TEXT    NOT NULL DEFAULT '',
                run_id      TEXT    NOT NULL DEFAULT '',
                kind        TEXT    NOT NULL DEFAULT 'observation',
                source      TEXT    NOT NULL DEFAULT 'auto',
                meta_json   TEXT    NOT NULL DEFAULT '{}',
                embedding   BLOB,
                created_at  TEXT    NOT NULL
            );

            CREATE TABLE IF NOT EXISTS profiles (
                key     TEXT PRIMARY KEY,
                value   TEXT NOT NULL,
                kind    TEXT NOT NULL DEFAULT 'static',
                updated TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS run_summaries (
                run_id      TEXT PRIMARY KEY,
                instruction TEXT NOT NULL DEFAULT '',
                outcome     TEXT NOT NULL DEFAULT '',
                learnings   TEXT NOT NULL DEFAULT '',
                created_at  TEXT NOT NULL
            );
        """)
        # FTS5 virtual table for keyword search
        try:
            c.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts
                USING fts5(content, summary, project, kind, content='memories', content_rowid='id')
            """)
        except sqlite3.OperationalError:
            pass  # already exists or fts5 unavailable
        # triggers to keep FTS in sync
        for op, trig in [
            ("INSERT", "ai"),
            ("DELETE", "ad"),
            ("UPDATE", "au"),
        ]:
            try:
                if op == "INSERT":
                    c.execute(f"""
                        CREATE TRIGGER IF NOT EXISTS memories_fts_{trig}
                        AFTER INSERT ON memories BEGIN
                            INSERT INTO memories_fts(rowid, content, summary, project, kind)
                            VALUES (new.id, new.content, new.summary, new.project, new.kind);
                        END
                    """)
                elif op == "DELETE":
                    c.execute(f"""
                        CREATE TRIGGER IF NOT EXISTS memories_fts_{trig}
                        AFTER DELETE ON memories BEGIN
                            INSERT INTO memories_fts(memories_fts, rowid, content, summary, project, kind)
                            VALUES ('delete', old.id, old.content, old.summary, old.project, old.kind);
                        END
                    """)
                else:
                    c.execute(f"""
                        CREATE TRIGGER IF NOT EXISTS memories_fts_{trig}
                        AFTER UPDATE ON memories BEGIN
                            INSERT INTO memories_fts(memories_fts, rowid, content, summary, project, kind)
                            VALUES ('delete', old.id, old.content, old.summary, old.project, old.kind);
                            INSERT INTO memories_fts(rowid, content, summary, project, kind)
                            VALUES (new.id, new.content, new.summary, new.project, new.kind);
                        END
                    """)
            except sqlite3.OperationalError:
                pass
        c.commit()

    # ------------------------------------------------------------------
    # Memories CRUD
    # ------------------------------------------------------------------
    def add_memory(
        self,
        content: str,
        *,
        summary: str = "",
        project: str = "",
        run_id: str = "",
        kind: str = "observation",
        source: str = "auto",
        meta: Optional[Dict[str, Any]] = None,
        embedding: Optional[bytes] = None,
    ) -> int:
        cur = self._conn.execute(
            """INSERT INTO memories (content, summary, project, run_id, kind, source, meta_json, embedding, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (content, summary, project, run_id, kind, source, json.dumps(meta or {}), embedding, _now_iso()),
        )
        self._conn.commit()
        return cur.lastrowid  # type: ignore[return-value]

    def search_keyword(self, query: str, *, project: str = "", limit: int = 20) -> List[Dict[str, Any]]:
        """FTS5 keyword search."""
        sql = "SELECT m.* FROM memories m JOIN memories_fts f ON m.id = f.rowid WHERE memories_fts MATCH ?"
        params: list = [query]
        if project:
            sql += " AND m.project = ?"
            params.append(project)
        sql += " ORDER BY rank LIMIT ?"
        params.append(limit)
        rows = self._conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def search_recent(self, *, project: str = "", kind: str = "", limit: int = 20) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM memories WHERE 1=1"
        params: list = []
        if project:
            sql += " AND project = ?"
            params.append(project)
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        rows = self._conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def get_memory(self, memory_id: int) -> Optional[Dict[str, Any]]:
        row = self._conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        return dict(row) if row else None

    def delete_memory(self, memory_id: int) -> bool:
        cur = self._conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        self._conn.commit()
        return cur.rowcount > 0

    def count(self, *, project: str = "") -> int:
        if project:
            row = self._conn.execute("SELECT COUNT(*) FROM memories WHERE project = ?", (project,)).fetchone()
        else:
            row = self._conn.execute("SELECT COUNT(*) FROM memories").fetchone()
        return row[0]

    # ------------------------------------------------------------------
    # Embeddings / vector search
    # ------------------------------------------------------------------
    def update_embedding(self, memory_id: int, embedding: bytes) -> None:
        self._conn.execute("UPDATE memories SET embedding = ? WHERE id = ?", (embedding, memory_id))
        self._conn.commit()

    def all_with_embeddings(self, *, project: str = "") -> List[Dict[str, Any]]:
        sql = "SELECT * FROM memories WHERE embedding IS NOT NULL"
        params: list = []
        if project:
            sql += " AND project = ?"
            params.append(project)
        rows = self._conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Profiles
    # ------------------------------------------------------------------
    def set_profile(self, key: str, value: str, kind: str = "static") -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO profiles (key, value, kind, updated) VALUES (?, ?, ?, ?)",
            (key, value, kind, _now_iso()),
        )
        self._conn.commit()

    def get_profile(self, key: str) -> Optional[str]:
        row = self._conn.execute("SELECT value FROM profiles WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def all_profiles(self, kind: str = "") -> Dict[str, str]:
        if kind:
            rows = self._conn.execute("SELECT key, value FROM profiles WHERE kind = ?", (kind,)).fetchall()
        else:
            rows = self._conn.execute("SELECT key, value FROM profiles").fetchall()
        return {r[0]: r[1] for r in rows}

    # ------------------------------------------------------------------
    # Run summaries
    # ------------------------------------------------------------------
    def save_run_summary(self, run_id: str, instruction: str, outcome: str, learnings: str) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO run_summaries (run_id, instruction, outcome, learnings, created_at) VALUES (?, ?, ?, ?, ?)",
            (run_id, instruction, outcome, learnings, _now_iso()),
        )
        self._conn.commit()

    def get_run_summary(self, run_id: str) -> Optional[Dict[str, Any]]:
        row = self._conn.execute("SELECT * FROM run_summaries WHERE run_id = ?", (run_id,)).fetchone()
        return dict(row) if row else None

    def recent_run_summaries(self, limit: int = 10) -> List[Dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM run_summaries ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Housekeeping
    # ------------------------------------------------------------------
    def close(self) -> None:
        self._conn.close()
