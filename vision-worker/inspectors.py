"""
검사 모델 (ONNX Runtime, CPU). vision/export_onnx.py가 만든 MODEL_DIR/<product_type>/{model.onnx, model.json}을 읽는다

- patchcore: 이미지 점수 >= threshold(학습 때 val로 정한 값)면 불량. defect_class='anomaly'.
  검출 박스는 이상 지도에서 threshold 이상인 픽셀 전체를 감싸는 사각형 1개 (대략적인 이상 위치 표시용, 위치 정확도 평가 안 함)
- yolo: 신뢰도 >= threshold인 검출이 하나라도 있으면 불량. 점수 = 최고 신뢰도, defect_class = 그 검출의 클래스.
  ONNX에 NMS가 포함된 형식(출력 (1, N, 6) [x1, y1, x2, y2, conf, class])만 받는다
- 박스 좌표는 모두 원본 이미지 픽셀 기준 [x1, y1, x2, y2]
"""
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image


@dataclass
class InspectionOutput:
    score: float
    threshold: float
    is_defect: bool
    defect_class: Optional[str]
    detections: List[dict] = field(default_factory=list)


# ---------- 전처리·후처리 (ONNX 없이 테스트 가능한 순수 함수) ----------

def preprocess_patchcore(image: Image.Image, size: int, mean, std) -> np.ndarray:
    """RGB → size×size 리사이즈 → ImageNet 정규화 → (1, 3, H, W) float32 (vision/train_anomaly.py와 같은 처리)"""
    img = image.convert("RGB").resize((size, size), Image.BILINEAR)
    x = np.asarray(img, dtype=np.float32) / 255.0
    x = (x - np.asarray(mean, np.float32)) / np.asarray(std, np.float32)
    return x.transpose(2, 0, 1)[None].astype(np.float32)


def anomaly_box(amap: np.ndarray, threshold: float, orig_w: int, orig_h: int) -> Optional[List[float]]:
    """이상 지도(H, W)에서 threshold 이상 픽셀을 감싸는 박스를 원본 좌표로. 해당 픽셀이 없으면 None"""
    ys, xs = np.nonzero(amap >= threshold)
    if len(xs) == 0:
        return None
    h, w = amap.shape
    sx, sy = orig_w / w, orig_h / h
    return [float(xs.min() * sx), float(ys.min() * sy), float((xs.max() + 1) * sx), float((ys.max() + 1) * sy)]


def letterbox(image: Image.Image, size: int, pad_value: int = 114) -> Tuple[np.ndarray, float, Tuple[int, int]]:
    """비율 유지 리사이즈 + 가운데 패딩 (ultralytics LetterBox와 같은 계산·cv2 INTER_LINEAR).
    PIL 보간으로 하면 200px→640px 확대에서 ultralytics 예측과 18장 중 3장 검출이 달랐다 (12-02) → 학습과 같은 cv2 사용.
    반환: (1,3,size,size) RGB 0~1, 배율, (pad_x, pad_y)"""
    import cv2
    img = np.asarray(image.convert("RGB"))
    h, w = img.shape[:2]
    r = min(size / h, size / w)
    nw, nh = int(round(w * r)), int(round(h * r))
    if (nw, nh) != (w, h):
        img = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
    dw, dh = (size - nw) / 2, (size - nh) / 2
    top, bottom = int(round(dh - 0.1)), int(round(dh + 0.1))
    left, right = int(round(dw - 0.1)), int(round(dw + 0.1))
    img = cv2.copyMakeBorder(img, top, bottom, left, right, cv2.BORDER_CONSTANT, value=(pad_value,) * 3)
    x = img.transpose(2, 0, 1)[None].astype(np.float32) / 255.0
    return x, r, (left, top)


def decode_yolo(raw: np.ndarray, conf: float, ratio: float, pad: Tuple[float, float], orig_w: int, orig_h: int,
                class_names: List[str]) -> List[dict]:
    """(1, N, 6) NMS 결과 → 신뢰도 내림차순 검출 목록 (원본 좌표, 이미지 밖은 잘라냄)"""
    dets = []
    for x1, y1, x2, y2, c, k in raw.reshape(-1, 6):
        if c < conf:
            continue
        box = [(x1 - pad[0]) / ratio, (y1 - pad[1]) / ratio, (x2 - pad[0]) / ratio, (y2 - pad[1]) / ratio]
        box = [float(min(max(box[0], 0), orig_w)), float(min(max(box[1], 0), orig_h)),
               float(min(max(box[2], 0), orig_w)), float(min(max(box[3], 0), orig_h))]
        k = int(k)
        dets.append({"class": class_names[k] if 0 <= k < len(class_names) else str(k),
                     "confidence": round(float(c), 4), "box": [round(v, 1) for v in box]})
    return sorted(dets, key=lambda d: -d["confidence"])


# ---------- 모델 ----------

class Inspector:
    def __init__(self, model_dir: Path):
        import onnxruntime as ort
        self.dir = Path(model_dir)
        self.meta = json.loads((self.dir / "model.json").read_text(encoding="utf-8"))
        self.product_type: str = self.meta["product_type"]
        self.model_version: str = self.meta["model_version"]
        self.threshold = float(self.meta["threshold"])
        self.size = int(self.meta["image_size"])
        self.session = ort.InferenceSession(str(self.dir / "model.onnx"), providers=["CPUExecutionProvider"])
        self.input_name = self.session.get_inputs()[0].name

    def inspect(self, image: Image.Image) -> InspectionOutput:
        raise NotImplementedError


class PatchCoreInspector(Inspector):
    def inspect(self, image: Image.Image) -> InspectionOutput:
        norm = self.meta["normalize"]
        x = preprocess_patchcore(image, self.size, norm["mean"], norm["std"])
        score, amap = self.session.run(None, {self.input_name: x})
        score = float(np.asarray(score).reshape(-1)[0])
        is_defect = score >= self.threshold
        dets = []
        if is_defect:
            box = anomaly_box(np.asarray(amap)[0, 0], self.threshold, *image.size)
            if box is not None:
                dets.append({"class": "anomaly", "confidence": round(score, 4), "box": [round(v, 1) for v in box]})
        return InspectionOutput(score=score, threshold=self.threshold, is_defect=is_defect,
                                defect_class="anomaly" if is_defect else None, detections=dets)


class YoloInspector(Inspector):
    def inspect(self, image: Image.Image) -> InspectionOutput:
        x, ratio, pad = letterbox(image, self.size)
        raw = self.session.run(None, {self.input_name: x})[0]
        dets = decode_yolo(raw, self.threshold, ratio, pad, *image.size, self.meta["class_names"])
        top = dets[0] if dets else None
        return InspectionOutput(score=top["confidence"] if top else 0.0, threshold=self.threshold,
                                is_defect=top is not None, defect_class=top["class"] if top else None,
                                detections=dets)


KINDS = {"patchcore": PatchCoreInspector, "yolo": YoloInspector}


def load_inspector(model_dir: Path) -> Inspector:
    meta = json.loads((Path(model_dir) / "model.json").read_text(encoding="utf-8"))
    cls = KINDS.get(meta.get("kind"))
    if cls is None:
        raise ValueError(f"{model_dir}: 알 수 없는 kind {meta.get('kind')!r}")
    return cls(model_dir)


class Registry:
    """MODEL_DIR 아래 product_type별 모델. model.json·model.onnx 수정 시각이 바뀌면 다시 읽는다 (재시작 없이 교체)"""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.inspectors: Dict[str, Inspector] = {}
        self._stamps: Dict[str, Tuple[float, float]] = {}
        self.errors: Dict[str, str] = {}

    def refresh(self) -> List[str]:
        """반환: 이번에 새로 읽거나 바뀐 product_type 목록"""
        changed = []
        seen = set()
        if self.root.is_dir():
            for d in sorted(p for p in self.root.iterdir() if p.is_dir()):
                meta, onnx = d / "model.json", d / "model.onnx"
                if not (meta.is_file() and onnx.is_file()):
                    continue
                seen.add(d.name)
                stamp = (meta.stat().st_mtime, onnx.stat().st_mtime)
                if self._stamps.get(d.name) == stamp:
                    continue
                try:
                    insp = load_inspector(d)
                    if insp.product_type != d.name:
                        raise ValueError(f"폴더 이름 {d.name}과 model.json product_type {insp.product_type}가 다름")
                    self.inspectors[d.name] = insp
                    self.errors.pop(d.name, None)
                    changed.append(d.name)
                except Exception as e:  # 잘못된 모델 하나 때문에 다른 모델까지 멈추지 않게
                    self.errors[d.name] = str(e)
                    self.inspectors.pop(d.name, None)
                self._stamps[d.name] = stamp
        for gone in set(self.inspectors) - seen:
            self.inspectors.pop(gone)
            self._stamps.pop(gone, None)
            changed.append(gone)
        return changed
