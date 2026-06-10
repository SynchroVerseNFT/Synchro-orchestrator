"""High-level memory manager that wires storage + embeddings together.

Provides the public API consumed by the supervisor, runstore hooks, and CLI.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from .memory_store import MemoryStore


def create_memory_manager(
    db_path: Path,
    *,
    use_embeddings: bool = True,
    backend: Optional[str] = None,
) -> "MemoryManager":
    """Factory: return a MemoryLab-backed manager when available.

    ``backend`` (or env ``ORCH_MEMORY_BACKEND``) may be ``memorylab``,
    ``sqlite``, or ``auto`` (default). ``auto`` upgrades to MemoryLab when the
    package imports cleanly and silently falls back to the local store
    otherwise — same contract as the optional embeddings engine.
    """
    import os

    choice = (backend or os.environ.get("ORCH_MEMORY_BACKEND") or "auto").lower()
    if choice not in ("memorylab", "sqlite", "auto"):
        raise ValueError(f"unknown memory backend {choice!r}")
    if choice in ("memorylab", "auto"):
        from .memorylab_backend import MemoryLabManager, memorylab_available

        if memorylab_available():
            return MemoryLabManager(db_path, use_embeddings=use_embeddings)
        if choice == "memorylab":
            raise RuntimeError(
                "ORCH_MEMORY_BACKEND=memorylab but the memorylab package is not importable"
            )
    return MemoryManager(db_path, use_embeddings=use_embeddings)


class MemoryManager:
    """Facade over MemoryStore + optional embedding engine."""

    def __init__(self, db_path: Path, *, use_embeddings: bool = True):
        self.store = MemoryStore(db_path)
        self._use_embeddings = use_embeddings
        self._embeddings_available: Optional[bool] = None

    # ------------------------------------------------------------------
    # Lazy embedding init (avoids import cost when not needed)
    # ------------------------------------------------------------------
    def _embed(self, text: str) -> Optional[bytes]:
        if not self._use_embeddings:
            return None
        if self._embeddings_available is False:
            return None
        try:
            from .embeddings import embed_text, to_bytes
            vec = embed_text(text)
            self._embeddings_available = True
            return to_bytes(vec)
        except ImportError:
            self._embeddings_available = False
            return None

    # ------------------------------------------------------------------
    # Add memories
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
        emb = self._embed(summary or content)
        return self.store.add_memory(
            content, summary=summary, project=project, run_id=run_id,
            kind=kind, source=source, meta=meta, embedding=emb,
        )

    def add_run_summary(self, run_id: str, instruction: str, outcome: str, learnings: str) -> None:
        self.store.save_run_summary(run_id, instruction, outcome, learnings)
        # also store as a searchable memory
        combined = f"Run {run_id}: {instruction}\nOutcome: {outcome}\nLearnings: {learnings}"
        self.add(
            content=combined,
            summary=f"{outcome} — {learnings[:200]}",
            run_id=run_id,
            kind="run_summary",
            source="auto",
        )

    # ------------------------------------------------------------------
    # Search (hybrid: keyword + vector)
    # ------------------------------------------------------------------
    def search(self, query: str, *, project: str = "", limit: int = 10) -> List[Dict[str, Any]]:
        """Hybrid search: combines FTS5 keyword results with vector similarity."""
        results: Dict[int, Dict[str, Any]] = {}

        # 1) Keyword search
        try:
            kw_results = self.store.search_keyword(query, project=project, limit=limit)
            for r in kw_results:
                r["match_type"] = "keyword"
                results[r["id"]] = r
        except Exception:
            pass  # FTS5 might not be available

        # 2) Vector search
        if self._use_embeddings and self._embeddings_available is not False:
            try:
                from .embeddings import embed_text, to_bytes, rank_by_similarity
                query_vec = embed_text(query)
                candidates = self.store.all_with_embeddings(project=project)
                ranked = rank_by_similarity(query_vec, candidates, top_k=limit)
                for r in ranked:
                    mid = r["id"]
                    if mid in results:
                        results[mid]["score"] = r.get("score", 0)
                        results[mid]["match_type"] = "hybrid"
                    else:
                        r["match_type"] = "semantic"
                        results[mid] = r
            except ImportError:
                self._embeddings_available = False

        # Sort by score (semantic) then recency
        sorted_results = sorted(
            results.values(),
            key=lambda x: (x.get("score", 0), x.get("created_at", "")),
            reverse=True,
        )
        return sorted_results[:limit]

    def recent(self, *, project: str = "", kind: str = "", limit: int = 10) -> List[Dict[str, Any]]:
        return self.store.search_recent(project=project, kind=kind, limit=limit)

    # ------------------------------------------------------------------
    # Context injection (for supervisor startup)
    # ------------------------------------------------------------------
    def build_context(self, instruction: str, *, project: str = "", max_memories: int = 8) -> str:
        """Build a context block the supervisor can prepend to its prompt.

        Returns a formatted string with relevant memories and profile info.
        """
        sections: List[str] = []

        # User / project profiles
        profiles = self.store.all_profiles()
        if profiles:
            lines = [f"- {k}: {v}" for k, v in profiles.items()]
            sections.append("## User / Project Preferences\n" + "\n".join(lines))

        # Recent run summaries
        summaries = self.store.recent_run_summaries(limit=5)
        if summaries:
            lines = []
            for s in summaries:
                lines.append(f"- **{s['run_id']}**: {s['instruction'][:120]}")
                lines.append(f"  Outcome: {s['outcome'][:200]}")
                if s.get("learnings"):
                    lines.append(f"  Learnings: {s['learnings'][:200]}")
            sections.append("## Recent Run History\n" + "\n".join(lines))

        # Relevant memories via hybrid search
        if instruction:
            memories = self.search(instruction, project=project, limit=max_memories)
            if memories:
                lines = []
                for m in memories:
                    score_str = f" (score: {m['score']})" if "score" in m else ""
                    display = m.get("summary") or m["content"][:300]
                    lines.append(f"- [{m['kind']}]{score_str} {display}")
                sections.append("## Relevant Past Context\n" + "\n".join(lines))

        if not sections:
            return ""
        return "# Memory Context (local)\n\n" + "\n\n".join(sections) + "\n"

    # ------------------------------------------------------------------
    # Profiles passthrough
    # ------------------------------------------------------------------
    def set_profile(self, key: str, value: str, kind: str = "static") -> None:
        self.store.set_profile(key, value, kind)

    def get_profile(self, key: str) -> Optional[str]:
        return self.store.get_profile(key)

    # ------------------------------------------------------------------
    # Stats
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Failure-signature loop (V6-502). The base manager records escalations
    # as ordinary memories; learn/recall of procedural fixes is only
    # available on the MemoryLab-backed manager.
    # ------------------------------------------------------------------
    def record_escalated_failure(self, fingerprint: str, *, run_id: str = "", detail: str = "") -> None:
        self.add(
            f"Escalated repeated test failure: {fingerprint}\n{detail}".strip(),
            summary=f"escalated failure {fingerprint[:80]}",
            run_id=run_id,
            kind="failure_escalation",
            meta={"fingerprint": fingerprint},
        )

    def learn_failure_fix(self, fingerprint: str, fix: str, *, run_id: str = "") -> bool:
        return False

    def recall_failure_fix(self, fingerprint: str, *, min_score: float = 0.0) -> Optional[str]:
        return None

    def stats(self, project: str = "") -> Dict[str, Any]:
        return {
            "total_memories": self.store.count(project=project),
            "profiles": len(self.store.all_profiles()),
            "run_summaries": len(self.store.recent_run_summaries(limit=1000)),
            "embeddings_available": self._embeddings_available is not False,
        }

    def close(self) -> None:
        self.store.close()
