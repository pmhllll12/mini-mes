"""RAG 문서 적재·검색 (11주차).

- 원문: docs/rag-corpus/ 의 Markdown (YAML 머리말 + 본문). README.md 는 적재하지 않는다.
- 조각: 본문을 '## ' 절 단위로 나눈다. 문서들이 절마다 한 가지 주제(정의·원인·조치…)로 쓰여 있어서
  고정 길이 자르기보다 인용하기 좋다. 임베딩에는 "문서 제목 / 절 제목 + 내용"을 넣어 절만 봐도 무슨 문서인지 알게 한다.
- 적재는 멱등: 원문 SHA-256이 같으면 조각을 그대로 두고, 바뀐 문서만 조각을 다시 만든다(임베딩은 CASCADE로 지워짐).
  원문에서 사라진 문서는 지운다. 그다음 해당 모델의 임베딩이 없는 조각만 임베딩한다.
- 검색: 한 모델의 임베딩만 대상으로 코사인 거리(pgvector <=>) 정확 검색. 제품·불량 유형 조건을 주면
  그 값이거나 공통 문서(NULL)인 것만 본다.

DB 접근은 SQL로 한다 (pgvector 타입을 ORM에 넣지 않으려고). 함수들은 Connection을 받으므로
호출한 쪽이 트랜잭션을 정한다 (CLI는 engine.begin(), 테스트는 롤백).
"""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import yaml
from sqlalchemy import text
from sqlalchemy.engine import Connection

from embedders import Embedder

DOC_TYPES = ("sop", "action", "rca_report")
_FRONT_MATTER = re.compile(r"^---\n(.*?)\n---\n(.*)$", re.S)


@dataclass
class Chunk:
    index: int
    heading: str | None
    content: str


@dataclass
class CorpusDoc:
    path: str                    # 코퍼스 기준 상대 경로 (POSIX)
    doc_id: str
    title: str
    doc_type: str
    product_type: str | None
    defect_class: str | None
    content_hash: str
    chunks: list[Chunk] = field(default_factory=list)


def embed_text(title: str, heading: str | None, content: str) -> str:
    """임베딩에 넣는 문자열 (적재·평가가 같은 함수를 쓴다)"""
    head = f"{title} / {heading}" if heading else title
    return f"{head}\n{content}"


def split_sections(body: str) -> list[Chunk]:
    """'## ' 절 단위로 나눈다. 맨 위 '# ' 제목 줄은 버리고(제목은 머리말에 있음), 첫 절 앞 내용은 제목 없는 조각"""
    chunks: list[Chunk] = []
    heading: str | None = None
    lines: list[str] = []

    def flush():
        content = "\n".join(lines).strip()
        if content:
            chunks.append(Chunk(len(chunks), heading, content))

    for line in body.splitlines():
        if line.startswith("## "):
            flush()
            heading, lines = line[3:].strip(), []
        elif line.startswith("# ") and heading is None and not any(x.strip() for x in lines):
            continue
        else:
            lines.append(line)
    flush()
    return chunks


def parse_document(path: Path, root: Path) -> CorpusDoc:
    raw = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    m = _FRONT_MATTER.match(raw)
    if not m:
        raise ValueError(f"{path}: YAML 머리말 없음")
    meta = yaml.safe_load(m.group(1)) or {}
    for key in ("doc_id", "title", "doc_type"):
        if not meta.get(key):
            raise ValueError(f"{path}: 머리말에 {key} 없음")
    if meta["doc_type"] not in DOC_TYPES:
        raise ValueError(f"{path}: doc_type={meta['doc_type']!r}")
    return CorpusDoc(
        path=path.relative_to(root).as_posix(),
        doc_id=meta["doc_id"],
        title=meta["title"],
        doc_type=meta["doc_type"],
        product_type=meta.get("product_type"),
        defect_class=meta.get("defect_class"),
        content_hash=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        chunks=split_sections(m.group(2)),
    )


def corpus_files(root: Path) -> list[Path]:
    """코퍼스의 .md 파일 (README 제외). 숨은 폴더·파일(.으로 시작)은 건너뛰고 심볼릭 링크 폴더는 따라간다.
    쿠버네티스 ConfigMap 볼륨은 실제 파일을 ..<타임스탬프>/ 숨은 폴더에 두고 위 폴더를 심볼릭 링크로 걸기 때문
    (rglob은 링크를 따라가지 않아 파드마다 다른 숨은 경로가 저장되고, 적재할 때마다 전부 다시 만들게 됨)"""
    files = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        files += [Path(dirpath) / f for f in filenames
                  if f.endswith(".md") and not f.startswith(".") and f.lower() != "readme.md"]
    return sorted(files, key=lambda p: p.relative_to(root).as_posix())


def read_corpus(root: Path) -> list[CorpusDoc]:
    docs = [parse_document(p, root) for p in corpus_files(root)]
    seen: dict[str, str] = {}
    for d in docs:
        if d.doc_id in seen:
            raise ValueError(f"doc_id 중복: {d.doc_id} ({seen[d.doc_id]}, {d.path})")
        seen[d.doc_id] = d.path
    return docs


@dataclass
class LoadStats:
    documents: int = 0
    unchanged: int = 0
    upserted: int = 0
    removed: int = 0
    chunks_embedded: int = 0


def sync_documents(conn: Connection, docs: list[CorpusDoc]) -> LoadStats:
    """문서·조각 테이블을 원문과 맞춘다 (임베딩은 만들지 않음)"""
    stats = LoadStats(documents=len(docs))
    existing = {r.path: (r.document_id, r.content_hash)
                for r in conn.execute(text("SELECT path, document_id, content_hash FROM document"))}
    for d in docs:
        old = existing.get(d.path)
        if old and old[1] == d.content_hash:
            stats.unchanged += 1
            continue
        params = {"doc_id": d.doc_id, "path": d.path, "title": d.title, "doc_type": d.doc_type,
                  "product_type": d.product_type, "defect_class": d.defect_class, "content_hash": d.content_hash}
        if old:
            document_id = old[0]
            conn.execute(text("DELETE FROM document_chunk WHERE document_id = :id"), {"id": document_id})
            conn.execute(text(
                "UPDATE document SET doc_id = :doc_id, title = :title, doc_type = :doc_type, "
                "product_type = :product_type, defect_class = :defect_class, content_hash = :content_hash, "
                "loaded_at = now() WHERE document_id = :id"
            ), {**params, "id": document_id})
        else:
            # 다른 경로에서 같은 doc_id를 쓰던 문서(파일 이동)는 먼저 지운다
            conn.execute(text("DELETE FROM document WHERE doc_id = :doc_id AND path <> :path"), params)
            document_id = conn.execute(text(
                "INSERT INTO document (doc_id, path, title, doc_type, product_type, defect_class, content_hash) "
                "VALUES (:doc_id, :path, :title, :doc_type, :product_type, :defect_class, :content_hash) "
                "RETURNING document_id"
            ), params).scalar_one()
        for c in d.chunks:
            conn.execute(text(
                "INSERT INTO document_chunk (document_id, chunk_index, heading, content) VALUES (:d, :i, :h, :c)"
            ), {"d": document_id, "i": c.index, "h": c.heading, "c": c.content})
        stats.upserted += 1

    gone = set(existing) - {d.path for d in docs}
    if gone:
        conn.execute(text("DELETE FROM document WHERE path = ANY(:paths)"), {"paths": sorted(gone)})
    stats.removed = len(gone)
    return stats


def _vec(v: np.ndarray) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in v.tolist()) + "]"


def embed_missing(conn: Connection, embedder: Embedder, batch: int = 32) -> int:
    """이 모델의 임베딩이 없는 조각만 임베딩해 넣는다. 넣은 조각 수를 돌려준다"""
    rows = conn.execute(text(
        "SELECT c.chunk_id, d.title, c.heading, c.content FROM document_chunk c JOIN document d USING (document_id) "
        "WHERE NOT EXISTS (SELECT 1 FROM chunk_embedding e WHERE e.chunk_id = c.chunk_id AND e.model = :m) "
        "ORDER BY c.chunk_id"
    ), {"m": embedder.name}).all()
    for i in range(0, len(rows), batch):
        part = rows[i:i + batch]
        vecs = embedder.embed_documents([embed_text(r.title, r.heading, r.content) for r in part])
        if vecs.shape != (len(part), embedder.dim):
            raise ValueError(f"임베딩 모양이 이상함: {vecs.shape}, 기대 ({len(part)}, {embedder.dim})")
        conn.execute(text(
            "INSERT INTO chunk_embedding (chunk_id, model, embedding) VALUES (:c, :m, CAST(:v AS vector))"
        ), [{"c": r.chunk_id, "m": embedder.name, "v": _vec(v)} for r, v in zip(part, vecs)])
    return len(rows)


def load_corpus(conn: Connection, root: Path, embedders: list[Embedder]) -> LoadStats:
    stats = sync_documents(conn, read_corpus(root))
    for e in embedders:
        stats.chunks_embedded += embed_missing(conn, e)
    return stats


@dataclass
class SearchHit:
    doc_id: str
    title: str
    doc_type: str
    product_type: str | None
    defect_class: str | None
    path: str
    chunk_id: int
    heading: str | None
    content: str
    score: float                 # 코사인 유사도 (1 - 코사인 거리)


def search(conn: Connection, embedder: Embedder, query: str, k: int = 5, *, product_type: str | None = None,
           defect_class: str | None = None, doc_types: list[str] | None = None) -> list[SearchHit]:
    q = embedder.embed_query(query)
    where = ["e.model = :model"]
    params: dict = {"model": embedder.name, "q": _vec(q), "k": k}
    if product_type:
        where.append("(d.product_type = :pt OR d.product_type IS NULL)")
        params["pt"] = product_type
    if defect_class:
        where.append("(d.defect_class = :dc OR d.defect_class IS NULL)")
        params["dc"] = defect_class
    if doc_types:
        where.append("d.doc_type = ANY(:dts)")
        params["dts"] = list(doc_types)
    rows = conn.execute(text(
        "SELECT d.doc_id, d.title, d.doc_type, d.product_type, d.defect_class, d.path, "
        "c.chunk_id, c.heading, c.content, 1 - (e.embedding <=> CAST(:q AS vector)) AS score "
        "FROM chunk_embedding e JOIN document_chunk c USING (chunk_id) JOIN document d USING (document_id) "
        f"WHERE {' AND '.join(where)} "
        "ORDER BY e.embedding <=> CAST(:q AS vector), c.chunk_id LIMIT :k"
    ), params).all()
    return [SearchHit(**{**r._mapping, "score": float(r.score)}) for r in rows]


def indexed_chunks(conn: Connection, model: str) -> int:
    return conn.execute(text("SELECT count(*) FROM chunk_embedding WHERE model = :m"), {"m": model}).scalar_one()
