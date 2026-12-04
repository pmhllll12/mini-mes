"""RAG 적재·검색 (api/rag.py, GET /rag/search).

- 적재·검색 로직은 가짜 임베더(글자 2-gram 해시)로 검사한다. 모델 파일 없이 CI에서 돈다.
- DB에 쓰는 테스트는 한 트랜잭션 안에서 하고 롤백한다 (적재는 원문에 없는 문서를 지우므로, 로컬 DB에 적재해 둔 문서도 롤백으로 보존).
- 실제 e5 모델 검사는 models/rag/multilingual-e5-small 이 있을 때만 (tools/download_rag_model.py).
"""
import hashlib
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import text

import embedders
import main
import rag
from database import engine

PROJECT = Path(__file__).resolve().parents[2]
CORPUS = PROJECT / "docs" / "rag-corpus"
E5_DIR = PROJECT / "models" / "rag" / "multilingual-e5-small"


class FakeEmbedder:
    """글자 2-gram을 해시해 세는 결정적 임베딩. 겹치는 단어가 많을수록 가깝다"""

    name = "test-fake-bigram"
    dim = 64

    def _one(self, s: str) -> np.ndarray:
        v = np.zeros(self.dim, np.float32)
        s = s.replace(" ", "")
        for a, b in zip(s, s[1:]):
            v[int(hashlib.md5((a + b).encode()).hexdigest(), 16) % self.dim] += 1
        return v / max(np.linalg.norm(v), 1e-9)

    def embed_documents(self, texts):
        return np.stack([self._one(t) for t in texts]) if texts else np.zeros((0, self.dim), np.float32)

    def embed_query(self, text):
        return self._one(text)


DOC_A = """---
doc_id: T-A-001
title: 시험 너트 긁힘 조치
doc_type: action
product_type: metal_nut
defect_class: scratch
---

# 시험 너트 긁힘 조치 (가상)

## 1. 정의
너트 윗면 긁힘 자국

## 2. 원인
공구 마모와 칩 엉킴
"""
DOC_B = """---
doc_id: T-B-001
title: 시험 강판 스케일 조치
doc_type: action
product_type: steel_surface
defect_class: rolled-in_scale
---

## 1. 정의
강판 표면에 검은 스케일이 눌려 박힘

## 2. 원인
디스케일러 노즐 막힘
"""
DOC_COMMON = """---
doc_id: T-C-001
title: 시험 공통 절차
doc_type: sop
---

## 1. 격리
불량 로트를 격리 구역으로 옮긴다
"""


@pytest.fixture
def conn():
    with engine.connect() as c:
        tx = c.begin()
        try:
            yield c
        finally:
            tx.rollback()


@pytest.fixture
def corpus(tmp_path):
    (tmp_path / "action").mkdir()
    (tmp_path / "action" / "a.md").write_text(DOC_A, encoding="utf-8")
    (tmp_path / "action" / "b.md").write_text(DOC_B, encoding="utf-8")
    (tmp_path / "common.md").write_text(DOC_COMMON, encoding="utf-8")
    (tmp_path / "README.md").write_text("# 적재 안 함", encoding="utf-8")
    return tmp_path


# ---------- 조각 나누기 ----------

def test_split_sections_drops_title_and_keeps_preamble():
    chunks = rag.split_sections("# 제목\n\n머리 설명\n\n## 1. 정의\n내용 1\n\n## 2. 원인\n내용 2\n")
    assert [(c.index, c.heading, c.content) for c in chunks] == [
        (0, None, "머리 설명"), (1, "1. 정의", "내용 1"), (2, "2. 원인", "내용 2"),
    ]


def test_split_sections_skips_empty_sections():
    chunks = rag.split_sections("## 빈 절\n\n## 있는 절\n내용\n")
    assert [(c.index, c.heading) for c in chunks] == [(0, "있는 절")]


def test_parse_document_reads_front_matter_and_crlf(tmp_path):
    p = tmp_path / "x.md"
    p.write_bytes(DOC_A.replace("\n", "\r\n").encode("utf-8"))
    d = rag.parse_document(p, tmp_path)
    assert (d.doc_id, d.doc_type, d.product_type, d.defect_class, d.path) == (
        "T-A-001", "action", "metal_nut", "scratch", "x.md")
    assert [c.heading for c in d.chunks] == ["1. 정의", "2. 원인"]


def test_read_corpus_rejects_duplicate_doc_id(corpus):
    (corpus / "dup.md").write_text(DOC_A, encoding="utf-8")
    with pytest.raises(ValueError, match="doc_id 중복"):
        rag.read_corpus(corpus)


def test_read_corpus_handles_configmap_layout(tmp_path):
    """ConfigMap 볼륨 구조: 실제 파일은 ..<타임스탬프>/ 숨은 폴더, 위 폴더는 심볼릭 링크.
    경로는 숨은 폴더가 아니라 링크 이름 기준이어야 파드가 바뀌어도 같다 (12-04 k3d에서 발견)"""
    real = tmp_path / "..2026_12_04_03_13_43.635477625"
    (real / "action").mkdir(parents=True)
    (real / "action" / "a.md").write_text(DOC_A, encoding="utf-8")
    (real / "common.md").write_text(DOC_COMMON, encoding="utf-8")
    try:
        (tmp_path / "..data").symlink_to(real.name, target_is_directory=True)
        (tmp_path / "action").symlink_to("..data/action", target_is_directory=True)
        (tmp_path / "common.md").symlink_to("..data/common.md")
    except OSError:
        pytest.skip("심볼릭 링크를 만들 권한 없음 (Windows)")
    assert [d.path for d in rag.read_corpus(tmp_path)] == ["action/a.md", "common.md"]


def test_read_corpus_skips_hidden_dirs(corpus):
    (corpus / ".git").mkdir()
    (corpus / ".git" / "x.md").write_text(DOC_A, encoding="utf-8")   # 같은 doc_id라 읽으면 중복 오류
    assert sorted(d.path for d in rag.read_corpus(corpus)) == ["action/a.md", "action/b.md", "common.md"]


def test_real_corpus_parses():
    docs = rag.read_corpus(CORPUS)
    assert len(docs) >= 20
    assert all(len(d.chunks) >= 3 for d in docs)
    assert sum(len(d.chunks) for d in docs) < 1000   # 정확 검색(인덱스 없음) 전제가 깨지면 알 수 있게


# ---------- 적재 (멱등) ----------

def test_load_is_idempotent_and_tracks_changes(conn, corpus):
    fake = FakeEmbedder()
    s1 = rag.load_corpus(conn, corpus, [fake])
    assert (s1.documents, s1.upserted, s1.unchanged, s1.chunks_embedded) == (3, 3, 0, 5)

    s2 = rag.load_corpus(conn, corpus, [fake])
    assert (s2.upserted, s2.unchanged, s2.removed, s2.chunks_embedded) == (0, 3, 0, 0)

    # 문서 하나 수정 -> 그 문서 조각만 다시 만들고 다시 임베딩
    (corpus / "action" / "a.md").write_text(DOC_A + "\n## 3. 조치\n공구 교체\n", encoding="utf-8")
    s3 = rag.load_corpus(conn, corpus, [fake])
    assert (s3.upserted, s3.unchanged, s3.chunks_embedded) == (1, 2, 3)

    # 문서 삭제 -> DB에서도 삭제 (조각·임베딩은 CASCADE)
    (corpus / "action" / "b.md").unlink()
    s4 = rag.load_corpus(conn, corpus, [fake])
    assert s4.removed == 1
    assert conn.execute(text("SELECT count(*) FROM document WHERE doc_id = 'T-B-001'")).scalar() == 0
    assert rag.indexed_chunks(conn, fake.name) == 4


def test_moved_file_keeps_doc_id_unique(conn, corpus):
    fake = FakeEmbedder()
    rag.load_corpus(conn, corpus, [fake])
    (corpus / "action" / "a.md").rename(corpus / "moved.md")
    rag.load_corpus(conn, corpus, [fake])
    paths = conn.execute(text("SELECT path FROM document WHERE doc_id = 'T-A-001'")).scalars().all()
    assert paths == ["moved.md"]


# ---------- 검색 ----------

def test_search_ranks_and_filters(conn, corpus):
    fake = FakeEmbedder()
    rag.load_corpus(conn, corpus, [fake])

    hits = rag.search(conn, fake, "디스케일러 노즐 막힘", k=3)
    assert (hits[0].doc_id, hits[0].heading) == ("T-B-001", "2. 원인")
    assert hits == sorted(hits, key=lambda h: -h.score)

    # 제품 조건: 그 제품 문서 + 공통 문서(product_type NULL)만
    hits = rag.search(conn, fake, "디스케일러 노즐 막힘", k=10, product_type="metal_nut")
    assert {h.doc_id for h in hits} == {"T-A-001", "T-C-001"}

    hits = rag.search(conn, fake, "격리", k=10, doc_types=["sop"])
    assert {h.doc_id for h in hits} == {"T-C-001"}


def test_search_only_uses_requested_model(conn, corpus):
    class OtherFake(FakeEmbedder):
        name = "test-fake-other"
        dim = 32

    rag.load_corpus(conn, corpus, [FakeEmbedder()])
    # 다른 모델(차원도 다름)로는 임베딩이 없으니 결과 없음 - 차원이 달라도 오류가 나지 않아야 함
    assert rag.search(conn, OtherFake(), "너트 긁힘") == []


# ---------- API ----------

@pytest.fixture
def committed_fake_corpus(corpus, monkeypatch):
    """API는 자기 연결을 쓰므로 커밋해야 보인다. 끝나면 테스트 문서만 지운다 (다른 문서는 건드리지 않음)"""
    fake = FakeEmbedder()
    docs = rag.read_corpus(corpus)
    with engine.begin() as c:
        # load_corpus(sync_documents)는 원문에 없는 문서를 지우므로 쓰지 않고, __test__/ 경로로 직접 넣는다
        for d in docs:
            d.path = f"__test__/{d.path}"
            c.execute(text("DELETE FROM document WHERE doc_id = :i"), {"i": d.doc_id})
        _insert_docs(c, docs)
        rag.embed_missing(c, fake)
    monkeypatch.setattr(main, "search_models", lambda: [fake.name])
    monkeypatch.setattr(main, "get_embedder", lambda name: fake)
    try:
        yield fake
    finally:
        with engine.begin() as c:
            c.execute(text("DELETE FROM document WHERE path LIKE '\\_\\_test\\_\\_/%'"))
            # embed_missing이 이미 적재된 다른 문서에도 가짜 임베딩을 넣었을 수 있음
            c.execute(text("DELETE FROM chunk_embedding WHERE model = :m"), {"m": fake.name})


def _insert_docs(c, docs):
    for d in docs:
        doc_pk = c.execute(text(
            "INSERT INTO document (doc_id, path, title, doc_type, product_type, defect_class, content_hash) "
            "VALUES (:doc_id, :path, :title, :doc_type, :product_type, :defect_class, :content_hash) RETURNING document_id"
        ), {k: getattr(d, k) for k in ("doc_id", "path", "title", "doc_type", "product_type", "defect_class",
                                        "content_hash")}).scalar_one()
        for ch in d.chunks:
            c.execute(text("INSERT INTO document_chunk (document_id, chunk_index, heading, content) "
                           "VALUES (:d, :i, :h, :c)"), {"d": doc_pk, "i": ch.index, "h": ch.heading, "c": ch.content})


def test_api_search(client, committed_fake_corpus):
    r = client.get("/rag/search", params={"q": "디스케일러 노즐 막힘", "k": 2, "product_type": "steel_surface"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["model"] == "test-fake-bigram"
    assert body["indexed_chunks"] >= 5
    assert body["results"][0]["doc_id"] == "T-B-001"
    assert body["results"][0]["heading"] == "2. 원인"
    assert len(body["results"]) == 2


def test_api_rejects_unknown_model_and_doc_type(client, monkeypatch):
    monkeypatch.setattr(main, "search_models", lambda: ["multilingual-e5-small"])
    assert client.get("/rag/search", params={"q": "x", "model": "gemini-embedding-001@768"}).status_code == 400
    assert client.get("/rag/search", params={"q": "x", "doc_type": "manual"}).status_code == 400


def test_api_503_when_model_files_missing(client, monkeypatch, tmp_path):
    monkeypatch.setattr(embedders, "RAG_MODEL_DIR", tmp_path)
    monkeypatch.setattr(main, "search_models", lambda: ["no-such-model"])
    r = client.get("/rag/search", params={"q": "너트"})
    assert r.status_code == 503
    assert "임베딩 모델 없음" in r.json()["detail"]


# ---------- 실제 모델 (있을 때만) ----------

@pytest.mark.skipif(not (E5_DIR / "model.onnx").exists(), reason="e5 모델 없음 (tools/download_rag_model.py)")
def test_e5_real_corpus_sanity(conn):
    e5 = embedders.OnnxE5Embedder(E5_DIR)
    assert e5.embed_query("테스트").shape == (384,)
    rag.load_corpus(conn, CORPUS, [e5])
    # 대표 질문 2개만 확인 (검색 품질 평가는 evaluate/rag_eval.py에서)
    top = [h.doc_id for h in rag.search(conn, e5, "나사산 꼭대기가 뭉개지고 외경이 작아졌다", k=3, product_type="screw")]
    assert "ACT-SC-TTP" in top
    top = [h.doc_id for h in rag.search(conn, e5, "강판에 검은 비늘 모양 스케일이 박혀 있다", k=3)]
    assert "ACT-ST-RIS" in top
