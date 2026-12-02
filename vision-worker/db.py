"""vision-worker DB 조회·기록 (psycopg2 직접 사용, anomaly-worker와 같은 방식)"""
import os
from typing import Dict, List, Optional

import psycopg2
from psycopg2.extras import Json

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://mes_user:mes_password@localhost:5432/mini_mes")


def connect():
    return psycopg2.connect(DATABASE_URL)


def claim_next(conn, product_types: List[str]) -> Optional[dict]:
    """모델이 있는 product_type의 가장 오래된 pending 1건을 잠그고 가져온다 (같은 트랜잭션에서 finish/fail 후 commit).
    SKIP LOCKED라 워커를 여러 개 띄워도 같은 건을 중복 판정하지 않는다. 모델이 없는 종류는 pending으로 남겨 둔다"""
    if not product_types:
        return None
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT i.inspection_id, i.equipment_id, i.production_log_id, i.product_type, i.ts, img.data
            FROM inspection i
            JOIN inspection_image img ON img.inspection_id = i.inspection_id
            WHERE i.status = 'pending' AND i.product_type = ANY(%s)
            ORDER BY i.inspection_id
            LIMIT 1
            FOR UPDATE OF i SKIP LOCKED
            """,
            (list(product_types),),
        )
        row = cur.fetchone()
    if row is None:
        return None
    keys = ("inspection_id", "equipment_id", "production_log_id", "product_type", "ts", "data")
    item = dict(zip(keys, row))
    item["data"] = bytes(item["data"])
    return item


def finish(conn, item: dict, *, score: float, threshold: float, is_defect: bool, defect_class: Optional[str],
           detections: list, model_version: str) -> Optional[int]:
    """판정 결과 기록. 불량이면 품질 이벤트를 만들어 연결한다 (같은 트랜잭션). 반환: 만든 quality_event_id"""
    event_id = None
    with conn.cursor() as cur:
        if is_defect:
            cur.execute(
                """
                INSERT INTO quality_event (equipment_id, production_log_id, ts, defect_type, severity, note)
                VALUES (%s, %s, %s, %s, 'medium', %s)
                RETURNING event_id
                """,
                (item["equipment_id"], item["production_log_id"], item["ts"], defect_class or "anomaly",
                 f"vision inspection #{item['inspection_id']} ({model_version}, score {score:.4f} >= {threshold:.4f})"),
            )
            event_id = cur.fetchone()[0]
        cur.execute(
            """
            UPDATE inspection
            SET status = 'done', anomaly_score = %s, threshold = %s, is_defect = %s, defect_class = %s,
                detections = %s, model_version = %s, error = NULL, processed_at = now(), quality_event_id = %s
            WHERE inspection_id = %s
            """,
            (score, threshold, is_defect, defect_class, Json(detections), model_version, event_id,
             item["inspection_id"]),
        )
    return event_id


def fail(conn, inspection_id: int, error: str, model_version: Optional[str] = None) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE inspection SET status = 'error', error = %s, model_version = %s, processed_at = now() "
            "WHERE inspection_id = %s",
            (error[:1000], model_version, inspection_id),
        )


def count_pending(conn) -> Dict[str, int]:
    with conn.cursor() as cur:
        cur.execute("SELECT product_type, count(*) FROM inspection WHERE status = 'pending' GROUP BY product_type")
        return dict(cur.fetchall())
