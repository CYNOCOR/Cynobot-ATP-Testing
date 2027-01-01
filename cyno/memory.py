"""Semantic self-learning memory for Cynobot's hybrid local + Gemini brain.

Combines:
  1. Static/curated campus facts from ``data/knowledge.json`` (always prioritized).
  2. Dynamically learned Q&A entries in ``data/learned_memory.db`` (SQLite),
     captured automatically whenever Gemini answers a reusable unknown question.

Uses local ONNX embeddings (``fastembed`` with ``BAAI/bge-small-en-v1.5``, ~120 MB RAM,
~10 ms/query on CPU) when installed, and gracefully falls back to a lightweight
zero-dependency TF-IDF cosine scorer so the robot never crashes if embeddings
are not yet downloaded.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import struct
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from loguru import logger

from cyno import knowledge

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "learned_memory.db"
EMBED_MODEL_NAME = "BAAI/bge-small-en-v1.5"

# Thresholds for 3-tier hybrid routing (calibrated for bge-small-en-v1.5 cosine similarity).
TIER1_DIRECT_THRESHOLD = 0.88   # Exact / near-exact FAQ hit -> speak directly, skip LLM
TIER2_LOCAL_RAG_THRESHOLD = 0.72  # Relevant context found -> local 3B LLM synthesizes answer
DEDUP_UPDATE_THRESHOLD = 0.92   # Existing learned entry is essentially the same question

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "to", "of", "in",
    "on", "at", "for", "with", "about", "by", "from", "as", "into", "do", "does",
    "did", "can", "could", "would", "should", "will", "me", "my", "you", "your",
    "please", "tell", "hey", "hi", "hello", "cyno", "cynox", "cynobot",
}


@dataclass
class MemoryMatch:
    score: float
    question: str
    answer: str
    source: str          # "kb" | "learned"
    entry_id: str
    kb_entry: dict | None = None
    category: str = "general"


class _Embedder:
    """Lazy-loaded local ONNX embedder (fastembed) with safe TF-IDF fallback."""

    def __init__(self, model_name: str = EMBED_MODEL_NAME):
        self._model_name = model_name
        self._model = None
        self._tried = False
        self._lock = threading.Lock()

    def _ensure_loaded(self) -> bool:
        if self._tried:
            return self._model is not None
        with self._lock:
            if self._tried:
                return self._model is not None
            self._tried = True
            try:
                from fastembed import TextEmbedding

                self._model = TextEmbedding(model_name=self._model_name)
                logger.info(f"Loaded local ONNX embedder: {self._model_name}")
            except Exception as e:
                logger.warning(
                    f"fastembed unavailable ({e}); using lightweight lexical cosine fallback"
                )
                self._model = None
        return self._model is not None

    @property
    def is_semantic(self) -> bool:
        return self._ensure_loaded()

    def embed_one(self, text: str) -> list[float] | None:
        if not self._ensure_loaded():
            return None
        vec = next(self._model.embed([text]))
        return [float(x) for x in vec]

    def embed_many(self, texts: list[str]) -> list[list[float]] | None:
        if not texts or not self._ensure_loaded():
            return None
        return [[float(x) for x in vec] for vec in self._model.embed(texts)]


def _pack_vec(vec: list[float] | None) -> bytes | None:
    if not vec:
        return None
    return struct.pack(f"<{len(vec)}f", *vec)


def _unpack_vec(blob: bytes | None) -> list[float] | None:
    if not blob:
        return None
    n = len(blob) // 4
    return list(struct.unpack(f"<{n}f", blob))


def _cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if (na > 0 and nb > 0) else 0.0


def _lexical_tokens(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(text.lower()) if t not in _STOPWORDS and len(t) > 1]


def _lexical_score(query: str, candidate: str) -> float:
    """Normalized token overlap + bigram bonus when ONNX embeddings are unavailable."""
    q_toks = set(_lexical_tokens(query))
    c_toks = set(_lexical_tokens(candidate))
    if not q_toks or not c_toks:
        return 0.0
    inter = len(q_toks & c_toks)
    if not inter:
        return 0.0
    # Cosine similarity over binary bag-of-words vectors, capped at 0.95.
    sim = inter / math.sqrt(len(q_toks) * len(c_toks))
    if query.strip().lower() in candidate.lower():
        sim = min(0.95, sim + 0.15)
    return float(sim)


class SemanticMemory:
    """Unified semantic index over data/knowledge.json + data/learned_memory.db."""

    def __init__(self, db_path: Path = DB_PATH, use_embeddings: bool = True):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._embedder = _Embedder() if use_embeddings else None
        self._lock = threading.Lock()
        self._kb_hash: str = ""
        self._kb_cache: list[tuple[dict, str, list[float] | None]] = []
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS learned_qa (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    canonical_question TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'general',
                    source_query TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'auto_learned',
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    expires_at REAL,
                    embedding BLOB
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_learned_status ON learned_qa(status)"
            )

    def _embed(self, text: str) -> list[float] | None:
        return self._embedder.embed_one(text) if self._embedder else None

    def _embed_many(self, texts: list[str]) -> list[list[float]] | None:
        return self._embedder.embed_many(texts) if self._embedder else None

    def _refresh_kb_cache(self, confirmed_only: bool) -> list[tuple[dict, str, list[float] | None]]:
        entries = knowledge._entries(confirmed_only)
        raw = json.dumps(entries, sort_keys=True, ensure_ascii=False)
        h = hashlib.sha1(raw.encode("utf-8")).hexdigest()
        with self._lock:
            if h == self._kb_hash and self._kb_cache:
                return self._kb_cache
            texts = [
                f"{e['title']}. {' '.join(e.get('keywords', []))} {e['answer'][:160]}"
                for e in entries
            ]
            vecs = self._embed_many(texts)
            self._kb_cache = [
                (e, t, vecs[i] if vecs else None)
                for i, (e, t) in enumerate(zip(entries, texts))
            ]
            self._kb_hash = h
            return self._kb_cache

    def search(
        self,
        query: str,
        top_k: int = 3,
        confirmed_only: bool = False,
        include_learned: bool = True,
    ) -> list[MemoryMatch]:
        """Search both knowledge.json and learned_memory.db, sorted by semantic similarity."""
        query = (query or "").strip()
        if not query:
            return []

        q_vec = self._embed(query)
        matches: list[MemoryMatch] = []

        # 1. Curated campus KB (data/knowledge.json)
        for entry, index_text, vec in self._refresh_kb_cache(confirmed_only):
            if q_vec is not None and vec is not None:
                score = _cosine(q_vec, vec)
            else:
                score = _lexical_score(query, index_text)
            if score > 0.25:
                matches.append(
                    MemoryMatch(
                        score=score,
                        question=entry["title"],
                        answer=entry["answer"],
                        source="kb",
                        entry_id=entry["id"],
                        kb_entry=entry,
                        category="iit",
                    )
                )

        # 2. Self-learned Q&A (data/learned_memory.db), waiting for staff to look at it. Never in strict
        # mode: nobody has confirmed it. An approved one is a fact in knowledge.json now, and is found
        # there, so editing or deleting that fact really changes what Cynobot says.
        if include_learned and not confirmed_only:
            now = time.time()
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT id, canonical_question, answer, category, embedding, status, expires_at
                    FROM learned_qa
                    WHERE status = 'auto_learned'
                      AND (expires_at IS NULL OR expires_at > ?)
                    """,
                    (now,),
                ).fetchall()
            for row in rows:
                vec = _unpack_vec(row["embedding"])
                if q_vec is not None and vec is not None:
                    score = _cosine(q_vec, vec)
                else:
                    score = _lexical_score(query, row["canonical_question"])
                if score > 0.25:
                    matches.append(
                        MemoryMatch(
                            score=score,
                            question=row["canonical_question"],
                            answer=row["answer"],
                            source="learned",
                            entry_id=str(row["id"]),
                            kb_entry=None,
                            category=row["category"],
                        )
                    )

        matches.sort(key=lambda m: (m.score, 1 if m.source == "kb" else 0), reverse=True)
        return matches[:top_k]

    def record_hit(self, match: MemoryMatch):
        if match.source != "learned":
            return
        try:
            with self._connect() as conn:
                conn.execute(
                    "UPDATE learned_qa SET hit_count = hit_count + 1 WHERE id = ?",
                    (int(match.entry_id),),
                )
        except Exception:
            pass

    def learn(
        self,
        canonical_question: str,
        answer: str,
        category: str = "general",
        ttl_days: int | None = 365,
        source_query: str = "",
    ) -> int:
        """Persist a new learned Q&A (or update an existing near-duplicate)."""
        q = (canonical_question or "").strip()
        a = (answer or "").strip()
        if not q or not a:
            raise ValueError("canonical_question and answer are required")

        vec = self._embed(q)
        now = time.time()
        expires_at = (now + ttl_days * 86400) if (ttl_days and ttl_days > 0) else None

        with self._connect() as conn:
            # Check for near-duplicate learned question to avoid bloat.
            rows = conn.execute(
                "SELECT id, canonical_question, embedding FROM learned_qa WHERE status != 'rejected'"
            ).fetchall()
            best_id = None
            best_sim = 0.0
            for row in rows:
                r_vec = _unpack_vec(row["embedding"])
                sim = (
                    _cosine(vec, r_vec)
                    if (vec is not None and r_vec is not None)
                    else _lexical_score(q, row["canonical_question"])
                )
                if sim > best_sim:
                    best_sim, best_id = sim, row["id"]

            if best_id is not None and best_sim >= DEDUP_UPDATE_THRESHOLD:
                conn.execute(
                    """
                    UPDATE learned_qa
                    SET canonical_question = ?, answer = ?, category = ?,
                        updated_at = ?, expires_at = ?, embedding = ?
                    WHERE id = ?
                    """,
                    (q, a, category, now, expires_at, _pack_vec(vec), best_id),
                )
                logger.info(f"Updated existing learned memory #{best_id} (sim={best_sim:.2f}): {q!r}")
                return int(best_id)

            cur = conn.execute(
                """
                INSERT INTO learned_qa
                    (canonical_question, answer, category, source_query, status, created_at, updated_at, expires_at, embedding)
                VALUES (?, ?, ?, ?, 'auto_learned', ?, ?, ?, ?)
                """,
                (q, a, category, source_query.strip(), now, now, expires_at, _pack_vec(vec)),
            )
            new_id = int(cur.lastrowid)
            logger.info(f"Learned new Q&A #{new_id} [{category}]: {q!r}")
            return new_id

    def list_learned(self, include_rejected: bool = False) -> list[dict]:
        where = "" if include_rejected else "WHERE status != 'rejected'"
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT id, canonical_question, answer, category, source_query,
                       status, hit_count, created_at, updated_at, expires_at
                FROM learned_qa
                {where}
                ORDER BY updated_at DESC
                """
            ).fetchall()
        return [dict(r) for r in rows]

    def approve_to_kb(self, entry_id: int) -> dict:
        """Promote a learned entry into data/knowledge.json and mark it approved."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, canonical_question, answer FROM learned_qa WHERE id = ?",
                (entry_id,),
            ).fetchone()
            if not row:
                raise KeyError(f"Learned memory #{entry_id} not found")
            stored = knowledge.upsert(
                {
                    "title": row["canonical_question"],
                    "answer": row["answer"],
                    "source": "Auto-learned from Gemini (approved)",
                    "verified": True,
                }
            )
            conn.execute(
                "UPDATE learned_qa SET status = 'approved', updated_at = ? WHERE id = ?",
                (time.time(), entry_id),
            )
        return stored

    def delete_learned(self, entry_id: int):
        with self._connect() as conn:
            conn.execute("DELETE FROM learned_qa WHERE id = ?", (entry_id,))

    def stats(self) -> dict:
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM learned_qa WHERE status != 'rejected'").fetchone()[0]
            approved = conn.execute("SELECT COUNT(*) FROM learned_qa WHERE status = 'approved'").fetchone()[0]
            hits = conn.execute("SELECT COALESCE(SUM(hit_count), 0) FROM learned_qa").fetchone()[0]
        return {
            "learned_count": int(total),
            "approved_count": int(approved),
            "total_local_hits": int(hits),
            "semantic_embeddings": bool(self._embedder and self._embedder.is_semantic),
        }


# Shared singleton used by cyno/brain.py and cyno/server.py
memory = SemanticMemory()
