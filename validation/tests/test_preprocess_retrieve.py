from ioa_eval.briefing import build_extractive_briefing, rouge_l_f1
from ioa_eval.preprocess import clean_narrative, make_query, build_docs
from ioa_eval.retrieve import BM25Retriever, reciprocal_rank


def test_clean_narrative_strips_preamble():
    raw = (
        "The CSB's final report was released on February 13, 2019. "
        "On June 27, 2016, explosions and fire occurred at the Enterprise plant."
    )
    out = clean_narrative(raw)
    assert out.lower().startswith("on june 27")
    assert "final report" not in out.lower()


def test_make_query_masks_dates_and_facility():
    narrative = (
        "On 03/23/2005 a series of explosions occurred at Example Refinery during restart. "
        "Fifteen workers were killed and 180 others were injured near temporary trailers."
    )
    q = make_query(narrative, "Example Refinery")
    assert "<date>" in q
    assert "example" not in q.lower()


def test_bm25_ranks_matching_doc_first():
    docs = [
        "combustible dust explosion sugar silo ignition housekeeping",
        "ammonia refrigeration release valve failure",
        "hot work fire tank vapors permit",
    ]
    ids = ["dust", "nh3", "hotwork"]
    r = BM25Retriever()
    r.fit(ids, docs)
    hits = r.query("combustible dust sugar silo housekeeping", top_k=3)
    assert hits[0].doc_id == "dust"
    assert reciprocal_rank(hits, {"dust"}) == 1.0


def test_claim_support_high_for_extractive():
    query = "chlorine release from railcar transfer hose failure"
    retrieved = [
        (
            "1",
            "A chlorine release occurred during railcar transfer when a hose failed. "
            "Operators should isolate the railcar and activate water spray mitigation.",
        )
    ]
    brief = build_extractive_briefing(query, retrieved, max_sentences=2)
    assert brief.claim_supported_rate >= 0.9
    assert brief.mean_support >= 0.9


def test_rouge_identical():
    assert rouge_l_f1("valve isolation failed", "valve isolation failed") == 1.0


def test_build_docs_filters_short():
    rows = [
        {
            "id": "1",
            "name": "Short",
            "url": "http://example",
            "accident_type": "Release",
            "location": "TX",
            "occurred_on": "01/01/2010",
            "description": "Too short",
        },
        {
            "id": "2",
            "name": "Long enough incident",
            "url": "http://example",
            "accident_type": "Release",
            "location": "TX",
            "occurred_on": "01/01/2010",
            "description": (
                "The CSB's final report was released on January 1, 2011. "
                "On January 1, 2010, a toxic chemical release occurred at a processing unit "
                "when a transfer hose failed during unloading, injuring nearby workers."
            ),
        },
    ]
    docs = build_docs(rows)
    assert len(docs) == 1
    assert docs[0].id == "2"
