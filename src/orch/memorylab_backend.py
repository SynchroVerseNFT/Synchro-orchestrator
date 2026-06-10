"""MemoryLab-backed memory manager (V6-501 integration).

Drop-in replacement for :class:`orch.memory.MemoryManager` that routes memory
storage and retrieval through the MemoryLab runtime while keeping the local
``MemoryStore`` for operational state (profiles, run summaries, recency
listings, stats). Design:

- ``add`` dual-writes: the local store stays authoritative for ``recent()``
  and ``stats()``, while MemoryLab receives the same content as an episodic
  event (``infer=False`` — no LLM required, zero-config dummy embeddings by
  default).
- ``search`` queries MemoryLab first (typed tiers + fusion retrieval) and
  falls back to the local hybrid search when MemoryLab is unavailable or
  returns nothing.
- Profiles and run summaries stay on the local store: they are run-state,
  not memories, and the existing supervisor contract reads them by exact key.

MemoryLab is an optional dependency: if it cannot be imported, the factory in
``orch.memory`` falls back to the plain ``MemoryManager`` silently (same
pattern as the optional embeddings engine).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from .memory import MemoryManager


def memorylab_available() -> bool:
    try:
        import memorylab  # noqa: F401
        return True
    except Exception:
        return False


class MemoryLabManager(MemoryManager):
    """MemoryManager facade backed by the MemoryLab runtime for memories."""

    def __init__(
        self,
        db_path: Path,
        *,
        use_embeddings: bool = True,
        memorylab_db_path: Optional[Path] = None,
        user_id: str = "orchestrator",
    ):
        super().__init__(db_path, use_embeddings=use_embeddings)
        self._user_id = user_id
        self._ml_db_path = Path(memorylab_db_path or Path(db_path).with_name("memorylab.db"))
        self._lab: Any = None
        self._lab_available: Optional[bool] = None

    # ------------------------------------------------------------------
    # Lazy MemoryLab init (mirrors the lazy embeddings pattern)
    # ------------------------------------------------------------------
    def _memorylab(self) -> Any:
        if self._lab_available is False:
            return None
        if self._lab is not None:
            return self._lab
        try:
            from memorylab.client import MemoryLab

            self._ml_db_path.parent.mkdir(parents=True, exist_ok=True)
            self._lab = MemoryLab(
                config={
                    "tenant_id": "synchro-orchestrator",
                    "stores": {"backend": "sqlite", "sqlite_path": str(self._ml_db_path)},
                    "embedder": {"provider": os.environ.get("ORCH_MEMORYLAB_EMBEDDER", "dummy"), "dim": 384},
                }
            )
            self._lab_available = True
        except Exception:
            self._lab_available = False
            self._lab = None
        return self._lab

    # ------------------------------------------------------------------
    # Facade overrides
    # ------------------------------------------------------------------
    def add(
        self,
        content: str,
        *,
        summary: str = "",
        project: str = "",
        run_id: str = "",
        kind: str = "observation",
        source: str = "auto",
        meta: Optional[Dict[str, Any]] = None,
    ) -> int:
        local_id = super().add(
            content,
            summary=summary,
            project=project,
            run_id=run_id,
            kind=kind,
            source=source,
            meta=meta,
        )
        lab = self._memorylab()
        if lab is not None:
            try:
                lab.add(
                    content,
                    user_id=self._user_id,
                    run_id=run_id,
                    metadata={
                        "orch_kind": kind,
                        "orch_source": source,
                        "orch_project": project,
                        "orch_summary": summary,
                        "orch_local_id": local_id,
                        **(meta or {}),
                    },
                    infer=False,
                )
            except Exception:
                # MemoryLab write failures must never break a run; the local
                # store already holds the memory.
                pass
        return local_id

    def search(self, query: str, *, project: str = "", limit: int = 10) -> List[Dict[str, Any]]:
        lab = self._memorylab()
        if lab is not None:
            try:
                hits = lab.search(query, user_id=self._user_id, limit=limit)
                mapped = [self._map_hit(h) for h in (hits or [])]
                mapped = [m for m in mapped if m is not None]
                if project:
                    mapped = [
                        m
                        for m in mapped
                        if m.get("project", "") in ("", project)
                    ]
                if mapped:
                    return mapped[:limit]
            except Exception:
                pass
        return super().search(query, project=project, limit=limit)

    @staticmethod
    def _map_hit(hit: Any) -> Optional[Dict[str, Any]]:
        # MemoryLab search hits are lean (id/memory/score/type/created_at);
        # stored metadata is not echoed back, so orch-level kind/summary are
        # only available for local-store hits. Consumers (build_context) use
        # content, kind label, and score — all covered here.
        if not isinstance(hit, dict):
            return None
        metadata = hit.get("metadata") or {}
        content = hit.get("memory") or hit.get("text") or hit.get("content") or ""
        if not content:
            return None
        return {
            "id": metadata.get("orch_local_id") or hit.get("id"),
            "content": content,
            "summary": metadata.get("orch_summary", ""),
            "kind": metadata.get("orch_kind") or hit.get("type") or "memory",
            "project": metadata.get("orch_project", ""),
            "score": hit.get("score", 0),
            "match_type": "memorylab",
            "created_at": hit.get("created_at", ""),
        }

    def stats(self, project: str = "") -> Dict[str, Any]:
        payload = super().stats(project=project)
        payload["memorylab_backend"] = self._lab_available is True
        payload["memorylab_db_path"] = str(self._ml_db_path)
        return payload

    # ------------------------------------------------------------------
    # Failure-signature loop (V6-502): escalated failures become
    # MemoryLab procedural memories; later runs recall the fix instead of
    # re-researching. The shared key is normalize_failure_key on both the
    # learn and recall sides — learn_procedure derives a deterministic
    # procedure ID from it, so repeated learns upsert.
    # ------------------------------------------------------------------
    def learn_failure_fix(self, fingerprint: str, fix: str, *, run_id: str = "") -> bool:
        lab = self._memorylab()
        if lab is None:
            return False
        try:
            lab.learn_procedure(
                error=normalize_failure_key(fingerprint),
                fix=fix,
                title=f"fix for {fingerprint[:60]}",
                user_id=self._user_id,
                metadata={"orch_run_id": run_id, "orch_fingerprint": fingerprint},
            )
            return True
        except Exception:
            return False

    def recall_failure_fix(self, fingerprint: str, *, min_score: float = 0.0) -> Optional[str]:
        lab = self._memorylab()
        if lab is None:
            return None
        try:
            ranked = lab.recall_procedures(normalize_failure_key(fingerprint), top_k=1)
        except Exception:
            return None
        if not ranked:
            return None
        procedure, score = ranked[0]
        if score < min_score:
            return None
        # learn_procedure(error=..., fix=...) stores the fix as the
        # procedure's steps/goal; reassemble it for the caller.
        parts: List[str] = []
        for step in getattr(procedure, "steps", None) or []:
            action = getattr(step, "action", None)
            if action is None and isinstance(step, dict):
                action = step.get("action")
            if action:
                parts.append(str(action))
        fix = "; ".join(parts) or str(getattr(procedure, "goal", "") or "")
        return fix or None


def normalize_failure_key(fingerprint: str) -> str:
    """Shared failure-signature key for learn/recall across runs.

    Lowercased, whitespace collapsed, volatile hex addresses and long digit
    runs stripped — the same fingerprint phrased by different runs maps to
    the same procedural-memory key.
    """
    import re

    key = str(fingerprint).strip().lower()
    key = re.sub(r"0x[0-9a-f]+", "<addr>", key)
    key = re.sub(r"\b\d{4,}\b", "<n>", key)
    key = re.sub(r"\s+", " ", key)
    return key
