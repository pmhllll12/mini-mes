"""데이터 준비 스크립트 테스트 - 원본 데이터 없이, 같은 폴더 구조의 작은 가짜 데이터로 검사"""
import csv
import sys
from collections import Counter
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import prepare_mvtec  # noqa: E402
import prepare_neu  # noqa: E402
from common import stratified_split  # noqa: E402


def _img(path: Path, size=(32, 32)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("L", size).save(path)


def _read(path: Path):
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


# ---------- stratified_split ----------

def test_split_is_deterministic_and_stratified():
    keys = [f"k{i}" for i in range(100)]
    strata = ["a"] * 60 + ["b"] * 40
    r1 = stratified_split(keys, strata, {"train": 0.7, "val": 0.15, "test": 0.15})
    r2 = stratified_split(list(reversed(keys)), list(reversed(strata)), {"train": 0.7, "val": 0.15, "test": 0.15})
    assert r1 == r2  # 입력 순서와 무관
    c = Counter((s, r1[k]) for k, s in zip(keys, strata))
    assert c[("a", "train")] == 42 and c[("a", "val")] == 9 and c[("a", "test")] == 9
    assert c[("b", "train")] == 28 and c[("b", "val")] == 6 and c[("b", "test")] == 6


def test_split_small_stratum_gets_every_split():
    r = stratified_split(["x", "y", "z"], ["s"] * 3, {"train": 0.7, "val": 0.15, "test": 0.15})
    assert sorted(r.values()) == ["test", "train", "val"]


def test_split_seed_changes_assignment():
    keys = [f"k{i}" for i in range(50)]
    a = stratified_split(keys, ["s"] * 50, {"val": 0.5, "test": 0.5}, seed=1)
    b = stratified_split(keys, ["s"] * 50, {"val": 0.5, "test": 0.5}, seed=2)
    assert a != b


def test_split_rejects_bad_input():
    with pytest.raises(ValueError):
        stratified_split(["a", "a"], ["s", "s"], {"x": 1.0})
    with pytest.raises(ValueError):
        stratified_split(["a"], ["s"], {"x": 0.5, "y": 0.4})


# ---------- MVTec ----------

def _fake_mvtec(root: Path):
    cat = root / "metal_nut"
    for i in range(6):
        _img(cat / "train" / "good" / f"{i:03d}.png")
    for i in range(4):
        _img(cat / "test" / "good" / f"{i:03d}.png")
    for t in ("bent", "scratch"):
        for i in range(4):
            _img(cat / "test" / t / f"{i:03d}.png")
            if not (t == "scratch" and i == 3):  # 마스크 하나 누락
                _img(cat / "ground_truth" / t / f"{i:03d}_mask.png")


def test_mvtec_manifest(tmp_path, capsys):
    root = tmp_path / "mvtec_ad"
    _fake_mvtec(root)
    out = tmp_path / "splits"
    assert prepare_mvtec.main(["--root", str(root), "--categories", "metal_nut", "--out-dir", str(out)]) == 0
    rows = _read(out / "mvtec_metal_nut.csv")
    assert len(rows) == 6 + 4 + 8

    train = [r for r in rows if r["split"] == "train"]
    assert len(train) == 6 and all(r["label"] == "0" and r["defect_type"] == "good" for r in train)
    # 학습에 불량이 섞이지 않음 + 평가 이미지는 학습에 안 들어감
    assert not any(r["path"].startswith("metal_nut/test/") for r in train)

    for t in ("good", "bent", "scratch"):
        c = Counter(r["split"] for r in rows if r["defect_type"] == t)
        assert c["val"] == 2 and c["test"] == 2

    bent = [r for r in rows if r["defect_type"] == "bent"]
    assert all(r["label"] == "1" and r["mask_path"].endswith("_mask.png") for r in bent)
    assert sum(1 for r in rows if r["defect_type"] == "scratch" and not r["mask_path"]) == 1
    assert "마스크 없는 불량 이미지 1장" in capsys.readouterr().err
    assert all("\\" not in r["path"] for r in rows)


def test_mvtec_missing_category(tmp_path):
    with pytest.raises(FileNotFoundError):
        prepare_mvtec.build_rows(tmp_path, "screw")


# ---------- NEU-DET ----------

def _voc(path: Path, filename: str, objects, size=(200, 200)):
    path.parent.mkdir(parents=True, exist_ok=True)
    objs = "".join(
        f"<object><name>{n}</name><bndbox><xmin>{a}</xmin><ymin>{b}</ymin><xmax>{c}</xmax><ymax>{d}</ymax></bndbox></object>"
        for n, a, b, c, d in objects)
    path.write_text(f"<annotation><filename>{filename}</filename><size><width>{size[0]}</width>"
                    f"<height>{size[1]}</height><depth>1</depth></size>{objs}</annotation>", encoding="utf-8")


def _fake_neu(root: Path):
    # Kaggle 배포본 구조 흉내: train/annotations/*.xml, train/images/<class>/*.jpg
    for cls in prepare_neu.CLASSES:
        for i in range(1, 8):
            stem = f"{cls}_{i}"
            _img(root / "train" / "images" / cls / f"{stem}.jpg", (200, 200))
            name = "rolled_in_scale" if cls == "rolled-in_scale" and i == 1 else cls  # 다른 표기
            _voc(root / "train" / "annotations" / f"{stem}.xml", f"{stem}.jpg",
                 [(name, 10, 20, 110, 220)])  # ymax가 이미지 밖 → 잘림


def test_neu_conversion(tmp_path):
    root = tmp_path / "neu_det"
    _fake_neu(root)
    # 이상 케이스: 이미지 없는 xml, 알 수 없는 클래스만 있는 xml, xml 없는 이미지
    _voc(root / "train" / "annotations" / "ghost_1.xml", "ghost_1.jpg", [("crazing", 1, 1, 50, 50)])
    _img(root / "train" / "images" / "crazing" / "weird_1.jpg", (200, 200))
    _voc(root / "train" / "annotations" / "weird_1.xml", "weird_1.jpg", [("dent", 1, 1, 50, 50)])
    _img(root / "train" / "images" / "crazing" / "nolabel_1.jpg", (200, 200))

    out, manifest = tmp_path / "out", tmp_path / "splits" / "neu_det.csv"
    assert prepare_neu.main(["--root", str(root), "--out", str(out), "--manifest", str(manifest)]) == 0

    rows = _read(manifest)
    assert len(rows) == 6 * 7
    for cls in prepare_neu.CLASSES:
        c = Counter(r["split"] for r in rows if r["main_class"] == cls)
        assert c["train"] == 5 and c["val"] == 1 and c["test"] == 1

    for r in rows:
        stem = Path(r["image"]).stem
        assert (out / "images" / r["split"] / f"{stem}.jpg").is_file()
        line = (out / "labels" / r["split"] / f"{stem}.txt").read_text().split()
        cls_id, cx, cy, bw, bh = int(line[0]), *map(float, line[1:])
        assert prepare_neu.CLASSES[cls_id] == r["main_class"]
        assert (cx, cy, bw, bh) == pytest.approx((0.3, 0.55, 0.5, 0.9))  # y는 200에서 잘림

    yaml = (out / "data.yaml").read_text(encoding="utf-8")
    assert "test: images/test" in yaml and "5: scratches" in yaml


def test_neu_stats(tmp_path):
    root = tmp_path / "neu_det"
    _fake_neu(root)
    _voc(root / "a" / "ghost_1.xml", "ghost_1.jpg", [("crazing", 1, 1, 50, 50)])
    _img(root / "b" / "nolabel_1.jpg")
    _img(root / "b" / "zero_1.jpg")
    _voc(root / "a" / "zero_1.xml", "zero_1.jpg", [("crazing", 5, 5, 5, 40)])
    items, stats = prepare_neu.collect(root)
    assert len(items) == 42
    assert stats["xml_without_image"] == 1
    assert stats["degenerate_box"] == 1 and stats["image_without_valid_box"] == 1
    assert stats["image_without_xml"] == 1


def test_to_yolo_and_class_alias():
    assert prepare_neu.to_yolo((0, 0, 100, 50), 200, 100) == pytest.approx((0.25, 0.25, 0.5, 0.5))
    assert prepare_neu.to_yolo((50, 50, 50, 80), 200, 200) is None
    assert prepare_neu.normalize_class("Rolled-in_Scale") == "rolled-in_scale"
    assert prepare_neu.normalize_class("pitted surface") == "pitted_surface"
    assert prepare_neu.normalize_class("dent") is None
