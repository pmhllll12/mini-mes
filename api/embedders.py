"""RAG 임베딩 모델. 같은 인터페이스로 로컬 ONNX 모델과 Gemini 임베딩 API를 쓴다.

- OnnxE5Embedder: intfloat/multilingual-e5-small 공식 ONNX (tools/download_rag_model.py로 받음).
  torch 없이 onnxruntime + tokenizers만 쓴다 (vision-worker와 같은 방식, arm64 서버에서도 동작).
- GeminiEmbedder: gemini-embedding-001. 무료 등급 한도를 쓰므로 적재·평가는 사용자 확인 후 실행한다.

벡터는 모두 L2 정규화해서 돌려준다 (pgvector 코사인 거리 <=> 와 내적이 같은 순서가 되도록).
chunk_embedding.model 에는 Embedder.name 이 들어간다. 같은 모델이라도 차원·전처리가 바뀌면 이름을 바꾼다.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Protocol

import numpy as np

RAG_MODEL_DIR = Path(os.getenv("RAG_MODEL_DIR", "/rag-models"))
DEFAULT_EMBEDDER = os.getenv("RAG_EMBEDDER", "multilingual-e5-small")
GEMINI_EMBED_MODEL = os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001")
GEMINI_EMBED_DIM = int(os.getenv("GEMINI_EMBED_DIM", "768"))


class EmbedderUnavailable(Exception):
    """모델 파일이나 API 키가 없어 임베딩을 만들 수 없음 (API는 503)"""


class Embedder(Protocol):
    name: str
    dim: int

    def embed_documents(self, texts: list[str]) -> np.ndarray: ...

    def embed_query(self, text: str) -> np.ndarray: ...


def _l2_normalize(x: np.ndarray) -> np.ndarray:
    norm = np.linalg.norm(x, axis=1, keepdims=True)
    return (x / np.maximum(norm, 1e-12)).astype(np.float32)


class OnnxE5Embedder:
    """e5 계열: 질문은 'query: ', 문서는 'passage: ' 접두어 + 토큰 평균(mean pooling) + L2 정규화 (모델 카드 방식)"""

    def __init__(self, model_dir: Path, batch_size: int = 16, threads: int | None = None):
        meta_path = model_dir / "model.json"
        if not meta_path.exists():
            raise EmbedderUnavailable(f"임베딩 모델 없음: {model_dir} (tools/download_rag_model.py로 받기)")
        import onnxruntime as ort
        from tokenizers import Tokenizer

        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.name = meta["name"]
        self.dim = int(meta["dim"])
        self.query_prefix = meta["query_prefix"]
        self.passage_prefix = meta["passage_prefix"]
        self.batch_size = batch_size

        self.tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=int(meta["max_length"]))
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("<pad>"), pad_token="<pad>")

        opts = ort.SessionOptions()
        # 서버(1 OCPU)에서 API 요청 처리를 막지 않도록 스레드 수를 제한
        opts.intra_op_num_threads = threads or int(os.getenv("RAG_ONNX_THREADS", "1"))
        self.session = ort.InferenceSession(str(model_dir / "model.onnx"), opts, providers=["CPUExecutionProvider"])
        self.input_names = {i.name for i in self.session.get_inputs()}

    def _encode(self, texts: list[str]) -> np.ndarray:
        out = []
        for i in range(0, len(texts), self.batch_size):
            batch = self.tokenizer.encode_batch(texts[i:i + self.batch_size])
            ids = np.array([e.ids for e in batch], dtype=np.int64)
            mask = np.array([e.attention_mask for e in batch], dtype=np.int64)
            feeds = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self.input_names:
                feeds["token_type_ids"] = np.zeros_like(ids)
            hidden = self.session.run(None, feeds)[0]                      # (B, T, D)
            m = mask[..., None].astype(np.float32)
            out.append((hidden * m).sum(axis=1) / np.maximum(m.sum(axis=1), 1e-9))
        return _l2_normalize(np.concatenate(out)) if out else np.zeros((0, self.dim), np.float32)

    def embed_documents(self, texts: list[str]) -> np.ndarray:
        return self._encode([self.passage_prefix + t for t in texts])

    def embed_query(self, text: str) -> np.ndarray:
        return self._encode([self.query_prefix + text])[0]


class GeminiEmbedder:
    """Gemini 임베딩 API. 문서는 RETRIEVAL_DOCUMENT, 질문은 RETRIEVAL_QUERY 작업 유형 (제목·절 제목은 본문 앞에 붙여 보냄).
    3072 미만 차원은 정규화되어 오지 않으므로 직접 L2 정규화한다 (API 문서 안내)."""

    BATCH = 50

    def __init__(self, api_key: str | None = None, model: str = GEMINI_EMBED_MODEL, dim: int = GEMINI_EMBED_DIM,
                 client=None):
        from google.genai import types
        if client is None:
            api_key = api_key or os.getenv("GEMINI_API_KEY")
            if not api_key:
                raise EmbedderUnavailable("GEMINI_API_KEY 없음")
            from google import genai
            client = genai.Client(api_key=api_key, http_options=types.HttpOptions(
                timeout=60_000, retry_options=types.HttpRetryOptions(attempts=3),
            ))
        self.client = client
        self.types = types
        self.model = model
        self.dim = dim
        self.name = f"{model}@{dim}"

    def _embed(self, contents: list[str], task_type: str) -> np.ndarray:
        config = self.types.EmbedContentConfig(task_type=task_type, output_dimensionality=self.dim)
        resp = self.client.models.embed_content(model=self.model, contents=contents, config=config)
        return np.array([e.values for e in resp.embeddings], dtype=np.float32)

    def embed_documents(self, texts: list[str]) -> np.ndarray:
        rows = [self._embed(texts[i:i + self.BATCH], "RETRIEVAL_DOCUMENT") for i in range(0, len(texts), self.BATCH)]
        return _l2_normalize(np.concatenate(rows)) if rows else np.zeros((0, self.dim), np.float32)

    def embed_query(self, text: str) -> np.ndarray:
        return _l2_normalize(self._embed([text], "RETRIEVAL_QUERY"))[0]


def search_models() -> list[str]:
    """GET /rag/search에서 고를 수 있는 모델. 첫 번째가 기본값.
    공개 서버에서 Gemini 한도가 검색 요청으로 소모되지 않도록 기본은 로컬 모델만 허용"""
    names = [n.strip() for n in os.getenv("RAG_SEARCH_MODELS", "").split(",") if n.strip()]
    return names or [DEFAULT_EMBEDDER]


_cache: dict[str, Embedder] = {}
_lock = threading.Lock()


def get_embedder(name: str | None = None) -> Embedder:
    """이름으로 임베더를 만든다 (프로세스당 한 번 로드). 'gemini-embedding-001@768' 형식이면 Gemini."""
    name = name or DEFAULT_EMBEDDER
    with _lock:
        if name not in _cache:
            if name.startswith("gemini-"):
                model, _, dim = name.partition("@")
                _cache[name] = GeminiEmbedder(model=model, dim=int(dim) if dim else GEMINI_EMBED_DIM)
            else:
                _cache[name] = OnnxE5Embedder(RAG_MODEL_DIR / name)
        return _cache[name]
