"""
학습한 모델 → vision-worker용 ONNX 묶음 (CPU 추론, 서버 ARM에서 PyTorch 없이 실행)

출력 (워커 MODEL_DIR 구조와 같음, 기본 vision/export/ - gitignore):
    <out>/<product_type>/model.onnx
    <out>/<product_type>/model.json   kind·model_version·threshold·전처리·클래스 이름·학습 지표 요약

변환 후 같은 입력으로 PyTorch와 ONNX Runtime 출력을 비교해 허용 오차를 넘으면 실패한다 (조용히 틀린 모델 배포 방지)
threshold는 학습 때 val로 정한 값을 그대로 옮긴다 (여기서 다시 정하지 않음)

사용:
    # PatchCore (train_anomaly.py 결과): product_type 기본값 = 카테고리 이름
    .venv-vision/Scripts/python.exe vision/export_onnx.py patchcore vision/models/metal_nut_wide_resnet50_2
    # YOLO (train_yolo.py 결과): product_type 기본 steel_surface, 판정 신뢰도 기준 --conf (기본 0.25)
    .venv-vision/Scripts/python.exe vision/export_onnx.py yolo vision/models/neu_yolo11n_e100_640
"""
import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
DEFAULT_OUT = HERE / "export"


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:10]


def _write_meta(out_dir: Path, meta: dict) -> None:
    (out_dir / "model.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def export_patchcore(model_dir: Path, out_root: Path, product_type: str = None, opset: int = 18) -> Path:
    import torch
    sys.path.insert(0, str(HERE))
    from train_anomaly import Config, build_model

    saved = torch.load(model_dir / "model.pt", map_location="cpu", weights_only=False)
    if saved.get("format") != "mini-mes-patchcore-v1":
        raise ValueError(f"알 수 없는 모델 형식: {saved.get('format')}")
    cfg = Config(**saved["config"])
    product_type = product_type or cfg.category
    # 가중치는 timm 사전학습 그대로(학습하지 않음) → 다시 불러오고 메모리 뱅크만 넣는다
    model = build_model(cfg, torch.device("cpu"), pre_trained=True).eval()
    model.memory_bank = saved["memory_bank"].float()

    class Wrapper(torch.nn.Module):
        def __init__(self, m):
            super().__init__()
            self.m = m

        def forward(self, x):
            out = self.m(x)
            return out.pred_score.reshape(-1), out.anomaly_map

    wrapper = Wrapper(model).eval()
    size = cfg.image_size
    out_dir = out_root / product_type
    out_dir.mkdir(parents=True, exist_ok=True)
    onnx_path = out_dir / "model.onnx"
    sample = torch.randn(1, 3, size, size)
    torch.onnx.export(wrapper, (sample,), str(onnx_path), input_names=["image"],
                      output_names=["pred_score", "anomaly_map"], opset_version=opset, dynamo=True,
                      external_data=False)

    # 검증: 실제 분포에 가까운 입력(정규화된 무작위 + 평균 근처)으로 PyTorch vs ONNX Runtime
    import onnxruntime as ort
    sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    rng = np.random.default_rng(0)
    max_rel = 0.0
    for _ in range(3):
        x = rng.normal(0, 1, (1, 3, size, size)).astype(np.float32)
        with torch.no_grad():
            ts, tm = wrapper(torch.from_numpy(x))
        os_, om = sess.run(None, {"image": x})
        rel_s = abs(float(os_[0]) - float(ts[0])) / max(abs(float(ts[0])), 1e-6)
        rel_m = float(np.abs(om - tm.numpy()).max()) / max(float(np.abs(tm.numpy()).max()), 1e-6)
        max_rel = max(max_rel, rel_s, rel_m)
    if max_rel > 1e-3:
        raise RuntimeError(f"ONNX 출력이 PyTorch와 다릅니다 (최대 상대 오차 {max_rel:.2e})")

    metrics = json.loads((model_dir / "metrics.json").read_text(encoding="utf-8"))
    version = f"patchcore-{cfg.backbone}-{cfg.category}-{_digest(onnx_path)}"
    _write_meta(out_dir, {
        "kind": "patchcore",
        "product_type": product_type,
        "model_version": version,
        "threshold": float(saved["threshold"]),
        "image_size": size,
        "normalize": saved["normalize"],
        "config": saved["config"],
        "train_metrics": {"val": metrics.get("val"), "test": metrics.get("test")},
        "onnx_check_max_rel_err": max_rel,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    })
    return out_dir


def export_yolo(model_dir: Path, out_root: Path, product_type: str = "steel_surface", conf: float = 0.25,
                imgsz: int = None) -> Path:
    from ultralytics import YOLO
    metrics = json.loads((model_dir / "metrics.json").read_text(encoding="utf-8"))
    imgsz = imgsz or int(metrics["args"]["imgsz"])
    model = YOLO(str(model_dir / "best.pt"))
    names = {int(k): v for k, v in model.names.items()}
    # nms=True: 출력이 (1, max_det, 6) [x1, y1, x2, y2, conf, class] (입력 크기 기준 좌표) → 워커가 NMS 구현 불필요
    exported = Path(model.export(format="onnx", imgsz=imgsz, nms=True, simplify=False, opset=17, verbose=False))
    out_dir = out_root / product_type
    out_dir.mkdir(parents=True, exist_ok=True)
    onnx_path = out_dir / "model.onnx"
    shutil.move(str(exported), onnx_path)

    import onnxruntime as ort
    sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    shape = sess.get_outputs()[0].shape
    if len(shape) != 3 or shape[-1] != 6:
        raise RuntimeError(f"예상과 다른 YOLO 출력 형태 {shape} (nms=True 내보내기 확인)")

    version = f"yolo-{metrics['name']}-{_digest(onnx_path)}"
    _write_meta(out_dir, {
        "kind": "yolo",
        "product_type": product_type,
        "model_version": version,
        "threshold": conf,              # 이 신뢰도 이상 검출이 하나라도 있으면 불량
        "image_size": imgsz,
        "class_names": [names[i] for i in sorted(names)],
        "train_metrics": {"val": metrics.get("val"), "test": metrics.get("test")},
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    })
    return out_dir


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("kind", choices=["patchcore", "yolo"])
    ap.add_argument("model_dir", type=Path)
    ap.add_argument("--product-type")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--conf", type=float, default=0.25, help="yolo: 불량 판정 신뢰도 기준")
    args = ap.parse_args(argv)
    if args.kind == "patchcore":
        out = export_patchcore(args.model_dir, args.out, args.product_type)
    else:
        out = export_yolo(args.model_dir, args.out, args.product_type or "steel_surface", args.conf)
    meta = json.loads((out / "model.json").read_text(encoding="utf-8"))
    print(f"{meta['model_version']} → {out} (threshold {meta['threshold']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
