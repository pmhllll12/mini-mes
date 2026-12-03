"""
비전 검사 워커: pending 검사를 하나씩 판정해 inspection에 결과를 쓰고, 불량이면 quality_event를 만든다

- 모델: MODEL_DIR/<product_type>/{model.onnx, model.json} (vision/export_onnx.py). 파일이 바뀌면 재시작 없이 다시 읽음
- 모델이 없는 product_type의 검사는 pending으로 남긴다 (모델 배포 후 처리). 이미지가 깨진 건은 status=error
- 대기 건이 있으면 연속 처리, 없으면 INTERVAL_SEC 대기. DB 오류가 나도 죽지 않고 다음 주기에 재시도
- METRICS_PORT(기본 9101, anomaly-worker는 9100)의 /metrics로 Prometheus 메트릭 노출
"""
import io
import logging
import os
import time
from pathlib import Path

from PIL import Image
from prometheus_client import Counter, Gauge, Histogram, start_http_server

import db
from inspectors import Registry

MODEL_DIR = Path(os.getenv("MODEL_DIR", "/models"))
INTERVAL_SEC = float(os.getenv("INTERVAL_SEC", "5"))
METRICS_PORT = int(os.getenv("METRICS_PORT", "9101"))
MAX_IMAGE_PIXELS = int(os.getenv("MAX_IMAGE_PIXELS", str(40_000_000)))  # 압축 폭탄 방지

log = logging.getLogger("vision-worker")

INSPECTED = Counter("mes_vision_inspections_total", "판정한 검사 건수", ["product_type", "result"])  # ok/defect/error
INFER_SEC = Histogram("mes_vision_inference_seconds", "검사 1건 추론 시간(초, 디코딩 포함)", ["product_type"],
                      buckets=(0.05, 0.1, 0.25, 0.3, 0.4, 0.5, 1, 2, 5, 10, 30))
SCORE = Histogram("mes_vision_score", "검사 점수 분포 (PatchCore 이상 점수 / YOLO 최고 신뢰도)", ["product_type"],
                  buckets=(0.05, 0.1, 0.25, 0.5, 0.75, 1, 2, 5, 10, 20, 30, 40, 50, 75, 100))
THRESHOLD = Gauge("mes_vision_threshold", "모델의 불량 판정 기준", ["product_type"])
MODEL_LOADED = Gauge("mes_vision_model_loaded", "모델 로드 여부 (1=있음, 0=로드 실패)", ["product_type"])
PENDING = Gauge("mes_vision_pending", "판정 대기 검사 건수", ["product_type"])


def decode(data: bytes) -> Image.Image:
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    img = Image.open(io.BytesIO(data))
    img.load()
    return img


def process_one(conn, registry: Registry) -> bool:
    """대기 1건 처리. 처리했으면 True, 대기 건이 없으면 False"""
    item = db.claim_next(conn, list(registry.inspectors))
    if item is None:
        conn.rollback()
        return False
    pt = item["product_type"]
    insp = registry.inspectors[pt]
    t0 = time.perf_counter()
    try:
        out = insp.inspect(decode(item["data"]))
    except Exception as e:  # 깨진 이미지 등 - 이 건만 error로 남기고 계속
        db.fail(conn, item["inspection_id"], f"{type(e).__name__}: {e}", insp.model_version)
        conn.commit()
        INSPECTED.labels(pt, "error").inc()
        log.warning("inspection #%s 실패: %s", item["inspection_id"], e)
        return True
    INFER_SEC.labels(pt).observe(time.perf_counter() - t0)
    event_id = db.finish(conn, item, score=out.score, threshold=out.threshold, is_defect=out.is_defect,
                         defect_class=out.defect_class, detections=out.detections, model_version=insp.model_version)
    conn.commit()
    SCORE.labels(pt).observe(out.score)
    INSPECTED.labels(pt, "defect" if out.is_defect else "ok").inc()
    if out.is_defect:
        log.info("inspection #%s 불량 %s (score %.4f, quality_event %s)", item["inspection_id"], out.defect_class,
                 out.score, event_id)
    return True


def refresh_models(registry: Registry) -> None:
    for pt in registry.refresh():
        if pt in registry.inspectors:
            insp = registry.inspectors[pt]
            THRESHOLD.labels(pt).set(insp.threshold)
            MODEL_LOADED.labels(pt).set(1)
            log.info("모델 로드: %s %s (threshold %s)", pt, insp.model_version, insp.threshold)
        else:
            MODEL_LOADED.labels(pt).set(0)
    for pt, err in registry.errors.items():
        MODEL_LOADED.labels(pt).set(0)
        log.error("모델 로드 실패 %s: %s", pt, err)


_pending_seen = set()


def update_pending(counts, registry: Registry) -> None:
    """count_pending은 대기 건이 있는 종류만 돌려준다 → 전에 보였거나 모델이 있는 종류는 0으로 내려야 마지막 값이 남지 않음"""
    _pending_seen.update(counts, registry.inspectors)
    for pt in _pending_seen:
        PENDING.labels(pt).set(counts.get(pt, 0))


def run_forever() -> None:
    registry = Registry(MODEL_DIR)
    conn = None
    warned_empty = False
    while True:
        try:
            refresh_models(registry)
            if not registry.inspectors and not warned_empty:
                log.warning("%s에 모델이 없습니다 - 검사는 pending으로 남습니다", MODEL_DIR)
                warned_empty = True
            if conn is None or conn.closed:
                conn = db.connect()
            while process_one(conn, registry):
                pass
            update_pending(db.count_pending(conn), registry)
            conn.rollback()
        except Exception:
            log.exception("주기 처리 실패 - 다음 주기에 재시도")
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            conn = None
        time.sleep(INTERVAL_SEC)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    start_http_server(METRICS_PORT)
    run_forever()
