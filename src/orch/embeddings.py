"""Local embedding engine using sentence-transformers.

Runs entirely on-device (CPU). No data leaves the machine.
Model is downloaded once and cached in ~/.cache/huggingface/.
"""
from __future__ import annotations

import struct
from typing import List, Optional

import numpy as np

_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
_model = None


def _get_model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer(_MODEL_NAME)
    return _model


def embed_text(text: str) -> np.ndarray:
    """Return a 384-dim float32 embedding for *text*."""
    model = _get_model()
    return model.encode(text, normalize_embeddings=True)


def embed_texts(texts: List[str]) -> np.ndarray:
    """Batch-embed a list of texts. Returns shape (N, 384)."""
    model = _get_model()
    return model.encode(texts, normalize_embeddings=True, batch_size=64, show_progress_bar=False)


# ------------------------------------------------------------------
# Serialisation helpers  (float32 array <-> bytes for SQLite BLOB)
# ------------------------------------------------------------------

def to_bytes(vec: np.ndarray) -> bytes:
    return vec.astype(np.float32).tobytes()


def from_bytes(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)


# ------------------------------------------------------------------
# Similarity
# ------------------------------------------------------------------

def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Cosine similarity between two vectors (already L2-normalised → just dot)."""
    return float(np.dot(a, b))


def rank_by_similarity(
    query_vec: np.ndarray,
    candidates: List[dict],
    *,
    top_k: int = 10,
    embedding_key: str = "embedding",
) -> List[dict]:
    """Sort *candidates* (each having an embedding BLOB) by cosine similarity to *query_vec*.

    Returns the top-k candidates with an added ``score`` key.
    """
    scored = []
    for c in candidates:
        blob = c.get(embedding_key)
        if blob is None:
            continue
        vec = from_bytes(blob)
        score = cosine_similarity(query_vec, vec)
        scored.append({**c, "score": round(score, 4)})
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:top_k]
