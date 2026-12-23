"""비전 검사 접수·조회 API (판정은 vision-worker - 여기서는 워커가 쓴 것처럼 DB를 직접 갱신해 조회 형식을 확인)"""
import csv
import io
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

import models
from database import SessionLocal

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


def _post(client, data=None, content=PNG, filename="a.png"):
    form = {"equipment_id": "EQ-001", "product_type": "metal_nut"}
    form.update(data or {})
    return client.post("/inspections", data=form, files={"file": (filename, content, "application/octet-stream")})


def test_create_inspection_pending_and_image_roundtrip(client):
    r = _post(client, {"source": "mvtec_ad/metal_nut/test/scratch/003.png"})
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["status"] == "pending" and body["is_defect"] is None and body["detections"] is None
    assert body["source"] == "mvtec_ad/metal_nut/test/scratch/003.png"

    got = client.get(f"/inspections/{body['inspection_id']}")
    assert got.status_code == 200 and got.json()["inspection_id"] == body["inspection_id"]

    img = client.get(f"/inspections/{body['inspection_id']}/image")
    assert img.status_code == 200
    assert img.headers["content-type"] == "image/png" and img.content == PNG


def test_content_type_is_sniffed_not_trusted(client):
    r = _post(client, content=JPEG, filename="looks_like.png")
    assert r.status_code == 202
    assert client.get(f"/inspections/{r.json()['inspection_id']}/image").headers["content-type"] == "image/jpeg"


def test_validation_errors(client):
    assert _post(client, {"equipment_id": "EQ-999"}).status_code == 404
    r = _post(client, {"product_type": "banana"})
    assert r.status_code == 400 and "metal_nut" in r.json()["detail"]
    assert _post(client, content=b"GIF89a....").status_code == 400
    assert _post(client, content=b"").status_code == 400
    assert _post(client, {"ts": "2026-12-02T10:00:00"}).status_code == 400  # 시간대 없음
    assert _post(client, {"production_log_id": "999999999"}).status_code == 404


def test_production_log_must_match_equipment(client):
    log = client.post("/production-logs", json={"equipment_id": "EQ-002", "qty_good": 5}).json()
    r = _post(client, {"production_log_id": str(log["log_id"])})
    assert r.status_code == 400
    ok = _post(client, {"equipment_id": "EQ-002", "production_log_id": str(log["log_id"])})
    assert ok.status_code == 202 and ok.json()["production_log_id"] == log["log_id"]


def test_too_large(client, monkeypatch):
    import inspection
    monkeypatch.setattr(inspection, "MAX_IMAGE_BYTES", 32)
    assert _post(client).status_code == 413


def test_list_filters_and_csv(client):
    now = datetime.now(timezone.utc)
    a = _post(client, {"ts": (now - timedelta(minutes=5)).isoformat()}).json()
    b = _post(client, {"equipment_id": "EQ-002", "product_type": "steel_surface",
                       "ts": (now - timedelta(minutes=1)).isoformat()}).json()
    old = _post(client, {"ts": (now - timedelta(hours=30)).isoformat()}).json()

    # 워커가 판정한 것처럼 갱신 (b: YOLO 불량 + 품질 이벤트)
    db = SessionLocal()
    try:
        ev = models.QualityEvent(equipment_id="EQ-002", defect_type="scratches", severity="medium",
                                 note=f"vision inspection #{b['inspection_id']}")
        db.add(ev)
        db.flush()
        row = db.get(models.Inspection, b["inspection_id"])
        row.status, row.is_defect, row.defect_class = "done", True, "scratches"
        row.anomaly_score, row.threshold, row.model_version = 0.91, 0.25, "yolo11n-test"
        row.detections = [{"class": "scratches", "confidence": 0.91, "box": [1.0, 2.0, 30.0, 40.0]}]
        row.quality_event_id = ev.event_id
        row.processed_at = now
        db.commit()
        event_id = ev.event_id
    finally:
        db.close()

    ids = [r["inspection_id"] for r in client.get("/inspections?hours=1&limit=1000").json()]
    assert b["inspection_id"] in ids and a["inspection_id"] in ids and old["inspection_id"] not in ids
    assert ids.index(b["inspection_id"]) < ids.index(a["inspection_id"])  # 최신순

    only_defect = client.get("/inspections?hours=1&is_defect=true&equipment_ids=EQ-002").json()
    assert [r["inspection_id"] for r in only_defect if r["inspection_id"] == b["inspection_id"]]
    assert all(r["is_defect"] is True for r in only_defect)
    det = next(r for r in only_defect if r["inspection_id"] == b["inspection_id"])
    assert det["detections"] == [{"class": "scratches", "confidence": 0.91, "box": [1.0, 2.0, 30.0, 40.0]}]
    assert det["quality_event_id"] == event_id

    pending = client.get("/inspections?hours=1&status=pending&equipment_ids=EQ-001").json()
    assert a["inspection_id"] in [r["inspection_id"] for r in pending]
    assert client.get("/inspections?status=weird").status_code == 422

    r = client.get("/inspections?hours=1&format=csv&equipment_ids=EQ-002&product_type=steel_surface")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(r.text)))
    mine = [x for x in rows if x["inspection_id"] == str(b["inspection_id"])]
    assert mine and mine[0]["defect_class"] == "scratches" and mine[0]["is_defect"] == "True"


def test_cleanup_removes_worker_quality_event(client):
    """conftest가 검사와 워커가 만든 품질 이벤트를 함께 지우는지 (다음 테스트에서 확인할 수 없으므로 직접 흉내)"""
    r = _post(client).json()
    db = SessionLocal()
    try:
        # 다른 프로세스(워커)가 만든 이벤트처럼 raw SQL로 넣어 after_insert 추적을 피함
        event_id = db.execute(text(
            "INSERT INTO quality_event (equipment_id, defect_type) VALUES ('EQ-001', 'anomaly') RETURNING event_id"
        )).scalar_one()
        db.execute(text("UPDATE inspection SET quality_event_id = :e WHERE inspection_id = :i"),
                   {"e": event_id, "i": r["inspection_id"]})
        db.commit()
    finally:
        db.close()
    from tests.conftest import _delete_created
    _delete_created({"log_ids": [], "event_ids": [], "anomaly_result_ids": [], "drift_alarm_ids": [], "maintenance_ids": [],
                     "machining_record_ids": [], "inspection_ids": [r["inspection_id"]]}, {})
    db = SessionLocal()
    try:
        assert db.get(models.Inspection, r["inspection_id"]) is None
        assert db.get(models.InspectionImage, r["inspection_id"]) is None
        assert db.get(models.QualityEvent, event_id) is None
    finally:
        db.close()


def test_unknown_inspection(client):
    assert client.get("/inspections/999999999").status_code == 404
    assert client.get("/inspections/999999999/image").status_code == 404


def test_inspect_page_is_served(client, monkeypatch):
    monkeypatch.setenv("INSPECTION_PRODUCT_TYPES", "metal_nut,screw")
    res = client.get("/inspect")
    assert res.status_code == 200
    assert "__PRODUCT_TYPES__" not in res.text and "__GRAFANA_URL__" not in res.text and "__GAME_LINK__" not in res.text
    assert 'const PRODUCT_TYPES = ["metal_nut", "screw"];' in res.text
    assert "/inspections" in res.text
    assert 'href="/inspect"' in client.get("/chat").text
