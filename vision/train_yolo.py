"""
YOLO 불량 유형 탐지 학습 + test 평가 (9주차, NEU-DET 6종)

prepare_neu.py가 만든 데이터(vision/data/neu_det/data.yaml, train/val/test)를 쓴다.
    train → 학습 (COCO 사전학습 가중치에서 미세조정)
    val   → ultralytics가 epoch마다 평가해 best.pt를 고름 (조기 종료 기준도 val)
    test  → best.pt로 한 번만 평가한 최종 지표. test 결과를 보고 설정을 바꾸지 않는다 (비교는 val 지표로)

출력:
    vision/runs/yolo/<name>/          ultralytics 학습 산출물 (weights/best.pt, results.csv, 그래프) - gitignore
    vision/runs/yolo/<name>-test/     test 평가 그래프 (혼동 행렬, PR 곡선)
    vision/models/neu_<name>/         best.pt 복사본 + metrics.json - gitignore
MLflow(--no-mlflow로 끔): 실험 "yolo-neu_det", epoch별 val 지표(results.csv) + test 지표

ultralytics 사용자 설정의 sync(사용 통계 전송)와 내장 MLflow 콜백은 끈다 (외부 전송 방지, 기록은 여기서 직접)

사용:
    .venv-vision/Scripts/python.exe vision/train_yolo.py --model yolo11n.pt --epochs 100
    .venv-vision/Scripts/python.exe vision/train_yolo.py --model yolo11s.pt --epochs 100 --batch 8
"""
import argparse
import csv
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Dict, List

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
DEFAULT_DATA = HERE / "data" / "neu_det" / "data.yaml"


def disable_ultralytics_extras() -> None:
    from ultralytics.utils import SETTINGS
    if SETTINGS.get("sync") or SETTINGS.get("mlflow"):
        SETTINGS.update(sync=False, mlflow=False)


def per_class(metrics, names: Dict[int, str]) -> Dict[str, Dict[str, float]]:
    """클래스별 AP50·AP50-95·P·R (test에 없는 클래스는 빠짐)"""
    box = metrics.box
    out = {}
    for i, c in enumerate(box.ap_class_index):
        p, r, ap50, ap = box.class_result(i)
        out[names[int(c)]] = {"precision": float(p), "recall": float(r), "ap50": float(ap50), "ap50_95": float(ap)}
    return out


def summarize(metrics) -> Dict[str, float]:
    box = metrics.box
    return {"precision": float(box.mp), "recall": float(box.mr),
            "map50": float(box.map50), "map50_95": float(box.map)}


def read_results_csv(path: Path) -> List[Dict[str, float]]:
    """ultralytics results.csv (epoch별 손실·val 지표). 열 이름 앞뒤 공백 제거"""
    if not path.is_file():
        return []
    with path.open(encoding="utf-8") as f:
        rows = []
        for r in csv.DictReader(f):
            row = {}
            for k, v in r.items():
                try:
                    row[k.strip()] = float(v)
                except (TypeError, ValueError):
                    pass
            rows.append(row)
        return rows


def log_mlflow(result: dict, epochs: List[Dict[str, float]], out_dir: Path, tracking_dir: Path) -> None:
    import mlflow
    tracking_dir.mkdir(parents=True, exist_ok=True)
    mlflow.set_tracking_uri(f"sqlite:///{(tracking_dir / 'mlflow.db').as_posix()}")
    mlflow.set_experiment("yolo-neu_det")
    clean = lambda k: k.replace("(", "").replace(")", "").replace("/", "_").replace(":", "_")  # noqa: E731
    with mlflow.start_run(run_name=result["name"]):
        mlflow.log_params(result["args"])
        for row in epochs:
            step = int(row.get("epoch", 0))
            mlflow.log_metrics({clean(k): v for k, v in row.items() if k != "epoch"}, step=step)
        for split in ("val", "test"):
            mlflow.log_metrics({f"{split}_{k}": v for k, v in result[split].items()})
        for cls, m in result["test_per_class"].items():
            mlflow.log_metric(f"test_ap50_{cls}", m["ap50"])
        mlflow.log_metric("infer_ms_per_image", result["infer_ms_per_image"])
        mlflow.log_artifact(str(out_dir / "metrics.json"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, default=DEFAULT_DATA)
    ap.add_argument("--model", default="yolo11n.pt", help="사전학습 가중치 (처음 실행 시 다운로드)")
    ap.add_argument("--epochs", type=int, default=100)
    ap.add_argument("--patience", type=int, default=30, help="val 지표가 이 epoch 동안 안 좋아지면 조기 종료")
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--device", default="0")
    ap.add_argument("--name", help="기본 <모델이름>_e<epochs>_<imgsz>")
    ap.add_argument("--no-mlflow", action="store_true")
    ap.add_argument("--mlflow-dir", type=Path, default=PROJECT / "mlruns")
    args = ap.parse_args(argv)

    if not args.data.is_file():
        print(f"{args.data}가 없습니다. 먼저 vision/prepare_neu.py를 실행하세요", file=sys.stderr)
        return 1
    disable_ultralytics_extras()
    from ultralytics import YOLO

    name = args.name or f"{Path(args.model).stem}_e{args.epochs}_{args.imgsz}"
    project = HERE / "runs" / "yolo"
    # 사전학습 가중치는 vision/models/pretrained/ 에 받아 둔다 (작업 폴더에 흩어지지 않게)
    weights = Path(args.model)
    if not weights.is_file() and weights.suffix == ".pt" and len(weights.parts) == 1:
        cache = HERE / "models" / "pretrained" / weights.name
        cache.parent.mkdir(parents=True, exist_ok=True)
        if not cache.is_file():
            from ultralytics.utils.downloads import attempt_download_asset
            shutil.move(attempt_download_asset(weights.name), cache)
        weights = cache

    train_args = dict(data=str(args.data), epochs=args.epochs, patience=args.patience, imgsz=args.imgsz,
                      batch=args.batch, workers=args.workers, seed=args.seed, deterministic=True,
                      device=args.device, project=str(project), name=name, exist_ok=True, plots=True,
                      verbose=False)
    t0 = time.time()
    model = YOLO(str(weights))
    model.train(**train_args)
    train_sec = time.time() - t0
    best = Path(model.trainer.best)
    run_dir = best.parent.parent

    best_model = YOLO(str(best))
    common = dict(data=str(args.data), imgsz=args.imgsz, batch=args.batch, device=args.device,
                  project=str(project), exist_ok=True, plots=True, verbose=False)
    val_m = best_model.val(split="val", name=f"{name}-val", **common)
    test_m = best_model.val(split="test", name=f"{name}-test", **common)
    names = {int(k): v for k, v in test_m.names.items()}

    epochs = read_results_csv(run_dir / "results.csv")
    result = {
        "name": name,
        "args": {k: str(v) for k, v in {**train_args, "model": args.model}.items()
                 if k not in ("project", "exist_ok", "verbose", "plots")},
        "epochs_run": len(epochs),
        "best_epoch": int(max(epochs, key=lambda r: 0.1 * r.get("metrics/mAP50(B)", 0)
                              + 0.9 * r.get("metrics/mAP50-95(B)", 0))["epoch"]) if epochs else None,
        "val": summarize(val_m),
        "test": summarize(test_m),
        "test_per_class": per_class(test_m, names),
        "infer_ms_per_image": round(float(test_m.speed["inference"]), 2),
        "train_sec": round(train_sec, 1),
        "run_dir": str(run_dir),
    }
    out_dir = HERE / "models" / f"neu_{name}"
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(best, out_dir / "best.pt")
    (out_dir / "metrics.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if not args.no_mlflow:
        log_mlflow(result, epochs, out_dir, args.mlflow_dir)

    v, t = result["val"], result["test"]
    print(f"\n== {name}: {result['epochs_run']} epoch (best {result['best_epoch']}), 학습 {result['train_sec']}s")
    print(f"val : mAP50 {v['map50']:.4f}  mAP50-95 {v['map50_95']:.4f}  P {v['precision']:.3f}  R {v['recall']:.3f}")
    print(f"test: mAP50 {t['map50']:.4f}  mAP50-95 {t['map50_95']:.4f}  P {t['precision']:.3f}  R {t['recall']:.3f}")
    for cls, m in result["test_per_class"].items():
        print(f"  {cls:<16} AP50 {m['ap50']:.3f}  AP50-95 {m['ap50_95']:.3f}")
    print(f"추론 {result['infer_ms_per_image']} ms/이미지 → {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
