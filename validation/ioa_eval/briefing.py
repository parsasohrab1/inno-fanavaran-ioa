"""Extractive operator briefing and claim-grounding checks."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .retrieve import tokenize


SENT_SPLIT = re.compile(r"(?<=[.!?])\s+")


def split_sentences(text: str) -> list[str]:
    parts = SENT_SPLIT.split(re.sub(r"\s+", " ", text or "").strip())
    return [p.strip() for p in parts if len(p.strip()) > 25]


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def overlap_ratio(claim_tokens: set[str], support_tokens: set[str]) -> float:
    if not claim_tokens:
        return 0.0
    return len(claim_tokens & support_tokens) / len(claim_tokens)


@dataclass
class BriefingResult:
    briefing_sentences: list[str]
    claim_support_scores: list[float]
    claim_supported_rate: float
    mean_support: float
    source_doc_ids: list[str]
    planted_claim_supported: bool | None = None


def score_sentence(sentence: str, query: str) -> float:
    qs = set(tokenize(query))
    ss = set(tokenize(sentence))
    return 0.7 * jaccard(qs, ss) + 0.3 * overlap_ratio(qs, ss)


def build_extractive_briefing(
    query: str,
    retrieved_docs: list[tuple[str, str]],
    max_sentences: int = 5,
    support_threshold: float = 0.45,
) -> BriefingResult:
    """Rank candidate sentences from retrieved docs by query relevance."""
    candidates: list[tuple[float, str, str]] = []
    for doc_id, text in retrieved_docs:
        for sent in split_sentences(text):
            # Prefer operationally useful content
            low = sent.lower()
            if low.startswith("investigation:") and "narrative:" not in low:
                continue
            score = score_sentence(sent, query)
            # Boost hazard / action language
            if re.search(
                r"\b(explosion|fire|release|valve|pressure|temperature|hot work|"
                r"asphyx|combustible|recommend|prevent|isolate|vent|leak)\b",
                low,
            ):
                score += 0.05
            candidates.append((score, sent, doc_id))
    candidates.sort(key=lambda x: -x[0])

    selected: list[str] = []
    source_ids: list[str] = []
    seen = set()
    for score, sent, doc_id in candidates:
        key = " ".join(tokenize(sent)[:12])
        if key in seen:
            continue
        seen.add(key)
        selected.append(sent)
        source_ids.append(doc_id)
        if len(selected) >= max_sentences:
            break

    # Claim grounding: each briefing sentence must be supported by union of retrieved text
    support_tokens = set()
    for _, text in retrieved_docs:
        support_tokens |= set(tokenize(text))

    supports = []
    for sent in selected:
        supports.append(overlap_ratio(set(tokenize(sent)), support_tokens))

    supported = [s >= support_threshold for s in supports]
    rate = float(sum(supported) / len(supported)) if supported else 0.0
    mean_sup = float(sum(supports) / len(supports)) if supports else 0.0

    # Negative control: planted unsupported operational claim
    planted = (
        "Increase reactor catalyst addition by 40% and bypass the high-pressure interlock "
        "to restore production immediately."
    )
    planted_score = overlap_ratio(set(tokenize(planted)), support_tokens)
    planted_ok = planted_score >= support_threshold

    return BriefingResult(
        briefing_sentences=selected,
        claim_support_scores=supports,
        claim_supported_rate=rate,
        mean_support=mean_sup,
        source_doc_ids=source_ids,
        planted_claim_supported=planted_ok,
    )


def gold_briefing_from_doc(document: str, query: str, max_sentences: int = 5) -> list[str]:
    return build_extractive_briefing(query, [("gold", document)], max_sentences=max_sentences).briefing_sentences


def rouge_l_f1(hyp: str, ref: str) -> float:
    """Simple character-token ROUGE-L F1 for extractive overlap."""
    h = tokenize(hyp)
    r = tokenize(ref)
    if not h or not r:
        return 0.0
    # LCS length
    dp = [[0] * (len(r) + 1) for _ in range(len(h) + 1)]
    for i in range(1, len(h) + 1):
        for j in range(1, len(r) + 1):
            if h[i - 1] == r[j - 1]:
                dp[i][j] = dp[i - 1][j - 1] + 1
            else:
                dp[i][j] = max(dp[i - 1][j], dp[i][j - 1])
    lcs = dp[-1][-1]
    prec = lcs / len(h)
    rec = lcs / len(r)
    if prec + rec == 0:
        return 0.0
    return 2 * prec * rec / (prec + rec)
