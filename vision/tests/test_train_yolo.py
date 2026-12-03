"""train_yolo.py 보조 함수 테스트 (학습 자체는 GPU·가중치 다운로드가 필요해 수동 스모크로 확인)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import train_yolo  # noqa: E402


def test_read_results_csv_strips_and_parses(tmp_path):
    p = tmp_path / "results.csv"
    p.write_text("                  epoch,  train/box_loss,  metrics/mAP50(B),  metrics/mAP50-95(B),note\n"
                 "1,1.5,0.20,0.10,x\n2,1.2,0.35,0.25,y\n", encoding="utf-8")
    rows = train_yolo.read_results_csv(p)
    assert rows == [{"epoch": 1.0, "train/box_loss": 1.5, "metrics/mAP50(B)": 0.20, "metrics/mAP50-95(B)": 0.10},
                    {"epoch": 2.0, "train/box_loss": 1.2, "metrics/mAP50(B)": 0.35, "metrics/mAP50-95(B)": 0.25}]


def test_read_results_csv_missing(tmp_path):
    assert train_yolo.read_results_csv(tmp_path / "none.csv") == []


def test_missing_data_yaml_exits(tmp_path, capsys):
    assert train_yolo.main(["--data", str(tmp_path / "nope.yaml")]) == 1
    assert "prepare_neu.py" in capsys.readouterr().err
