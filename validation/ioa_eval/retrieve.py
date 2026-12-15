"""Retrieval baselines for operator briefing RAG."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

import numpy as np
from rank_bm25 import BM25Okapi
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


TOKEN_RE = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")


def tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall((text or "").lower())


@dataclass
class RankedHit:
    doc_id: str
    score: float
    rank: int


class RandomRetriever:
    name = "random"

    def __init__(self, seed: int = 42) -> None:
        self.rng = np.random.default_rng(seed)
        self.doc_ids: list[str] = []
        self.docs: list[str] = []

    def fit(self, doc_ids: list[str], docs: list[str]) -> None:
        self.doc_ids = list(doc_ids)
        self.docs = list(docs)

    def query(self, text: str, top_k: int = 10, exclude_ids: set[str] | None = None) -> list[RankedHit]:
        exclude_ids = exclude_ids or set()
        candidates = [i for i, d in enumerate(self.doc_ids) if d not in exclude_ids]
        self.rng.shuffle(candidates)
        hits = []
        for rank, idx in enumerate(candidates[:top_k], start=1):
            hits.append(RankedHit(self.doc_ids[idx], float(len(candidates) - rank), rank))
        return hits


class TfidfRetriever:
    name = "tfidf"

    def __init__(self) -> None:
        self.vectorizer = TfidfVectorizer(
            lowercase=True,
            token_pattern=r"[a-z0-9]+",
            ngram_range=(1, 2),
            min_df=1,
            max_df=0.95,
        )
        self.doc_ids: list[str] = []
        self.matrix = None

    def fit(self, doc_ids: list[str], docs: list[str]) -> None:
        self.doc_ids = list(doc_ids)
        self.matrix = self.vectorizer.fit_transform(docs)

    def query(self, text: str, top_k: int = 10, exclude_ids: set[str] | None = None) -> list[RankedHit]:
        exclude_ids = exclude_ids or set()
        q = self.vectorizer.transform([text])
        sims = cosine_similarity(q, self.matrix).ravel()
        order = np.argsort(-sims)
        hits: list[RankedHit] = []
        for idx in order:
            doc_id = self.doc_ids[int(idx)]
            if doc_id in exclude_ids:
                continue
            hits.append(RankedHit(doc_id, float(sims[idx]), len(hits) + 1))
            if len(hits) >= top_k:
                break
        return hits


class BM25Retriever:
    name = "bm25"

    def __init__(self, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.doc_ids: list[str] = []
        self.bm25: BM25Okapi | None = None

    def fit(self, doc_ids: list[str], docs: list[str]) -> None:
        self.doc_ids = list(doc_ids)
        corpus = [tokenize(d) for d in docs]
        self.bm25 = BM25Okapi(corpus, k1=self.k1, b=self.b)

    def query(self, text: str, top_k: int = 10, exclude_ids: set[str] | None = None) -> list[RankedHit]:
        assert self.bm25 is not None
        exclude_ids = exclude_ids or set()
        scores = self.bm25.get_scores(tokenize(text))
        order = np.argsort(-scores)
        hits: list[RankedHit] = []
        for idx in order:
            doc_id = self.doc_ids[int(idx)]
            if doc_id in exclude_ids:
                continue
            hits.append(RankedHit(doc_id, float(scores[idx]), len(hits) + 1))
            if len(hits) >= top_k:
                break
        return hits


def reciprocal_rank(hits: list[RankedHit], relevant: set[str]) -> float:
    for h in hits:
        if h.doc_id in relevant:
            return 1.0 / h.rank
    return 0.0


def recall_at_k(hits: list[RankedHit], relevant: set[str], k: int) -> float:
    if not relevant:
        return float("nan")
    got = {h.doc_id for h in hits[:k]}
    return len(got & relevant) / len(relevant)


def precision_at_k(hits: list[RankedHit], relevant: set[str], k: int) -> float:
    got = {h.doc_id for h in hits[:k]}
    if k == 0:
        return 0.0
    return len(got & relevant) / float(k)


def ndcg_at_k(hits: list[RankedHit], relevant: set[str], k: int) -> float:
    dcg = 0.0
    for h in hits[:k]:
        rel = 1.0 if h.doc_id in relevant else 0.0
        dcg += rel / math.log2(h.rank + 1)
    ideal_hits = min(len(relevant), k)
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, ideal_hits + 1))
    return (dcg / idcg) if idcg > 0 else 0.0


def bootstrap_ci(
    values: list[float], n_boot: int = 1000, alpha: float = 0.05, seed: int = 0
) -> tuple[float, float, float]:
    arr = np.asarray([v for v in values if not (isinstance(v, float) and math.isnan(v))], dtype=float)
    if arr.size == 0:
        return float("nan"), float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    means = []
    for _ in range(n_boot):
        sample = rng.choice(arr, size=arr.size, replace=True)
        means.append(float(sample.mean()))
    lo, hi = np.quantile(means, [alpha / 2, 1 - alpha / 2])
    return float(arr.mean()), float(lo), float(hi)


def type_index(docs: list) -> dict[str, set[str]]:
    idx: dict[str, set[str]] = defaultdict(set)
    for d in docs:
        idx[d.accident_type].add(d.id)
    return idx
