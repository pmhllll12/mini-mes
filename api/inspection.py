"""
비전 검사 접수·조회 (POST/GET /inspections). 판정은 vision-worker가 한다 (API는 이미지 저장 + pending 등록만)

- 이미지 형식은 매직 바이트로 확인 (PNG/JPEG/BMP). 확장자·Content-Type 헤더는 믿지 않는다
- product_type은 워커가 모델을 가진 종류만 받는다 (INSPECTION_PRODUCT_TYPES, 쉼표 구분)
- 공개 데이터셋 이미지를 설비에 배정하는 가상 연결이라, 원본 경로를 source에 남긴다
"""
import os
from datetime import datetime
from typing import List, Optional, Tuple

from sqlalchemy.orm import Session

import models

DEFAULT_PRODUCT_TYPES = "metal_nut,screw,steel_surface"
MAX_IMAGE_BYTES = int(os.getenv("INSPECTION_MAX_BYTES", str(5 * 1024 * 1024)))
MAX_LIST = 1000

INSPECTION_CSV_COLUMNS = [
    "inspection_id", "equipment_id", "production_log_id", "product_type", "ts", "source", "status",
    "anomaly_score", "threshold", "is_defect", "defect_class", "model_version", "processed_at", "quality_event_id",
]

_MAGIC = [
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"BM", "image/bmp"),
]


class InspectionInputError(ValueError):
    """요청 값 오류 (status_code로 404/400/413 구분)"""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def product_types() -> List[str]:
    raw = os.getenv("INSPECTION_PRODUCT_TYPES", DEFAULT_PRODUCT_TYPES)
    return [t.strip() for t in raw.split(",") if t.strip()]


def sniff_image(data: bytes) -> Optional[str]:
    for magic, content_type in _MAGIC:
        if data.startswith(magic):
            return content_type
    return None


def create_inspection(db: Session, *, equipment_id: str, product_type: str, data: bytes,
                      production_log_id: Optional[int] = None, ts: Optional[datetime] = None,
                      source: Optional[str] = None) -> models.Inspection:
    if not db.get(models.Equipment, equipment_id):
        raise InspectionInputError("unknown equipment_id", 404)
    allowed = product_types()
    if product_type not in allowed:
        raise InspectionInputError(f"unsupported product_type (allowed: {', '.join(allowed)})")
    if production_log_id is not None:
        log = db.get(models.ProductionLog, production_log_id)
        if not log:
            raise InspectionInputError("unknown production_log_id", 404)
        if log.equipment_id != equipment_id:
            raise InspectionInputError("production_log_id belongs to a different equipment_id")
    if ts is not None and ts.tzinfo is None:
        raise InspectionInputError("ts must include a timezone (e.g. 2026-12-02T10:00:00+09:00)")
    if not data:
        raise InspectionInputError("empty image")
    if len(data) > MAX_IMAGE_BYTES:
        raise InspectionInputError(f"image too large (max {MAX_IMAGE_BYTES} bytes)", 413)
    content_type = sniff_image(data)
    if content_type is None:
        raise InspectionInputError("unsupported image format (png, jpeg, bmp)")
    if source is not None and len(source) > 200:
        raise InspectionInputError("source too long (max 200)")

    row = models.Inspection(equipment_id=equipment_id, product_type=product_type,
                            production_log_id=production_log_id, source=source)
    if ts is not None:
        row.ts = ts
    db.add(row)
    db.flush()
    db.add(models.InspectionImage(inspection_id=row.inspection_id, content_type=content_type, data=data))
    db.commit()
    db.refresh(row)
    return row


def list_inspections(db: Session, equipment_ids: List[str], start: datetime, end: datetime, *,
                     status: Optional[str] = None, is_defect: Optional[bool] = None,
                     product_type: Optional[str] = None, limit: Optional[int] = None) -> List[models.Inspection]:
    """촬영 시각(ts) 기준 기간 조회, 최신순"""
    q = (db.query(models.Inspection)
         .filter(models.Inspection.equipment_id.in_(equipment_ids),
                 models.Inspection.ts >= start, models.Inspection.ts <= end))
    if status is not None:
        q = q.filter(models.Inspection.status == status)
    if is_defect is not None:
        q = q.filter(models.Inspection.is_defect.is_(is_defect))
    if product_type is not None:
        q = q.filter(models.Inspection.product_type == product_type)
    q = q.order_by(models.Inspection.ts.desc(), models.Inspection.inspection_id.desc())
    if limit is not None:
        q = q.limit(limit)
    return q.all()


def get_image(db: Session, inspection_id: int) -> Optional[Tuple[str, bytes]]:
    img = db.get(models.InspectionImage, inspection_id)
    return (img.content_type, img.data) if img else None
