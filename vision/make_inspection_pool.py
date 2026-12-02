"""
시뮬레이터 검사 이미지 풀 만들기 (10주차, simulator/simulate.py --inspection-images)

분할 매니페스트(vision/splits/*.csv)에서 test 분할 이미지만 복사한다. 학습(train)·threshold 결정(val)에 쓴 이미지는 넣지 않는다.
    <out>/metal_nut/<defect_type>/<file>       MVTec AD (good 포함)
    <out>/screw/<defect_type>/<file>
    <out>/steel_surface/<class>/<file>         NEU-DET (모든 이미지에 불량이 있음 - 정상 이미지 없음)
하위 폴더 이름이 정답이라 시뮬레이터가 보낸 source 경로로 판정 결과를 사후 채점할 수 있다.

사용:
    .venv-vision/Scripts/python.exe vision/make_inspection_pool.py
"""
import argparse
import csv
import shutil
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent


def copy_split(manifest: Path, src_root: Path, dst: Path, path_col: str, class_col: str, split: str) -> Counter:
    counts = Counter()
    with manifest.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["split"] != split:
                continue
            src = src_root / row[path_col]
            out = dst / row[class_col] / src.name
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out)
            counts[row[class_col]] += 1
    return counts


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mvtec-root", type=Path, default=PROJECT / "data" / "raw" / "mvtec_ad")
    ap.add_argument("--neu-root", type=Path, default=PROJECT / "data" / "raw" / "neu_det")
    ap.add_argument("--categories", nargs="+", default=["metal_nut", "screw"])
    ap.add_argument("--out", type=Path, default=HERE / "data" / "inspection_pool")
    ap.add_argument("--split", default="test", choices=["test", "val"],
                    help="기본 test (val은 threshold를 정한 데이터라 시연 채점에는 test 권장)")
    args = ap.parse_args(argv)

    if args.out.exists():
        shutil.rmtree(args.out)
    jobs = [(c, HERE / "splits" / f"mvtec_{c}.csv", args.mvtec_root, "path", "defect_type") for c in args.categories]
    jobs.append(("steel_surface", HERE / "splits" / "neu_det.csv", args.neu_root, "image", "main_class"))
    for pt, manifest, root, path_col, class_col in jobs:
        if not manifest.is_file():
            print(f"건너뜀 {pt}: {manifest} 없음", file=sys.stderr)
            continue
        counts = copy_split(manifest, root, args.out / pt, path_col, class_col, args.split)
        print(f"{pt:14} {sum(counts.values()):4}장  " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    print(f"→ {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
