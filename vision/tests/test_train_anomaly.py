"""train_anomaly.py 테스트 - threshold·지표 계산 + 가짜 데이터로 CPU 끝까지 실행 (사전학습 가중치 다운로드 없음)"""
import json
import sys
from pathlib import Path

import numpy as np
import pytest
import torch
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import prepare_mvtec  # noqa: E402
import train_anomaly as ta  # noqa: E402


def test_f1_threshold_picks_separating_value():
    scores = np.array([0.1, 0.2, 0.3, 0.8, 0.9])
    labels = np.array([0, 0, 0, 1, 1])
    # 0.8을 고르되 바로 아래 점수 0.3과의 중간값 (경계 여유)
    assert ta.f1_threshold(scores, labels) == pytest.approx(0.55)
    m = ta.binary_metrics(scores, labels, ta.f1_threshold(scores, labels))
    assert m["f1"] == 1.0


def test_f1_threshold_tie_prefers_lower():
    # threshold 0.2(TP2 FP2)와 0.9(TP1 FN1) 모두 F1 2/3 → 놓침이 적은 낮은 쪽
    scores = np.array([0.2, 0.5, 0.6, 0.9])
    labels = np.array([1, 0, 0, 1])
    assert ta.binary_metrics(scores, labels, 0.2)["f1"] == pytest.approx(ta.binary_metrics(scores, labels, 0.9)["f1"])
    assert ta.f1_threshold(scores, labels) == pytest.approx(0.2)  # 가장 낮은 점수면 그 값 그대로


def test_f1_threshold_needs_both_classes():
    with pytest.raises(ValueError):
        ta.f1_threshold(np.array([0.1, 0.2]), np.array([0, 0]))


def test_binary_metrics():
    m = ta.binary_metrics(np.array([0.1, 0.6, 0.7, 0.4]), np.array([0, 0, 1, 1]), 0.5)
    assert (m["tp"], m["fp"], m["fn"], m["tn"]) == (1, 1, 1, 1)
    assert m["precision"] == m["recall"] == m["f1"] == pytest.approx(0.5)


def test_read_manifest_rejects_defect_in_train(tmp_path):
    p = tmp_path / "m.csv"
    p.write_text("path,label,defect_type,mask_path,split\na.png,1,scratch,,train\n", encoding="utf-8")
    with pytest.raises(ValueError, match="train에 불량"):
        ta.read_manifest(p)


def _fake(root: Path, n_train=12, n_test=6):
    rng = np.random.default_rng(0)

    def base():
        a = np.full((64, 64, 3), 120, np.float32) + rng.normal(0, 4, (64, 64, 3))
        return Image.fromarray(a.clip(0, 255).astype(np.uint8))

    cat = root / "part"
    for i in range(n_train):
        p = cat / "train" / "good" / f"{i:03d}.png"
        p.parent.mkdir(parents=True, exist_ok=True)
        base().save(p)
    for i in range(n_test):
        p = cat / "test" / "good" / f"{i:03d}.png"
        p.parent.mkdir(parents=True, exist_ok=True)
        base().save(p)
        im, m = base(), Image.new("L", (64, 64), 0)
        ImageDraw.Draw(im).rectangle([20, 20, 40, 40], fill=(255, 255, 255))
        ImageDraw.Draw(m).rectangle([20, 20, 40, 40], fill=255)
        for sub, img, name in (("test/spot", im, f"{i:03d}.png"), ("ground_truth/spot", m, f"{i:03d}_mask.png")):
            q = cat / sub / name
            q.parent.mkdir(parents=True, exist_ok=True)
            img.save(q)


def test_run_end_to_end_cpu(tmp_path):
    root = tmp_path / "mvtec"
    _fake(root)
    prepare_mvtec.main(["--root", str(root), "--categories", "part", "--out-dir", str(tmp_path / "splits")])
    cfg = ta.Config(category="part", backbone="resnet18", layers=["layer2", "layer3"], image_size=64,
                    coreset_ratio=0.5, batch_size=4)
    out = tmp_path / "out"
    torch.manual_seed(0)
    result = ta.run(cfg, tmp_path / "splits" / "mvtec_part.csv", root, out, torch.device("cpu"), pre_trained=False)

    assert result["counts"]["train"] == {"total": 12, "defect": 0}
    assert result["fit"]["memory_bank"] == result["fit"]["embeddings"] // 2
    for k in ("image_auroc", "pixel_auroc", "aupro", "f1"):
        assert 0.0 <= result["test"][k] <= 1.0
    saved = torch.load(out / "model.pt", weights_only=False)
    assert saved["format"] == "mini-mes-patchcore-v1" and saved["threshold"] == result["threshold"]
    assert json.loads((out / "metrics.json").read_text(encoding="utf-8"))["threshold"] == result["threshold"]
    lines = (out / "scores.csv").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 + result["counts"]["val"]["total"] + result["counts"]["test"]["total"]
