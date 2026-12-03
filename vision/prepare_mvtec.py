"""
MVTec AD 카테고리별 분할 매니페스트 생성 (8주차 이상탐지)

입력 (원본 압축을 푼 그대로): <root>/<category>/
    train/good/*.png                       정상 (학습용, 전부 train)
    test/<good|불량유형>/*.png             평가용
    ground_truth/<불량유형>/<stem>_mask.png 불량 픽셀 마스크 (good에는 없음)

출력: vision/splits/mvtec_<category>.csv  (path, label, defect_type, mask_path, split)
    - train: train/good 전부 (정상만 학습 - CLAUDE.md 이상탐지 규칙)
    - MVTec test를 불량 유형(good 포함)별 층화로 val/test 50:50 분할 (시드 42)
      val = threshold 결정용, test = 최종 평가용. threshold를 test로 정하지 않는다
    - 경로는 <root> 기준 상대 경로 (/ 구분자)

사용:
    .venv-vision/Scripts/python.exe vision/prepare_mvtec.py --root data/raw/mvtec_ad --categories metal_nut screw
"""
import argparse
import sys
from pathlib import Path
from typing import List

from common import SEED, stratified_split, summarize, write_manifest

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp"}
FIELDS = ["path", "label", "defect_type", "mask_path", "split"]
DEFAULT_OUT = Path(__file__).resolve().parent / "splits"


def _images(d: Path) -> List[Path]:
    return sorted(p for p in d.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS)


def build_rows(root: Path, category: str, val_ratio: float = 0.5, seed: int = SEED) -> List[dict]:
    cat_dir = root / category
    train_good = cat_dir / "train" / "good"
    test_dir = cat_dir / "test"
    gt_dir = cat_dir / "ground_truth"
    for d in (train_good, test_dir):
        if not d.is_dir():
            raise FileNotFoundError(f"폴더가 없습니다: {d} (MVTec AD 압축을 {root}/ 아래에 그대로 풀었는지 확인)")

    rel = lambda p: p.relative_to(root).as_posix()  # noqa: E731
    rows: List[dict] = []
    for p in _images(train_good):
        rows.append({"path": rel(p), "label": 0, "defect_type": "good", "mask_path": "", "split": "train"})

    test_rows: List[dict] = []
    missing_masks: List[str] = []
    for type_dir in sorted(d for d in test_dir.iterdir() if d.is_dir()):
        defect_type = type_dir.name
        for p in _images(type_dir):
            mask = ""
            if defect_type != "good":
                m = gt_dir / defect_type / f"{p.stem}_mask.png"
                if m.is_file():
                    mask = rel(m)
                else:
                    missing_masks.append(rel(p))
            test_rows.append({"path": rel(p), "label": int(defect_type != "good"),
                              "defect_type": defect_type, "mask_path": mask})
    if not test_rows:
        raise ValueError(f"{test_dir}에 평가 이미지가 없습니다")
    if missing_masks:
        print(f"[경고] {category}: 마스크 없는 불량 이미지 {len(missing_masks)}장 (픽셀 지표에서 제외됨). "
              f"예: {missing_masks[:3]}", file=sys.stderr)

    assign = stratified_split([r["path"] for r in test_rows], [r["defect_type"] for r in test_rows],
                              {"val": val_ratio, "test": 1 - val_ratio}, seed=seed)
    for r in test_rows:
        r["split"] = assign[r["path"]]
    return rows + test_rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=Path("data/raw/mvtec_ad"))
    ap.add_argument("--categories", nargs="+", default=["metal_nut", "screw"])
    ap.add_argument("--val-ratio", type=float, default=0.5)
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)

    for cat in args.categories:
        rows = build_rows(args.root, cat, args.val_ratio, args.seed)
        out = args.out_dir / f"mvtec_{cat}.csv"
        write_manifest(out, rows, FIELDS)
        print(f"== {cat} → {out}")
        print(summarize(rows, "defect_type"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
