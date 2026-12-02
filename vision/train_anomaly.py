"""
PatchCore 이상탐지 학습 + 평가 (8주차, MVTec AD 카테고리 1개 단위)

prepare_mvtec.py가 만든 매니페스트(vision/splits/mvtec_<cat>.csv)를 그대로 따른다.
    train(정상만) → 특징 추출 → coreset 메모리 뱅크
    val           → threshold 결정 (이미지 점수 F1 최대). test로 threshold를 정하지 않는다
    test          → 최종 지표: image AUROC, pixel AUROC, AUPRO(FPR 0.3까지), threshold 기준 precision/recall/F1

anomalib Lightning Engine 대신 PatchcoreModel(torch 모듈)을 직접 쓴다: 분할을 매니페스트로 고정하고,
threshold 결정 구간(val)과 평가 구간(test)을 코드에서 명확히 나누기 위해서.

출력 (--out-dir, 기본 vision/models/<category>_<backbone>/ - gitignore):
    model.pt       메모리 뱅크 + 설정 + threshold (vision-worker가 읽을 형식)
    metrics.json   지표·설정·소요 시간
    scores.csv     val/test 이미지별 점수·판정 (오탐·미탐 확인용)
MLflow(--mlflow, 기본 켬): 프로젝트 루트 mlruns/ 에 실험 "anomaly-<category>"로 기록

사용:
    .venv-vision/Scripts/python.exe vision/train_anomaly.py --category metal_nut
    .venv-vision/Scripts/python.exe vision/train_anomaly.py --category screw --backbone resnet18
"""
import argparse
import csv
import json
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List

import numpy as np
import torch
from PIL import Image
from torch.utils.data import DataLoader, Dataset

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
IMAGENET_MEAN = (0.485, 0.456, 0.406)
IMAGENET_STD = (0.229, 0.224, 0.225)
DEFAULT_LAYERS = {"wide_resnet50_2": ["layer2", "layer3"], "resnet18": ["layer2", "layer3"]}


@dataclass
class Config:
    category: str
    backbone: str = "wide_resnet50_2"
    layers: List[str] = field(default_factory=list)
    image_size: int = 256
    coreset_ratio: float = 0.1
    num_neighbors: int = 9
    batch_size: int = 8
    seed: int = 42
    fpr_limit: float = 0.3


# ---------- 데이터 ----------

def read_manifest(path: Path) -> List[dict]:
    with path.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError(f"매니페스트가 비었습니다: {path}")
    bad = [r["path"] for r in rows if r["split"] == "train" and r["label"] != "0"]
    if bad:  # 정상만 학습 규칙 (CLAUDE.md)
        raise ValueError(f"train에 불량 이미지가 있습니다: {bad[:3]}")
    return rows


class ManifestDataset(Dataset):
    """이미지(정규화 텐서) + 마스크(0/1, 이미지와 같은 크기) + 라벨. 마스크 없는 불량은 has_mask=False"""

    def __init__(self, rows: List[dict], root: Path, image_size: int):
        self.rows, self.root, self.size = rows, root, image_size
        self.mean = torch.tensor(IMAGENET_MEAN).view(3, 1, 1)
        self.std = torch.tensor(IMAGENET_STD).view(3, 1, 1)

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, i):
        r = self.rows[i]
        img = Image.open(self.root / r["path"]).convert("RGB").resize((self.size, self.size), Image.BILINEAR)
        x = torch.from_numpy(np.asarray(img, dtype=np.float32) / 255.0).permute(2, 0, 1)
        x = (x - self.mean) / self.std
        label = int(r["label"])
        has_mask = True
        if r.get("mask_path"):
            m = Image.open(self.root / r["mask_path"]).convert("L").resize((self.size, self.size), Image.NEAREST)
            mask = torch.from_numpy((np.asarray(m) > 127).astype(np.uint8))
        else:
            mask = torch.zeros(self.size, self.size, dtype=torch.uint8)
            has_mask = label == 0  # 정상은 빈 마스크가 정답, 마스크 없는 불량은 픽셀 지표에서 제외
        return x, mask, label, has_mask, i


# ---------- 모델 ----------

def build_model(cfg: Config, device: torch.device, pre_trained: bool = True):
    from anomalib.models.image.patchcore.torch_model import PatchcoreModel
    model = PatchcoreModel(layers=cfg.layers, backbone=cfg.backbone, pre_trained=pre_trained,
                           num_neighbors=cfg.num_neighbors)
    return model.to(device)


def fit(model, loader: DataLoader, cfg: Config, device: torch.device) -> Dict[str, float]:
    """정상 이미지 임베딩 → coreset 메모리 뱅크. 임베딩은 CPU에 모아 GPU 메모리(6GB)를 아낀다"""
    model.train()
    store = []
    t0 = time.time()
    for x, *_ in loader:
        with torch.no_grad():
            store.append(model(x.to(device)).cpu())
    model.embedding_store.clear()  # forward가 넣은 GPU 사본 제거 (CPU 사본만 사용)
    bank = torch.vstack(store)
    del store
    t_embed = time.time() - t0

    from anomalib.models.components import KCenterGreedy
    t0 = time.time()
    coreset_device = device
    try:
        sampled = KCenterGreedy(embedding=bank.to(device), sampling_ratio=cfg.coreset_ratio).sample_coreset()
    except torch.OutOfMemoryError:
        torch.cuda.empty_cache()
        coreset_device = torch.device("cpu")
        print("[경고] coreset 선택 중 GPU 메모리 부족 → CPU로 다시 실행 (느림)", file=sys.stderr)
        sampled = KCenterGreedy(embedding=bank, sampling_ratio=cfg.coreset_ratio).sample_coreset()
    model.memory_bank = sampled.to(device)
    model.eval()
    return {"embeddings": int(bank.shape[0]), "embedding_dim": int(bank.shape[1]),
            "memory_bank": int(sampled.shape[0]), "embed_sec": round(t_embed, 1),
            "coreset_sec": round(time.time() - t0, 1), "coreset_device": str(coreset_device)}


@torch.no_grad()
def predict(model, loader: DataLoader, device: torch.device):
    """반환: scores(N,), maps(N,H,W) float16 CPU, masks(N,H,W) uint8, labels(N,), has_mask(N,), 평균 추론 ms/이미지"""
    model.eval()
    scores, maps, masks, labels, has_mask = [], [], [], [], []
    t0, n = time.time(), 0
    for x, m, y, hm, _ in loader:
        out = model(x.to(device))
        scores.append(out.pred_score.flatten().float().cpu())
        maps.append(out.anomaly_map.squeeze(1).to(torch.float16).cpu())
        masks.append(m)
        labels.append(y)
        has_mask.append(hm)
        n += x.shape[0]
    if device.type == "cuda":
        torch.cuda.synchronize()
    ms = (time.time() - t0) / max(n, 1) * 1000
    return (torch.cat(scores).numpy(), torch.cat(maps), torch.cat(masks),
            torch.cat(labels).numpy(), torch.cat(has_mask).numpy(), ms)


# ---------- threshold·지표 ----------

def f1_threshold(scores: np.ndarray, labels: np.ndarray) -> float:
    """F1이 최대가 되는 threshold (점수 >= threshold 이면 불량). 후보는 관측 점수들"""
    if labels.min() == labels.max():
        raise ValueError("val에 정상·불량이 모두 있어야 threshold를 정할 수 있습니다")
    candidates = np.unique(scores)
    best_i, best_f1 = len(candidates) - 1, -1.0
    for i, t in enumerate(candidates):
        pred = scores >= t
        tp = int((pred & (labels == 1)).sum())
        fp = int((pred & (labels == 0)).sum())
        fn = int((~pred & (labels == 1)).sum())
        f1 = 2 * tp / (2 * tp + fp + fn) if tp else 0.0
        if f1 > best_f1:  # 동률이면 더 낮은 threshold(먼저 나온 값) 유지 → 놓침을 줄이는 쪽
            best_i, best_f1 = i, f1
    # 관측 점수 그대로 쓰면 그 이미지가 경계에 걸려, 배포(ONNX CPU) 점수의 1e-6 수준 오차로 판정이 뒤집힌다
    # (12-02 가짜 데이터: torch 50.253048 vs onnx 50.252998). 바로 아래 점수와의 중간값 → val 판정·F1은 그대로
    if best_i == 0:
        return float(candidates[0])
    return float((candidates[best_i] + candidates[best_i - 1]) / 2)


def binary_metrics(scores: np.ndarray, labels: np.ndarray, threshold: float) -> Dict[str, float]:
    pred = scores >= threshold
    tp = int((pred & (labels == 1)).sum())
    fp = int((pred & (labels == 0)).sum())
    fn = int((~pred & (labels == 1)).sum())
    tn = int((~pred & (labels == 0)).sum())
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return {"precision": p, "recall": r, "f1": 2 * p * r / (p + r) if p + r else 0.0,
            "tp": tp, "fp": fp, "fn": fn, "tn": tn}


def image_auroc(scores: np.ndarray, labels: np.ndarray) -> float:
    from sklearn.metrics import roc_auc_score
    return float(roc_auc_score(labels, scores))


def pixel_metrics(maps: torch.Tensor, masks: torch.Tensor, has_mask: np.ndarray, fpr_limit: float) -> Dict[str, float]:
    """마스크가 있는 이미지(정상 + 마스크 있는 불량)만으로 pixel AUROC·AUPRO"""
    from sklearn.metrics import roc_auc_score
    from anomalib.metrics.aupro import _AUPRO
    keep = torch.from_numpy(has_mask.astype(bool))
    p, t = maps[keep].float(), masks[keep]
    if t.sum() == 0:
        return {"pixel_auroc": float("nan"), "aupro": float("nan"), "pixel_images": int(keep.sum())}
    # 픽셀 수가 많아 AUROC는 무작위 표본 대신 전부 사용 (MVTec 평가 이미지 수십 장 × 256² ≈ 수백만)
    pix_auroc = float(roc_auc_score(t.flatten().numpy(), p.flatten().numpy()))
    aupro = _AUPRO(fpr_limit=fpr_limit)
    aupro.update(p, t)
    return {"pixel_auroc": pix_auroc, "aupro": float(aupro.compute()), "pixel_images": int(keep.sum())}


# ---------- 실행 ----------

def run(cfg: Config, manifest: Path, root: Path, out_dir: Path, device: torch.device,
        pre_trained: bool = True, num_workers: int = 0) -> Dict:
    torch.manual_seed(cfg.seed)
    np.random.seed(cfg.seed)
    # RTX 30xx(Ampere)는 cuDNN TF32가 기본으로 켜져 있어 점수가 CPU(배포: vision-worker ONNX)와 최대 2.5% 달랐고,
    # val에서 정한 threshold로 판정이 1/50 뒤집혔다 (12-02 가짜 데이터 확인). 배포와 같은 FP32로 계산한다
    torch.backends.cudnn.allow_tf32 = False
    torch.backends.cuda.matmul.allow_tf32 = False
    rows = read_manifest(manifest)
    splits = {s: [r for r in rows if r["split"] == s] for s in ("train", "val", "test")}
    for s, rs in splits.items():
        if not rs:
            raise ValueError(f"매니페스트에 {s} 분할이 없습니다")

    def loader(rs):
        return DataLoader(ManifestDataset(rs, root, cfg.image_size), batch_size=cfg.batch_size,
                          shuffle=False, num_workers=num_workers)

    t_start = time.time()
    model = build_model(cfg, device, pre_trained)
    fit_info = fit(model, loader(splits["train"]), cfg, device)

    v_scores, _, _, v_labels, _, _ = predict(model, loader(splits["val"]), device)
    threshold = f1_threshold(v_scores, v_labels)

    t_scores, t_maps, t_masks, t_labels, t_has_mask, ms = predict(model, loader(splits["test"]), device)
    result = {
        "config": asdict(cfg),
        "counts": {s: {"total": len(rs), "defect": sum(r["label"] == "1" for r in rs)} for s, rs in splits.items()},
        "fit": fit_info,
        "threshold": threshold,
        "val": {"image_auroc": image_auroc(v_scores, v_labels), **binary_metrics(v_scores, v_labels, threshold)},
        "test": {"image_auroc": image_auroc(t_scores, t_labels),
                 **pixel_metrics(t_maps, t_masks, t_has_mask, cfg.fpr_limit),
                 **binary_metrics(t_scores, t_labels, threshold)},
        "infer_ms_per_image": round(ms, 1),
        "device": str(device) + (f" ({torch.cuda.get_device_name(0)})" if device.type == "cuda" else ""),
        "peak_gpu_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2) if device.type == "cuda" else None,
        "total_sec": round(time.time() - t_start, 1),
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    torch.save({"format": "mini-mes-patchcore-v1", "config": asdict(cfg), "threshold": threshold,
                "memory_bank": model.memory_bank.cpu(),
                "normalize": {"mean": IMAGENET_MEAN, "std": IMAGENET_STD}}, out_dir / "model.pt")
    (out_dir / "metrics.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out_dir / "scores.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["split", "path", "defect_type", "label", "score", "pred"])
        for s, sc in (("val", v_scores), ("test", t_scores)):
            for r, v in zip(splits[s], sc):
                w.writerow([s, r["path"], r["defect_type"], r["label"], f"{v:.6f}", int(v >= threshold)])
    return result


def log_mlflow(result: Dict, out_dir: Path, tracking_dir: Path) -> None:
    import mlflow
    tracking_dir.mkdir(parents=True, exist_ok=True)
    mlflow.set_tracking_uri(f"sqlite:///{(tracking_dir / 'mlflow.db').as_posix()}")
    cfg = result["config"]
    mlflow.set_experiment(f"anomaly-{cfg['category']}")
    with mlflow.start_run(run_name=f"patchcore-{cfg['backbone']}"):
        mlflow.log_params({k: (",".join(v) if isinstance(v, list) else v) for k, v in cfg.items()})
        mlflow.log_metric("threshold", result["threshold"])
        for split in ("val", "test"):
            for k, v in result[split].items():
                if isinstance(v, float) and not np.isnan(v):
                    mlflow.log_metric(f"{split}_{k}", v)
        mlflow.log_metric("infer_ms_per_image", result["infer_ms_per_image"])
        mlflow.log_metric("total_sec", result["total_sec"])
        mlflow.log_artifact(str(out_dir / "metrics.json"))
        mlflow.log_artifact(str(out_dir / "scores.csv"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--category", required=True)
    ap.add_argument("--manifest", type=Path, help="기본 vision/splits/mvtec_<category>.csv")
    ap.add_argument("--root", type=Path, default=PROJECT / "data" / "raw" / "mvtec_ad")
    ap.add_argument("--backbone", default="wide_resnet50_2", choices=sorted(DEFAULT_LAYERS))
    ap.add_argument("--layers", nargs="+")
    ap.add_argument("--image-size", type=int, default=256)
    ap.add_argument("--coreset-ratio", type=float, default=0.1)
    ap.add_argument("--num-neighbors", type=int, default=9)
    ap.add_argument("--batch-size", type=int, default=8)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out-dir", type=Path)
    ap.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    ap.add_argument("--no-pretrained", action="store_true", help="테스트용 (가중치 다운로드 없이)")
    ap.add_argument("--no-mlflow", action="store_true")
    ap.add_argument("--mlflow-dir", type=Path, default=PROJECT / "mlruns")
    args = ap.parse_args(argv)

    cfg = Config(category=args.category, backbone=args.backbone,
                 layers=args.layers or DEFAULT_LAYERS[args.backbone], image_size=args.image_size,
                 coreset_ratio=args.coreset_ratio, num_neighbors=args.num_neighbors,
                 batch_size=args.batch_size, seed=args.seed)
    manifest = args.manifest or HERE / "splits" / f"mvtec_{args.category}.csv"
    out_dir = args.out_dir or HERE / "models" / f"{args.category}_{args.backbone}"
    result = run(cfg, manifest, args.root, out_dir, torch.device(args.device), pre_trained=not args.no_pretrained)
    if not args.no_mlflow:
        log_mlflow(result, out_dir, args.mlflow_dir)

    v, t = result["val"], result["test"]
    print(f"== {cfg.category} / {cfg.backbone} {cfg.layers} ({result['device']}, {result['total_sec']}s)")
    print(f"memory bank {result['fit']['memory_bank']}/{result['fit']['embeddings']} (dim {result['fit']['embedding_dim']}),"
          f" threshold(val F1 최대) {result['threshold']:.4f}")
    print(f"val : image AUROC {v['image_auroc']:.4f}  P {v['precision']:.3f} R {v['recall']:.3f} F1 {v['f1']:.3f}")
    print(f"test: image AUROC {t['image_auroc']:.4f}  pixel AUROC {t['pixel_auroc']:.4f}  AUPRO {t['aupro']:.4f}")
    print(f"      P {t['precision']:.3f} R {t['recall']:.3f} F1 {t['f1']:.3f}  (TP {t['tp']} FP {t['fp']} FN {t['fn']} TN {t['tn']})")
    print(f"추론 {result['infer_ms_per_image']} ms/이미지, GPU 최대 {result['peak_gpu_gib']} GiB → {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
