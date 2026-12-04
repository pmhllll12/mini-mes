"""RAG 테이블(db/schema.sql의 document·document_chunk·chunk_embedding)과 pgvector 확장 확인.

API가 아직 이 테이블을 쓰지 않으므로 SQL로 직접 검사한다. 한 트랜잭션 안에서 넣고 마지막에 롤백해 DB에 남기지 않는다.
"""
import pytest
from sqlalchemy import text

from database import engine


@pytest.fixture
def conn():
    with engine.connect() as c:
        tx = c.begin()
        try:
            yield c
        finally:
            tx.rollback()


def _insert_doc(conn, path: str) -> int:
    return conn.execute(text(
        "INSERT INTO document (doc_id, path, title, doc_type, product_type, defect_class, content_hash) "
        "VALUES (:path, :path, '테스트 문서', 'sop', 'metal_nut', 'scratch', repeat('0', 64)) RETURNING document_id"
    ), {"path": path}).scalar_one()


def _insert_chunk(conn, document_id: int, idx: int, content: str) -> int:
    return conn.execute(text(
        "INSERT INTO document_chunk (document_id, chunk_index, heading, content) "
        "VALUES (:d, :i, '1. 개요', :c) RETURNING chunk_id"
    ), {"d": document_id, "i": idx, "c": content}).scalar_one()


def _embed(conn, chunk_id: int, model: str, vec: list[float]) -> None:
    conn.execute(text(
        "INSERT INTO chunk_embedding (chunk_id, model, embedding) VALUES (:c, :m, CAST(:v AS vector))"
    ), {"c": chunk_id, "m": model, "v": str(vec)})


def test_vector_extension_installed(conn):
    assert conn.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).scalar() == 1


def test_cosine_search_per_model_with_different_dimensions(conn):
    doc = _insert_doc(conn, "__test__/rag_schema.md")
    near = _insert_chunk(conn, doc, 0, "가까운 조각")
    far = _insert_chunk(conn, doc, 1, "먼 조각")
    # 모델마다 차원이 달라도 같은 테이블에 들어가야 한다 (차원 없는 vector 컬럼)
    _embed(conn, near, "test-3d", [1.0, 0.0, 0.0])
    _embed(conn, far, "test-3d", [0.0, 1.0, 0.0])
    _embed(conn, near, "test-2d", [0.0, 1.0])
    _embed(conn, far, "test-2d", [1.0, 0.0])

    def search(model: str, query: list[float]) -> list[int]:
        return list(conn.execute(text(
            "SELECT e.chunk_id FROM chunk_embedding e JOIN document_chunk c USING (chunk_id) "
            "WHERE e.model = :m AND c.document_id = :d "
            "ORDER BY e.embedding <=> CAST(:q AS vector)"
        ), {"m": model, "d": doc, "q": str(query)}).scalars())

    assert search("test-3d", [0.9, 0.1, 0.0]) == [near, far]
    assert search("test-2d", [0.1, 0.9]) == [near, far]


def test_deleting_document_cascades_to_chunks_and_embeddings(conn):
    doc = _insert_doc(conn, "__test__/rag_cascade.md")
    chunk = _insert_chunk(conn, doc, 0, "조각")
    _embed(conn, chunk, "test-3d", [1.0, 0.0, 0.0])

    conn.execute(text("DELETE FROM document WHERE document_id = :d"), {"d": doc})

    assert conn.execute(text("SELECT count(*) FROM document_chunk WHERE document_id = :d"), {"d": doc}).scalar() == 0
    assert conn.execute(text("SELECT count(*) FROM chunk_embedding WHERE chunk_id = :c"), {"c": chunk}).scalar() == 0
