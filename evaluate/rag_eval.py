"""
RAG 검색 평가 - 질문 세트(rag_questions.json)로 검색 방식별 정답 문서 순위를 잰다.

- 대상: docs/rag-corpus/ 를 api/rag.py와 같은 방식으로 조각내고(read_corpus, embed_text) 메모리에서 정확 검색.
  조건(product_type·defect_class는 그 값 또는 공통 문서 NULL, doc_types)도 rag.search와 같다. DB는 쓰지 않는다.
- 문서 단위 채점: 조각 상위 20개를 문서로 묶어(처음 나온 순서) 정답 문서 중 하나가 몇 위에 오는가.
    hit@k = 상위 k개 문서 안에 정답이 있는 질문 비율, MRR = 1/첫 정답 순위의 평균 (20조각 밖이면 0)
- 방식:
    bm25                         키워드 기준선 (한글은 글자 2-gram + 영숫자 단어, 의존성 없음)
    multilingual-e5-small        로컬 ONNX fp32 (tools/download_rag_model.py)
    multilingual-e5-small-int8   같은 모델 int8 양자화 (download_rag_model.py --int8)
    gemini-embedding-001@768     Gemini API - 무료 한도 소모 -> 실행 전 사용자 확인. 결과는 evaluate/results/rag_cache/에 캐시
- 자원: 방식마다 새 프로세스에서 돌려 최대 메모리(RSS)를 따로 잰다. ONNX 스레드는 서버와 같은 1개가 기본.

한계: 질문과 문서를 같은 사람이 썼고 문서가 28개뿐이라 점수는 후하게 나오기 쉽다. 방식 간 비교용이다.

사용법 (api 가상환경 - onnxruntime·tokenizers·pyyaml 필요):
    .venv-api/Scripts/python.exe evaluate/rag_eval.py
    .venv-api/Scripts/python.exe evaluate/rag_eval.py --methods bm25 multilingual-e5-small --out evaluate/results/rag.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

PROJECT = Path(__file__).resolve().parents[1]
API_DIR = PROJECT / "api"
DEFAULT_METHODS = ["bm25", "multilingual-e5-small", "multilingual-e5-small-int8"]
KS = (1, 3, 5)
CHUNK_POOL = 20            # 조각 상위 몇 개까지 보고 문서 순위를 매기나
CACHE_DIR = PROJECT / "evaluate" / "results" / "rag_cache"


@dataclass
class EvalChunk:
    doc_id: str
    doc_type: str
    product_type: str | None
    defect_class: str | None
    text: str


# ---------- 검색 조건·순위·지표 (모델과 무관, 단위 테스트 대상) ----------

def filter_mask(chunks: list[EvalChunk], filters: dict | None) -> np.ndarray:
    """rag.search와 같은 조건: product_type·defect_class는 같은 값이거나 NULL(공통 문서), doc_types는 그중 하나"""
    f = filters or {}
    keep = []
    for c in chunks:
        ok = True
        if f.get("product_type"):
            ok &= c.product_type in (None, f["product_type"])
        if f.get("defect_class"):
            ok &= c.defect_class in (None, f["defect_class"])
        if f.get("doc_types"):
            ok &= c.doc_type in f["doc_types"]
        keep.append(ok)
    return np.array(keep, dtype=bool)


def rank_docs(chunks: list[EvalChunk], scores: np.ndarray, mask: np.ndarray, pool: int = CHUNK_POOL) -> list[str]:
    """조건을 통과한 조각을 점수 높은 순(같으면 앞 조각)으로 pool개 뽑아 문서 ID를 처음 나온 순서로"""
    idx = np.flatnonzero(mask)
    order = idx[np.lexsort((idx, -scores[idx]))][:pool]
    docs: list[str] = []
    for i in order:
        if chunks[i].doc_id not in docs:
            docs.append(chunks[i].doc_id)
    return docs


def first_hit(ranked: list[str], relevant: list[str]) -> int | None:
    """정답 문서 중 가장 먼저 나온 순위 (1부터), 없으면 None"""
    for r, doc_id in enumerate(ranked, 1):
        if doc_id in relevant:
            return r
    return None


def summarize(ranks: list[int | None]) -> dict:
    n = len(ranks)
    out = {f"hit@{k}": sum(1 for r in ranks if r and r <= k) / n for k in KS}
    out["mrr"] = sum(1 / r for r in ranks if r) / n
    out["n"] = n
    return out


# ---------- 키워드 기준선 ----------

_WORD = re.compile(r"[0-9a-z]+(?:[-_][0-9a-z]+)*|[가-힣]+")


def tokenize(text: str) -> list[str]:
    """영숫자 단어는 그대로, 한글 덩어리는 글자 2-gram (조사가 붙어도 겹치게). 한 글자 한글은 그대로"""
    out = []
    for w in _WORD.findall(text.lower()):
        if w[0] < "가":
            out.append(w)
        elif len(w) == 1:
            out.append(w)
        else:
            out.extend(w[i:i + 2] for i in range(len(w) - 1))
    return out


class BM25:
    name = "bm25"

    def __init__(self, texts: list[str], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs = [Counter(tokenize(t)) for t in texts]
        self.lens = np.array([sum(d.values()) for d in self.docs], dtype=np.float64)
        self.avg = float(self.lens.mean()) if len(self.docs) else 0.0
        df = Counter(tok for d in self.docs for tok in d)
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def scores(self, query: str) -> np.ndarray:
        s = np.zeros(len(self.docs))
        norm = self.k1 * (1 - self.b + self.b * self.lens / max(self.avg, 1e-9))
        for tok in set(tokenize(query)):
            idf = self.idf.get(tok)
            if idf is None:
                continue
            tf = np.array([d.get(tok, 0) for d in self.docs], dtype=np.float64)
            s += idf * tf * (self.k1 + 1) / (tf + norm)
        return s


# ---------- 실행 (방식마다 자식 프로세스) ----------

def load_chunks(corpus: Path) -> list[EvalChunk]:
    sys.path.insert(0, str(API_DIR))
    import rag  # api/rag.py - 적재와 같은 조각·임베딩 입력

    return [EvalChunk(d.doc_id, d.doc_type, d.product_type, d.defect_class, rag.embed_text(d.title, c.heading, c.content))
            for d in rag.read_corpus(corpus) for c in d.chunks]


def peak_rss_mb() -> float | None:
    try:
        import resource  # Linux
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    except ImportError:
        pass
    try:
        import psutil  # Windows: peak working set
        return psutil.Process().memory_info().peak_wset / 2**20
    except (ImportError, AttributeError):
        return None


class _Cached:
    """API 임베더 결과를 파일에 캐시 (Gemini 한도를 다시 쓰지 않도록). 키는 종류+문자열 해시"""

    def __init__(self, inner, path: Path):
        self.inner, self.path, self.name, self.dim = inner, path, inner.name, inner.dim
        self.data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        self.calls = 0

    def _get(self, kind: str, texts: list[str], fn) -> np.ndarray:
        keys = [hashlib.sha256(f"{kind}\n{t}".encode()).hexdigest() for t in texts]
        missing = [i for i, k in enumerate(keys) if k not in self.data]
        if missing:
            self.calls += 1
            vecs = fn([texts[i] for i in missing])
            for i, v in zip(missing, vecs):
                self.data[keys[i]] = [float(x) for x in v]
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data), encoding="utf-8")
        return np.array([self.data[k] for k in keys], dtype=np.float32)

    def embed_documents(self, texts):
        return self._get("doc", texts, self.inner.embed_documents)

    def embed_query(self, text):
        return self._get("query", [text], lambda ts: [self.inner.embed_query(ts[0])])[0]


def make_embedder(method: str, model_dir: Path, threads: int):
    sys.path.insert(0, str(API_DIR))
    import embedders

    if method.startswith("gemini-"):
        model, _, dim = method.partition("@")
        e = embedders.GeminiEmbedder(model=model, dim=int(dim) if dim else embedders.GEMINI_EMBED_DIM)
        return _Cached(e, CACHE_DIR / f"{method.replace('@', '_')}.json")
    return embedders.OnnxE5Embedder(model_dir / method, threads=threads)


def run_method(method: str, corpus: str, questions: list[dict], model_dir: str, threads: int) -> dict:
    rss_start = peak_rss_mb()
    chunks = load_chunks(Path(corpus))
    texts = [c.text for c in chunks]

    t0 = time.perf_counter()
    if method == "bm25":
        bm25 = BM25(texts)
        score_fn = bm25.scores
    else:
        emb = make_embedder(method, Path(model_dir), threads)
        doc_vecs = emb.embed_documents(texts)

        def score_fn(q: str) -> np.ndarray:
            return doc_vecs @ emb.embed_query(q)
    index_s = time.perf_counter() - t0

    rows, query_ms = [], []
    for q in questions:
        t = time.perf_counter()
        scores = score_fn(q["question"])
        query_ms.append((time.perf_counter() - t) * 1000)
        ranked = rank_docs(chunks, scores, filter_mask(chunks, q.get("filters")))
        rows.append({"id": q["id"], "rank": first_hit(ranked, q["relevant"]), "top": ranked[:5]})
    return {"method": method, "chunks": len(chunks), "index_seconds": index_s, "query_ms": query_ms,
            "rss_start_mb": rss_start, "peak_rss_mb": peak_rss_mb(), "rows": rows}


# ---------- 출력 ----------

def _fmt_mb(x):
    return f"{x:.0f}" if x is not None else "-"


def report(results: list[dict], questions: list[dict]) -> str:
    by_id = {q["id"]: q for q in questions}
    lines = [f"질문 {len(questions)}개, 조각 {results[0]['chunks']}개 (문서 단위 채점, 조각 상위 {CHUNK_POOL}개)", ""]
    lines.append(f"{'방식':<28} {'hit@1':>6} {'hit@3':>6} {'hit@5':>6} {'MRR':>6} "
                 f"{'질문 ms(평균/p95)':>17} {'색인 s':>7} {'최대 메모리 MB':>14}")
    for r in results:
        s = summarize([x["rank"] for x in r["rows"]])
        ms = np.array(r["query_ms"])
        lines.append(f"{r['method']:<28} {s['hit@1']:>6.3f} {s['hit@3']:>6.3f} {s['hit@5']:>6.3f} {s['mrr']:>6.3f} "
                     f"{ms.mean():>8.1f}/{np.percentile(ms, 95):<8.1f} {r['index_seconds']:>7.1f} "
                     f"{_fmt_mb(r['peak_rss_mb']):>14}")

    groups = {}
    for q in questions:
        groups.setdefault(f"유형={q['category']}", []).append(q["id"])
        groups.setdefault("조건 있음" if q.get("filters") else "조건 없음", []).append(q["id"])
    lines += ["", "묶음별 hit@3 / MRR"]
    lines.append(f"{'묶음':<14} {'n':>3}  " + "  ".join(f"{r['method']:>28}" for r in results))
    for g, ids in groups.items():
        cells = []
        for r in results:
            s = summarize([x["rank"] for x in r["rows"] if x["id"] in ids])
            cells.append(f"{s['hit@3']:.3f} / {s['mrr']:.3f}".rjust(28))
        lines.append(f"{g:<14} {len(ids):>3}  " + "  ".join(cells))

    lines += ["", "1위가 아닌 질문 (방식별 정답 순위, - 는 20조각 안에 없음)"]
    for qid in by_id:
        ranks = [next(x["rank"] for x in r["rows"] if x["id"] == qid) for r in results]
        if any(rk != 1 for rk in ranks):
            cells = " ".join(f"{(str(rk) if rk else '-'):>3}" for rk in ranks)
            lines.append(f"  {cells}  {qid}: {by_id[qid]['question']} -> {by_id[qid]['relevant']}")
    return "\n".join(lines)


def check_questions(questions: list[dict], chunks: list[EvalChunk]) -> None:
    """정답 문서가 코퍼스에 있고, 질문 조건을 통과할 수 있는지 (불가능한 질문 방지)"""
    ids = [q["id"] for q in questions]
    if len(ids) != len(set(ids)):
        raise ValueError("질문 id 중복")
    for q in questions:
        passing = {chunks[i].doc_id for i in np.flatnonzero(filter_mask(chunks, q.get("filters")))}
        bad = [d for d in q["relevant"] if d not in passing]
        if bad:
            raise ValueError(f"{q['id']}: 정답 {bad}가 코퍼스에 없거나 조건에 걸러짐")


def main() -> int:
    ap = argparse.ArgumentParser(description="RAG 검색 평가")
    ap.add_argument("--methods", nargs="+", default=DEFAULT_METHODS)
    ap.add_argument("--corpus", type=Path, default=PROJECT / "docs" / "rag-corpus")
    ap.add_argument("--questions", type=Path, default=PROJECT / "evaluate" / "rag_questions.json")
    ap.add_argument("--model-dir", type=Path, default=Path(os.getenv("RAG_MODEL_DIR", PROJECT / "models" / "rag")))
    ap.add_argument("--threads", type=int, default=1, help="ONNX 스레드 (서버 RAG_ONNX_THREADS 기본 1)")
    ap.add_argument("--out", type=Path, help="질문별 순위·상위 문서·시간을 JSON으로 저장")
    args = ap.parse_args()

    if any(m.startswith("gemini-") for m in args.methods) and not os.getenv("GEMINI_API_KEY"):
        print("GEMINI_API_KEY 없음 (Gemini는 무료 한도를 쓰므로 실행 전 확인)", file=sys.stderr)
        return 1
    questions = json.loads(args.questions.read_text(encoding="utf-8"))
    check_questions(questions, load_chunks(args.corpus))

    results = []
    for m in args.methods:
        print(f"[{m}] 실행 중", file=sys.stderr, flush=True)
        with ProcessPoolExecutor(max_workers=1) as ex:   # 방식마다 새 프로세스 (메모리 측정이 섞이지 않게)
            results.append(ex.submit(run_method, m, str(args.corpus), questions, str(args.model_dir),
                                     args.threads).result())
    print(report(results, questions))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
