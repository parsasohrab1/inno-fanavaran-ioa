"""One-command maturity level 5 evaluation for IOA on public CSB text."""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .briefing import build_extractive_briefing, gold_briefing_from_doc, rouge_l_f1
from .preprocess import build_docs, load_raw_jsonl, temporal_split, write_docs
from .retrieve import (
    BM25Retriever,
    RandomRetriever,
    TfidfRetriever,
    bootstrap_ci,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
    reciprocal_rank,
    type_index,
)


ROOT = Path(__file__).resolve().parents[2]
VAL = ROOT / "validation"
DATA = VAL / "data"
PROC = DATA / "processed"
RESULTS = ROOT / "results"
FIGURES = ROOT / "figures"


def evaluate_identity_retrieval(docs, retriever_factory, top_k=10):
    """Query from masked narrative prefix; index docs omit those query sentences."""
    doc_ids = [d.id for d in docs]
    corpus = [d.index_document for d in docs]
    by_id = {d.id: d for d in docs}
    metrics = defaultdict(list)
    per_query = []

    retriever = retriever_factory()
    retriever.fit(doc_ids, corpus)

    for d in docs:
        hits = retriever.query(d.query, top_k=top_k, exclude_ids=set())
        relevant = {d.id}
        rr = reciprocal_rank(hits, relevant)
        r1 = recall_at_k(hits, relevant, 1)
        r5 = recall_at_k(hits, relevant, 5)
        p5 = precision_at_k(hits, relevant, 5)
        n5 = ndcg_at_k(hits, relevant, 5)
        metrics["mrr"].append(rr)
        metrics["recall@1"].append(r1)
        metrics["recall@5"].append(r5)
        metrics["precision@5"].append(p5)
        metrics["ndcg@5"].append(n5)
        per_query.append(
            {
                "id": d.id,
                "name": d.name,
                "accident_type": d.accident_type,
                "mrr": rr,
                "recall@1": r1,
                "top_ids": [h.doc_id for h in hits[:5]],
            }
        )
    return metrics, per_query, by_id


def evaluate_type_loo(docs, retriever_factory, top_k=10):
    """Leave-gold-out: retrieve other incidents of the same accident type."""
    doc_ids = [d.id for d in docs]
    corpus = [d.document for d in docs]
    types = type_index(docs)
    metrics = defaultdict(list)
    per_query = []

    retriever = retriever_factory()
    retriever.fit(doc_ids, corpus)

    for d in docs:
        relevant = set(types[d.accident_type]) - {d.id}
        if len(relevant) < 1:
            continue
        hits = retriever.query(d.query, top_k=top_k, exclude_ids={d.id})
        rr = reciprocal_rank(hits, relevant)
        r5 = recall_at_k(hits, relevant, 5)
        p5 = precision_at_k(hits, relevant, 5)
        n5 = ndcg_at_k(hits, relevant, 5)
        metrics["mrr"].append(rr)
        metrics["recall@5"].append(r5)
        metrics["precision@5"].append(p5)
        metrics["ndcg@5"].append(n5)
        per_query.append(
            {
                "id": d.id,
                "accident_type": d.accident_type,
                "n_relevant": len(relevant),
                "mrr": rr,
                "recall@5": r5,
                "top_ids": [h.doc_id for h in hits[:5]],
            }
        )
    return metrics, per_query


def evaluate_briefings(docs, retriever_factory, top_k=5):
    from .retrieve import tokenize

    doc_ids = [d.id for d in docs]
    corpus = [d.document for d in docs]
    by_id = {d.id: d for d in docs}
    retriever = retriever_factory()
    retriever.fit(doc_ids, corpus)

    support_rates = []
    mean_supports = []
    rouge_scores = []
    gold_ground = []
    planted_false_alarm = []
    details = []

    for d in docs:
        hits = retriever.query(d.query, top_k=top_k, exclude_ids={d.id})
        retrieved = [(h.doc_id, by_id[h.doc_id].document) for h in hits if h.doc_id in by_id]
        brief = build_extractive_briefing(d.query, retrieved, max_sentences=5)
        gold = gold_briefing_from_doc(d.document, d.query, max_sentences=5)
        hyp = " ".join(brief.briefing_sentences)
        ref = " ".join(gold)
        rg = rouge_l_f1(hyp, ref)
        # Gold groundedness: fraction of briefing tokens attested in the true incident narrative
        hyp_toks = set(tokenize(hyp))
        gold_toks = set(tokenize(d.narrative))
        gg = (len(hyp_toks & gold_toks) / len(hyp_toks)) if hyp_toks else 0.0
        support_rates.append(brief.claim_supported_rate)
        mean_supports.append(brief.mean_support)
        rouge_scores.append(rg)
        gold_ground.append(gg)
        planted_false_alarm.append(1.0 if brief.planted_claim_supported else 0.0)
        details.append(
            {
                "id": d.id,
                "claim_supported_rate": brief.claim_supported_rate,
                "mean_support": brief.mean_support,
                "rouge_l_f1_vs_gold_doc_brief": rg,
                "gold_groundedness": gg,
                "planted_unsupported_accepted": bool(brief.planted_claim_supported),
                "n_sentences": len(brief.briefing_sentences),
                "retrieved_ids": [h.doc_id for h in hits],
            }
        )
    return {
        "claim_supported_rate": support_rates,
        "mean_token_support": mean_supports,
        "rouge_l_f1": rouge_scores,
        "gold_groundedness": gold_ground,
        "planted_unsupported_false_alarm_rate": planted_false_alarm,
    }, details


def summarize(metrics: dict) -> dict:
    out = {}
    for k, vals in metrics.items():
        mean, lo, hi = bootstrap_ci(vals, n_boot=1000, seed=17)
        out[k] = {
            "mean": mean,
            "ci95": [lo, hi],
            "n": len([v for v in vals if v == v]),
        }
    return out


def run(cutoff_year: int = 2015) -> dict:
    RESULTS.mkdir(parents=True, exist_ok=True)
    FIGURES.mkdir(parents=True, exist_ok=True)
    PROC.mkdir(parents=True, exist_ok=True)

    raw_path = PROC / "csb_investigations.jsonl"
    if not raw_path.exists():
        raise FileNotFoundError(
            f"Missing {raw_path}. Run: python -m ioa_eval.download_csb"
        )

    provenance = {}
    prov_path = PROC / "DATA_PROVENANCE.json"
    if prov_path.exists():
        provenance = json.loads(prov_path.read_text())

    rows = load_raw_jsonl(raw_path)
    docs = build_docs(rows)
    write_docs(docs, PROC / "csb_docs.jsonl")
    train, test = temporal_split(docs, cutoff_year=cutoff_year)

    factories = {
        "random": lambda: RandomRetriever(seed=42),
        "tfidf": TfidfRetriever,
        "bm25": BM25Retriever,
    }

    results = {
        "product": "ioa",
        "maturity_level": 5,
        "task": (
            "Retrieval-augmented chemical-process operator briefing / claim grounding "
            "on public US CSB investigation narratives (not live DCS; not NTSB/aviation)"
        ),
        "dataset": {
            "name": "US CSB completed investigation page narratives",
            "source_url": provenance.get(
                "source_url",
                "https://www.csb.gov/investigations/completed-investigations/?Type=2",
            ),
            "licence": provenance.get("licence"),
            "download_date_utc": provenance.get("download_date_utc"),
            "corpus_sha256": provenance.get("corpus_sha256"),
            "n_raw_usable": len(rows),
            "n_docs": len(docs),
            "n_train_pre_{}".format(cutoff_year): len(train),
            "n_test_from_{}".format(cutoff_year): len(test),
            "accident_type_counts": dict(
                sorted(
                    {
                        t: sum(1 for d in docs if d.accident_type == t)
                        for t in {d.accident_type for d in docs}
                    }.items(),
                    key=lambda kv: -kv[1],
                )
            ),
        },
        "run_utc": datetime.now(timezone.utc).isoformat(),
        "splits": {
            "identity_retrieval": (
                "query=masked narrative prefix; indexed docs omit those query sentences "
                "(non-trivial self-retrieval)"
            ),
            "type_loo": "leave-gold-out; relevant=other same accident_type",
            "external_temporal": f"identity metrics separately on pre-{cutoff_year} vs {cutoff_year}+",
            "briefing": (
                "extractive briefing from top-5 LOO docs; claim support vs retrieved tokens; "
                "ROUGE-L vs gold-doc briefing; gold groundedness = briefing token overlap with true narrative"
            ),
        },
        "methods": {},
        "limits": [
            "Public CSB web narratives, not plant DCS/SCADA streams or proprietary SOPs.",
            "No closed-loop control, no live operator deployment claims.",
            "Extractive briefing only (no generative LLM API) for reproducibility.",
            "Extractive claim-support vs retrieved tokens is near-tautological; interpret with planted-unsupported false-alarm rate and gold groundedness.",
            "Mutex: corpus/task is chemical CSB text — distinct from AvGuard/UAVGuard NTSB aviation corpora.",
            "Some CSB investigation pages returned HTTP 500 during harvest; usable subset documented in provenance.",
            "Same-type Recall@5 is modest because CSB accident-type labels are coarse and narratives are short.",
        ],
    }

    for name, factory in factories.items():
        identity_m, identity_q, _ = evaluate_identity_retrieval(docs, factory)
        type_m, type_q = evaluate_type_loo(docs, factory)
        brief_m, brief_d = evaluate_briefings(docs, factory)

        # Temporal external: evaluate identity on each split independently
        train_m, _, _ = evaluate_identity_retrieval(train, factory) if len(train) >= 5 else ({}, [], {})
        test_m, _, _ = evaluate_identity_retrieval(test, factory) if len(test) >= 5 else ({}, [], {})

        results["methods"][name] = {
            "identity_retrieval": summarize(identity_m),
            "type_loo_retrieval": summarize(type_m),
            "briefing": summarize(brief_m),
            "temporal_identity_pre_cutoff": summarize(train_m) if train_m else None,
            "temporal_identity_post_cutoff": summarize(test_m) if test_m else None,
            "n_identity_queries": len(identity_q),
            "n_type_queries": len(type_q),
            "n_briefing_queries": len(brief_d),
        }

        # Persist detailed bm25 outputs for manuscript examples
        if name == "bm25":
            (RESULTS / "bm25_identity_per_query.json").write_text(
                json.dumps(identity_q, indent=2)
            )
            (RESULTS / "bm25_type_loo_per_query.json").write_text(
                json.dumps(type_q, indent=2)
            )
            (RESULTS / "bm25_briefing_per_query.json").write_text(
                json.dumps(brief_d, indent=2)
            )

    # Headline metrics pointer
    bm = results["methods"]["bm25"]
    results["headline"] = {
        "bm25_identity_mrr": bm["identity_retrieval"]["mrr"],
        "bm25_identity_recall@1": bm["identity_retrieval"]["recall@1"],
        "bm25_type_loo_recall@5": bm["type_loo_retrieval"]["recall@5"],
        "bm25_claim_supported_rate": bm["briefing"]["claim_supported_rate"],
        "bm25_briefing_rouge_l_f1": bm["briefing"]["rouge_l_f1"],
        "bm25_gold_groundedness": bm["briefing"]["gold_groundedness"],
        "bm25_planted_unsupported_false_alarm_rate": bm["briefing"][
            "planted_unsupported_false_alarm_rate"
        ],
        "baselines_identity_mrr": {
            "random": results["methods"]["random"]["identity_retrieval"]["mrr"]["mean"],
            "tfidf": results["methods"]["tfidf"]["identity_retrieval"]["mrr"]["mean"],
            "bm25": bm["identity_retrieval"]["mrr"]["mean"],
        },
        "baselines_type_loo_recall@5": {
            "random": results["methods"]["random"]["type_loo_retrieval"]["recall@5"]["mean"],
            "tfidf": results["methods"]["tfidf"]["type_loo_retrieval"]["recall@5"]["mean"],
            "bm25": bm["type_loo_retrieval"]["recall@5"]["mean"],
        },
    }

    out_path = RESULTS / "results.json"
    out_path.write_text(json.dumps(results, indent=2))
    print(json.dumps(results["headline"], indent=2))
    print(f"Wrote {out_path}")
    return results


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run IOA CSB maturity level 5 evaluation")
    parser.add_argument("--cutoff-year", type=int, default=2015)
    args = parser.parse_args(argv)
    # Ensure package imports when run as script
    sys.path.insert(0, str(VAL))
    run(cutoff_year=args.cutoff_year)
    # plots
    from .plot_figures import plot_all

    plot_all()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
