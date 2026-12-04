"""RAG 검색 평가의 조건·순위·지표·키워드 기준선 단위 테스트 (모델·DB 없이)"""
import numpy as np
import pytest

from rag_eval import BM25, EvalChunk, filter_mask, first_hit, rank_docs, summarize, tokenize


def _chunks():
    return [
        EvalChunk("A", "action", "metal_nut", "scratch", "너트 긁힘"),
        EvalChunk("A", "action", "metal_nut", "scratch", "공구 마모"),
        EvalChunk("B", "action", "screw", "thread_top", "나사산 꼭대기"),
        EvalChunk("C", "sop", None, None, "공통 절차"),
        EvalChunk("R", "rca_report", "metal_nut", "color", "얼룩 사례"),
    ]


def test_filter_includes_common_docs_like_rag_search():
    ch = _chunks()
    assert filter_mask(ch, None).all()
    assert filter_mask(ch, {"product_type": "metal_nut"}).tolist() == [True, True, False, True, True]
    assert filter_mask(ch, {"product_type": "metal_nut", "defect_class": "scratch"}).tolist() == [
        True, True, False, True, False]
    assert filter_mask(ch, {"doc_types": ["sop", "rca_report"]}).tolist() == [False, False, False, True, True]


def test_rank_docs_dedupes_and_breaks_ties_by_chunk_order():
    ch = _chunks()
    scores = np.array([0.5, 0.9, 0.5, 0.5, 0.1])
    assert rank_docs(ch, scores, np.ones(5, bool)) == ["A", "B", "C", "R"]
    assert rank_docs(ch, scores, filter_mask(ch, {"product_type": "screw"})) == ["B", "C"]
    assert rank_docs(ch, scores, np.ones(5, bool), pool=2) == ["A"]   # 상위 2조각이 모두 A


def test_first_hit_and_summary():
    assert first_hit(["X", "A", "B"], ["B", "A"]) == 2
    assert first_hit(["X"], ["A"]) is None
    s = summarize([1, 2, None, 4])
    assert s["hit@1"] == 0.25 and s["hit@3"] == 0.5 and s["hit@5"] == 0.75
    assert s["mrr"] == pytest.approx((1 + 0.5 + 0.25) / 4)


def test_tokenize_korean_bigrams_and_ids():
    assert tokenize("EQ-003 사이클타임은") == ["eq-003", "사이", "이클", "클타", "타임", "임은"]
    assert tokenize("rolled-in_scale 칩") == ["rolled-in_scale", "칩"]


def test_bm25_prefers_overlap_and_ignores_unknown_words():
    bm = BM25(["나사산 꼭대기가 뭉개짐", "너트 윗면 긁힘", "강판 스케일"])
    s = bm.scores("나사산 꼭대기 손상")
    assert int(np.argmax(s)) == 0
    assert not bm.scores("전혀없는말").any()
