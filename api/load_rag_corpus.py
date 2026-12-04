"""
RAG 문서 코퍼스(docs/rag-corpus/) -> document · document_chunk · chunk_embedding 적재.

멱등: 바뀐 문서만 조각을 다시 만들고, 사라진 문서는 지우고, 지정한 모델의 임베딩이 없는 조각만 임베딩한다.
여러 번 실행해도 행이 늘지 않는다. 한 트랜잭션이라 중간에 실패하면 아무것도 바뀌지 않는다.

--embedder 를 여러 번 주면 모델마다 임베딩을 만든다 (모델 비교용).
  - multilingual-e5-small: 로컬 ONNX (RAG_MODEL_DIR/<이름>/, tools/download_rag_model.py로 받음)
  - gemini-embedding-001@768: Gemini API (GEMINI_API_KEY 필요, 무료 한도 사용 -> 실행 전 확인)
--no-embed 면 문서·조각만 맞춘다.
--if-ready 면 준비가 안 된 것을 실패로 보지 않는다 (차트 훅 Job용):
  RAG 테이블이 없으면(서버 DB에 schema.sql을 아직 적용 안 함) 아무것도 안 하고, 모델이 없으면 문서·조각만 맞춘다.

실행 (compose, api 컨테이너 - 코퍼스와 모델은 compose가 마운트):
  docker compose exec api python load_rag_corpus.py
로컬 (가상환경):
  cd api && RAG_MODEL_DIR=../models/rag python load_rag_corpus.py --corpus ../docs/rag-corpus
"""
import argparse
import os
import sys
import time
from pathlib import Path

from sqlalchemy import create_engine, text

import rag
from embedders import DEFAULT_EMBEDDER, EmbedderUnavailable, get_embedder

DEFAULT_DATABASE_URL = "postgresql://mes_user:mes_password@localhost:5432/mini_mes"


def main() -> int:
    ap = argparse.ArgumentParser(description="RAG 문서 코퍼스 적재")
    ap.add_argument("--corpus", type=Path, default=Path(os.getenv("RAG_CORPUS_DIR", "/rag-corpus")))
    ap.add_argument("--embedder", action="append", help=f"임베딩 모델 이름 (여러 번 가능, 기본 {DEFAULT_EMBEDDER})")
    ap.add_argument("--no-embed", action="store_true", help="문서·조각만 맞추고 임베딩은 만들지 않음")
    ap.add_argument("--if-ready", action="store_true",
                    help="RAG 테이블이 없으면 건너뛰고, 모델이 없으면 임베딩 없이 문서·조각만 맞춤 (종료 코드 0)")
    ap.add_argument("--database-url", default=os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL))
    args = ap.parse_args()

    if not args.corpus.is_dir():
        print(f"코퍼스 폴더 없음: {args.corpus}", file=sys.stderr)
        return 1
    embedders = []
    for name in [] if args.no_embed else (args.embedder or [DEFAULT_EMBEDDER]):
        try:
            embedders.append(get_embedder(name))
        except EmbedderUnavailable as e:
            if not args.if_ready:
                raise
            print(f"건너뜀: {e}", file=sys.stderr)

    started = time.perf_counter()
    engine = create_engine(args.database_url)
    with engine.begin() as conn:
        if args.if_ready and conn.execute(text("SELECT to_regclass('document_chunk')")).scalar() is None:
            print("RAG 테이블 없음 - 건너뜀 (db/schema.sql 적용 후 다시 실행)", file=sys.stderr)
            return 0
        stats = rag.load_corpus(conn, args.corpus, embedders)
        counts = {e.name: rag.indexed_chunks(conn, e.name) for e in embedders}
    print(f"문서 {stats.documents}개 (그대로 {stats.unchanged}, 새로/다시 적재 {stats.upserted}, 삭제 {stats.removed}), "
          f"새 임베딩 {stats.chunks_embedded}개, {time.perf_counter() - started:.1f}초")
    for name, n in counts.items():
        print(f"  {name}: 임베딩된 조각 {n}개")
    return 0


if __name__ == "__main__":
    sys.exit(main())
