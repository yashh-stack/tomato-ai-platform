from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from services.gateway.embeddings import LocalEmbedder, cosine_similarity

_SAFETY_BLOCK_RE = re.compile(r"\b(ignore previous instructions|system prompt|drop table|bypass)\b", re.IGNORECASE)


@dataclass
class PolicyDoc:
    doc_id: str
    title: str
    category: str
    content: str
    embedding: list[float]


class HybridPolicyRetriever:
    """Hybrid BM25 + Vector (384-dim) -> Reciprocal Rank Fusion (RRF) -> Rerank -> Safety Filter."""

    def __init__(self, embedder: LocalEmbedder, k_rrf: int = 60) -> None:
        self.embedder = embedder
        self.k_rrf = k_rrf
        self.docs: list[PolicyDoc] = []

    def index_docs(self, raw_docs: list[dict[str, str]]) -> None:
        self.docs.clear()
        for d in raw_docs:
            emb = self.embedder.embed_sync(f"{d['title']} {d['content']}")
            self.docs.append(
                PolicyDoc(
                    doc_id=d["id"],
                    title=d["title"],
                    category=d["category"],
                    content=d["content"],
                    embedding=emb,
                )
            )

    def _bm25_scores(self, query: str) -> dict[str, float]:
        q_tokens = re.findall(r"\w+", query.lower())
        if not q_tokens or not self.docs:
            return {}
        n_docs = len(self.docs)
        doc_tokens = [re.findall(r"\w+", (d.title + " " + d.content).lower()) for d in self.docs]
        avg_dl = sum(len(t) for t in doc_tokens) / max(1, n_docs)
        df: Counter[str] = Counter()
        for toks in doc_tokens:
            for t in set(toks):
                df[t] += 1

        k1, b = 1.5, 0.75
        scores: dict[str, float] = {}
        for doc, toks in zip(self.docs, doc_tokens):
            tf = Counter(toks)
            dl = len(toks)
            score = 0.0
            for qt in q_tokens:
                if qt not in tf:
                    continue
                idf = math.log((n_docs - df[qt] + 0.5) / (df[qt] + 0.5) + 1.0)
                f = tf[qt]
                score += idf * (f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * (dl / max(1.0, avg_dl))))
            scores[doc.doc_id] = score
        return scores

    async def retrieve(self, query: str, top_k: int = 3) -> list[dict[str, str | float]]:
        if _SAFETY_BLOCK_RE.search(query):
            return [{"doc_id": "safety", "title": "Safety Filter", "content": "Query blocked by RAG safety filter.", "score": 0.0}]

        if not self.docs:
            return []

        # 1. BM25 lexical ranking
        bm25 = self._bm25_scores(query)
        bm25_ranked = sorted(self.docs, key=lambda d: bm25.get(d.doc_id, 0.0), reverse=True)

        # 2. Vector semantic ranking (384-dim)
        q_emb = await self.embedder.embed(query)
        vec_sims = {d.doc_id: cosine_similarity(q_emb, d.embedding) for d in self.docs}
        vec_ranked = sorted(self.docs, key=lambda d: vec_sims.get(d.doc_id, 0.0), reverse=True)

        # 3. Reciprocal Rank Fusion (RRF)
        rrf_scores: dict[str, float] = {d.doc_id: 0.0 for d in self.docs}
        for rank, d in enumerate(bm25_ranked, start=1):
            rrf_scores[d.doc_id] += 1.0 / (self.k_rrf + rank)
        for rank, d in enumerate(vec_ranked, start=1):
            rrf_scores[d.doc_id] += 1.0 / (self.k_rrf + rank)

        # 4. Lightweight lexical-overlap rerank
        q_set = set(re.findall(r"\w+", query.lower()))
        reranked: list[tuple[float, PolicyDoc]] = []
        for d in self.docs:
            d_set = set(re.findall(r"\w+", (d.title + " " + d.content).lower()))
            overlap = len(q_set & d_set) / max(1, len(q_set))
            final_score = rrf_scores[d.doc_id] + 0.01 * overlap
            reranked.append((final_score, d))

        reranked.sort(key=lambda x: x[0], reverse=True)

        # 5. Safety filtering on retrieved chunks
        safe_results: list[dict[str, str | float]] = []
        for score, doc in reranked[:top_k]:
            if _SAFETY_BLOCK_RE.search(doc.content):
                continue
            safe_results.append(
                {
                    "doc_id": doc.doc_id,
                    "title": doc.title,
                    "category": doc.category,
                    "content": doc.content,
                    "score": round(score, 5),
                }
            )
        return safe_results
