"""전처리·후처리·모델 목록 (ONNX 모델 없이 실행)"""
import json

import numpy as np
import pytest
from PIL import Image

import inspectors as I


def test_preprocess_patchcore_matches_training_normalization():
    img = Image.new("RGB", (10, 20), (255, 0, 128))
    x = I.preprocess_patchcore(img, 8, (0.5, 0.5, 0.5), (0.25, 0.25, 0.25))
    assert x.shape == (1, 3, 8, 8) and x.dtype == np.float32
    assert x[0, 0, 0, 0] == pytest.approx((1.0 - 0.5) / 0.25)
    assert x[0, 1, 0, 0] == pytest.approx((0.0 - 0.5) / 0.25)
    assert x[0, 2, 0, 0] == pytest.approx((128 / 255 - 0.5) / 0.25, abs=1e-6)


def test_preprocess_converts_grayscale():
    x = I.preprocess_patchcore(Image.new("L", (4, 4), 255), 4, (0, 0, 0), (1, 1, 1))
    assert x.shape == (1, 3, 4, 4) and np.allclose(x, 1.0)


def test_anomaly_box_scales_to_original():
    amap = np.zeros((10, 10), np.float32)
    amap[2:4, 5:8] = 5.0
    assert I.anomaly_box(amap, 3.0, 100, 50) == pytest.approx([50.0, 10.0, 80.0, 20.0])
    assert I.anomaly_box(amap, 6.0, 100, 50) is None


def test_letterbox_wide_image():
    img = Image.new("RGB", (200, 100), (255, 255, 255))
    x, r, (px, py) = I.letterbox(img, 64)
    assert x.shape == (1, 3, 64, 64)
    assert r == pytest.approx(0.32) and (px, py) == (0, 16)
    assert x[0, 0, 0, 0] == pytest.approx(114 / 255)      # 위쪽 패딩
    assert x[0, 0, 32, 32] == pytest.approx(1.0)          # 이미지 영역


def test_decode_yolo_maps_back_and_filters():
    # 입력 64, 원본 200x100 → r=0.32, pad (0, 16)
    raw = np.array([[[0, 16, 32, 32, 0.9, 1],      # → (0,0)-(100,50)
                     [32, 16, 70, 48, 0.4, 0],     # x2·y2가 원본 밖 → 잘림
                     [0, 16, 10, 20, 0.1, 2]]],    # 신뢰도 미달
                   np.float32)
    dets = I.decode_yolo(raw, 0.25, 0.32, (0, 16), 200, 100, ["a", "b", "c"])
    assert [d["class"] for d in dets] == ["b", "a"]
    assert dets[0]["box"] == pytest.approx([0.0, 0.0, 100.0, 50.0])
    assert dets[1]["box"] == pytest.approx([100.0, 0.0, 200.0, 100.0])
    assert dets[0]["confidence"] == pytest.approx(0.9)


def test_registry_skips_incomplete_and_records_bad(tmp_path):
    (tmp_path / "metal_nut").mkdir()
    (tmp_path / "metal_nut" / "model.json").write_text("{}", encoding="utf-8")  # onnx 없음 → 무시
    bad = tmp_path / "screw"
    bad.mkdir()
    (bad / "model.json").write_text(json.dumps({"kind": "unknown"}), encoding="utf-8")
    (bad / "model.onnx").write_bytes(b"not onnx")
    reg = I.Registry(tmp_path)
    assert reg.refresh() == []
    assert reg.inspectors == {} and "screw" in reg.errors and "metal_nut" not in reg.errors
    assert I.Registry(tmp_path / "missing").refresh() == []
