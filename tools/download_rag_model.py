"""RAG 로컬 임베딩 모델(ONNX)과 토크나이저를 받는다.

intfloat/multilingual-e5-small (MIT, 384차원)의 공식 ONNX 내보내기를 커밋 고정으로 받아
models/rag/<이름>/ 에 model.onnx · tokenizer.json · model.json 으로 둔다 (gitignore).
api의 embedders.OnnxE5Embedder가 이 폴더 구조를 읽는다.

    python tools/download_rag_model.py            # 기본 위치 models/rag/
    python tools/download_rag_model.py --out DIR

파일이 이미 있고 SHA-256이 model.json 기록과 같으면 다시 받지 않는다.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import requests

PROJECT = Path(__file__).resolve().parents[1]

MODELS = {
    "multilingual-e5-small": {
        "repo": "intfloat/multilingual-e5-small",
        "revision": "614241f622f53c4eeff9890bdc4f31cfecc418b3",
        "files": {"model.onnx": "onnx/model.onnx", "tokenizer.json": "onnx/tokenizer.json"},
        "dim": 384,
        # e5 계열은 질문·문서 앞에 접두어를 붙여 학습됨 (모델 카드)
        "query_prefix": "query: ",
        "passage_prefix": "passage: ",
        "pooling": "mean",
        "max_length": 512,
        "license": "MIT",
    },
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def download(url: str, dest: Path) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length", 0))
        done, shown = 0, -1
        with tmp.open("wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
                done += len(chunk)
                pct = done * 10 // total if total else -1
                if pct != shown:            # 10% 단위로만 출력 (로그가 길어지지 않게)
                    shown = pct
                    print(f"  {dest.name}: {done / 1e6:.0f}/{total / 1e6:.0f} MB", flush=True)
    tmp.replace(dest)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default="multilingual-e5-small", choices=sorted(MODELS))
    ap.add_argument("--out", type=Path, default=PROJECT / "models" / "rag")
    args = ap.parse_args()

    spec = MODELS[args.model]
    target = args.out / args.model
    target.mkdir(parents=True, exist_ok=True)
    meta_path = target / "model.json"
    old = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}

    hashes = {}
    for local, remote in spec["files"].items():
        dest = target / local
        if dest.exists() and old.get("sha256", {}).get(local) == sha256(dest):
            print(f"  {local}: 이미 있음")
        else:
            url = f"https://huggingface.co/{spec['repo']}/resolve/{spec['revision']}/{remote}"
            download(url, dest)
        hashes[local] = sha256(dest)

    meta = {"name": args.model, **{k: v for k, v in spec.items() if k != "files"}, "sha256": hashes}
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{target} 준비됨")
    return 0


if __name__ == "__main__":
    sys.exit(main())
