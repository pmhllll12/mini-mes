"""RAG 문서 코퍼스(docs/rag-corpus/) 형식 검사. DB 없이 파일만 본다.

문서를 고치다가 머리말이 깨지거나, 본문이 가리키는 문서 번호(ACT-·SOP-·RCA-)가 없어지는 것을 막는다.
"""
import re
from pathlib import Path

import pytest
import yaml

CORPUS = Path(__file__).resolve().parents[2] / "docs" / "rag-corpus"

DOC_TYPES = {"sop", "action", "rca_report"}
# 데이터셋 불량 유형 이름 그대로 (MVTec AD metal_nut·screw, NEU-DET)
DEFECT_CLASSES = {
    "metal_nut": {"bent", "color", "flip", "scratch"},
    "screw": {"manipulated_front", "scratch_head", "scratch_neck", "thread_side", "thread_top"},
    "steel_surface": {"crazing", "inclusion", "patches", "pitted_surface", "rolled-in_scale", "scratches"},
}
DOC_ID_REF = re.compile(r"\b(?:SOP|ACT|RCA)-[A-Z0-9]+-[A-Z0-9]+\b")


def _split(path: Path) -> tuple[dict, str]:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    assert m, f"{path}: YAML 머리말(---) 없음"
    return yaml.safe_load(m.group(1)), m.group(2)


DOCS = sorted(p for p in CORPUS.rglob("*.md") if p.name != "README.md")


def test_corpus_exists():
    assert len(DOCS) >= 20


@pytest.mark.parametrize("path", DOCS, ids=lambda p: str(p.relative_to(CORPUS)))
def test_front_matter(path):
    meta, body = _split(path)
    assert set(meta) <= {"doc_id", "title", "doc_type", "product_type", "defect_class"}
    assert meta["doc_id"] and meta["title"]
    assert meta["doc_type"] in DOC_TYPES
    product = meta.get("product_type")
    if product is not None:
        assert product in DEFECT_CLASSES
    if meta.get("defect_class") is not None:
        assert product is not None, "defect_class가 있으면 product_type도 있어야 함"
        assert meta["defect_class"] in DEFECT_CLASSES[product]
    # 적재기는 ## 절 단위로 나눈다
    assert len(re.findall(r"^## ", body, re.M)) >= 3
    # 가상 문서임을 제목에 밝힌다
    assert "가상" in body.splitlines()[0] or "가상" in body.split("\n## ", 1)[0]


def test_doc_ids_unique_and_references_resolve():
    ids = {}
    bodies = {}
    for p in DOCS:
        meta, body = _split(p)
        assert meta["doc_id"] not in ids, f"doc_id 중복: {meta['doc_id']} ({p}, {ids.get(meta['doc_id'])})"
        ids[meta["doc_id"]] = p
        bodies[p] = body
    missing = {(str(p.relative_to(CORPUS)), ref) for p, body in bodies.items()
               for ref in DOC_ID_REF.findall(body) if ref not in ids}
    assert not missing, f"없는 문서 번호를 가리킴: {sorted(missing)}"


def test_every_defect_class_has_action_standard():
    covered = set()
    for p in DOCS:
        meta, _ = _split(p)
        if meta["doc_type"] == "action":
            covered.add((meta["product_type"], meta["defect_class"]))
    expected = {(prod, d) for prod, ds in DEFECT_CLASSES.items() for d in ds}
    assert covered == expected


def test_eval_questions_are_answerable():
    """evaluate/rag_questions.json의 정답 문서가 코퍼스에 있고 질문 조건을 통과한다 (문서를 고치면 평가가 깨지지 않는지)"""
    import json
    import sys

    evaluate_dir = CORPUS.parents[1] / "evaluate"
    sys.path.insert(0, str(evaluate_dir))
    import rag_eval

    questions = json.loads((evaluate_dir / "rag_questions.json").read_text(encoding="utf-8"))
    rag_eval.check_questions(questions, rag_eval.load_chunks(CORPUS))
