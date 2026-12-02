"""
NEU-DET(강판 표면 불량 6종, VOC XML 박스) → YOLO 데이터셋 변환 (9주차 불량 유형 탐지)

입력: <root> 아래 어디든 *.xml(VOC)과 같은 이름의 이미지(.jpg/.bmp/.png). 배포본마다 폴더 구조가 달라
      (ANNOTATIONS/·IMAGES/ 또는 train/annotations·train/images/<class>/ 등) 재귀 검색으로 짝을 찾는다.
      배포본 자체의 train/validation 구분은 쓰지 않고 전체를 다시 나눈다 (test 세트를 따로 두기 위해).

출력:
    vision/splits/neu_det.csv              분할 매니페스트 (커밋, 이미지 없음)
    <out>/images/{train,val,test}/*        이미지 복사 (out 기본 vision/data/neu_det - gitignore)
    <out>/labels/{train,val,test}/*.txt    YOLO 라벨 (class cx cy w h, 0~1 정규화)
    <out>/data.yaml                        ultralytics 데이터 설정

분할: 이미지의 대표 클래스(박스가 가장 많은 클래스, NEU-DET는 사실상 이미지당 1종) 기준 층화 70/15/15, 시드 42

사용:
    .venv-vision/Scripts/python.exe vision/prepare_neu.py --root data/raw/neu_det
"""
import argparse
import shutil
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from common import SEED, stratified_split, summarize, write_manifest

CLASSES = ["crazing", "inclusion", "patches", "pitted_surface", "rolled-in_scale", "scratches"]
IMAGE_EXTS = (".jpg", ".jpeg", ".bmp", ".png")
FIELDS = ["image", "annotation", "main_class", "num_boxes", "split"]
HERE = Path(__file__).resolve().parent

_ALIASES = {c.replace("-", "_").lower(): c for c in CLASSES}


def normalize_class(name: str) -> Optional[str]:
    """배포본마다 다른 표기(rolled-in_scale / rolled_in_scale / Crazing ...)를 표준 이름으로"""
    key = name.strip().lower().replace("-", "_").replace(" ", "_")
    return _ALIASES.get(key)


def parse_voc(xml_path: Path) -> Tuple[Optional[str], Optional[Tuple[int, int]], List[Tuple[str, float, float, float, float]]]:
    """반환: (filename 태그, (w, h) 또는 None, [(class, xmin, ymin, xmax, ymax)])"""
    root = ET.parse(xml_path).getroot()
    fname = root.findtext("filename")
    size = None
    s = root.find("size")
    if s is not None:
        try:
            w, h = int(float(s.findtext("width"))), int(float(s.findtext("height")))
            if w > 0 and h > 0:
                size = (w, h)
        except (TypeError, ValueError):
            pass
    boxes = []
    for obj in root.iter("object"):
        bb = obj.find("bndbox")
        if bb is None:
            continue
        coords = [float(bb.findtext(k)) for k in ("xmin", "ymin", "xmax", "ymax")]
        boxes.append((obj.findtext("name") or "", *coords))
    return (fname.strip() if fname else None), size, boxes


def to_yolo(box: Tuple[float, float, float, float], w: int, h: int) -> Optional[Tuple[float, float, float, float]]:
    """VOC(픽셀, 1부터일 수 있음) → YOLO(cx, cy, bw, bh 정규화). 이미지 밖은 잘라내고, 넓이 0이면 None"""
    x1, y1, x2, y2 = box
    x1, x2 = sorted((min(max(x1, 0.0), w), min(max(x2, 0.0), w)))
    y1, y2 = sorted((min(max(y1, 0.0), h), min(max(y2, 0.0), h)))
    if x2 - x1 < 1 or y2 - y1 < 1:
        return None
    return ((x1 + x2) / 2 / w, (y1 + y2) / 2 / h, (x2 - x1) / w, (y2 - y1) / h)


def _image_size(path: Path) -> Tuple[int, int]:
    from PIL import Image
    with Image.open(path) as im:
        return im.size


def collect(root: Path) -> Tuple[List[dict], Dict[str, int]]:
    """XML-이미지 짝을 찾아 항목 목록과 경고 집계를 돌려준다"""
    images: Dict[str, Path] = {}
    dup_images = 0
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
            if p.stem in images:
                dup_images += 1
                continue
            images[p.stem] = p

    stats = Counter()
    stats["duplicate_image_stem"] = dup_images
    items: List[dict] = []
    seen = set()
    for xml in sorted(root.rglob("*.xml")):
        fname, size, raw_boxes = parse_voc(xml)
        stem = Path(fname).stem if fname else xml.stem
        img = images.get(stem) or images.get(xml.stem)
        if img is None:
            stats["xml_without_image"] += 1
            continue
        if img.stem in seen:
            stats["duplicate_xml"] += 1
            continue
        seen.add(img.stem)
        actual = _image_size(img)
        if size is not None and size != actual:
            stats["xml_size_mismatch(실제 크기 사용)"] += 1
        w, h = actual
        boxes = []
        for name, *coords in raw_boxes:
            cls = normalize_class(name)
            if cls is None:
                stats[f"unknown_class:{name}"] += 1
                continue
            yb = to_yolo(tuple(coords), w, h)
            if yb is None:
                stats["degenerate_box"] += 1
                continue
            boxes.append((CLASSES.index(cls), *yb))
        if not boxes:
            stats["image_without_valid_box"] += 1
            continue
        main_cls = CLASSES[Counter(b[0] for b in boxes).most_common(1)[0][0]]
        items.append({"image_path": img, "xml_path": xml, "boxes": boxes, "main_class": main_cls})
    stats["image_without_xml"] = len(set(images) - seen)
    return items, {k: v for k, v in stats.items() if v}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=Path("data/raw/neu_det"))
    ap.add_argument("--out", type=Path, default=HERE / "data" / "neu_det")
    ap.add_argument("--manifest", type=Path, default=HERE / "splits" / "neu_det.csv")
    ap.add_argument("--seed", type=int, default=SEED)
    args = ap.parse_args(argv)

    if not args.root.is_dir():
        print(f"폴더가 없습니다: {args.root}", file=sys.stderr)
        return 1
    items, stats = collect(args.root)
    if not items:
        print(f"{args.root}에서 XML-이미지 짝을 찾지 못했습니다. 경고: {stats}", file=sys.stderr)
        return 1

    keys = [i["image_path"].relative_to(args.root).as_posix() for i in items]
    assign = stratified_split(keys, [i["main_class"] for i in items],
                              {"train": 0.70, "val": 0.15, "test": 0.15}, seed=args.seed)

    if args.out.exists():
        shutil.rmtree(args.out)  # 이전 변환 결과(생성물)만 지움 - 원본은 --root
    rows = []
    for key, it in zip(keys, items):
        split = assign[key]
        img_dst = args.out / "images" / split / it["image_path"].name
        lbl_dst = args.out / "labels" / split / f"{it['image_path'].stem}.txt"
        img_dst.parent.mkdir(parents=True, exist_ok=True)
        lbl_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(it["image_path"], img_dst)
        lbl_dst.write_text("".join(f"{c} {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}\n"
                                   for c, cx, cy, bw, bh in it["boxes"]), encoding="utf-8")
        rows.append({"image": key, "annotation": it["xml_path"].relative_to(args.root).as_posix(),
                     "main_class": it["main_class"], "num_boxes": len(it["boxes"]), "split": split})

    (args.out / "data.yaml").write_text(
        f"path: {args.out.resolve().as_posix()}\ntrain: images/train\nval: images/val\ntest: images/test\n"
        "names:\n" + "".join(f"  {i}: {c}\n" for i, c in enumerate(CLASSES)), encoding="utf-8")
    write_manifest(args.manifest, rows, FIELDS)

    print(f"변환 완료: {len(rows)}장, 박스 {sum(r['num_boxes'] for r in rows)}개 → {args.out}")
    print(summarize(rows, "main_class"))
    if stats:
        print("경고 집계:", stats)
    return 0


if __name__ == "__main__":
    sys.exit(main())
