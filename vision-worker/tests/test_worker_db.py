"""워커 처리 흐름 (실제 Postgres 필요: DATABASE_URL, db/schema.sql 적용. 없으면 건너뜀)
모델은 가짜 Inspector로 대체 - 판정 기록·품질 이벤트 연결·오류 처리·모델 없는 종류 보류를 확인한다"""
import io
import os

import pytest
from PIL import Image

pytestmark = pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="DATABASE_URL 없음 (Postgres 필요)")

import db  # noqa: E402
import worker  # noqa: E402
from inspectors import InspectionOutput  # noqa: E402


class FakeInspector:
    model_version = "fake-1"
    threshold = 0.5

    def __init__(self, score):
        self.score = score

    def inspect(self, image):
        assert image.size == (8, 8)
        d = self.score >= self.threshold
        return InspectionOutput(score=self.score, threshold=self.threshold, is_defect=d,
                                defect_class="scratches" if d else None,
                                detections=[{"class": "scratches", "confidence": self.score, "box": [0, 0, 4, 4]}]
                                if d else [])


class FakeRegistry:
    def __init__(self, inspectors):
        self.inspectors = inspectors


def _png():
    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def conn():
    c = db.connect()
    created = []
    yield c, created
    c.rollback()
    with c.cursor() as cur:
        cur.execute("DELETE FROM inspection WHERE inspection_id = ANY(%s) RETURNING quality_event_id", (created,))
        events = [r[0] for r in cur.fetchall() if r[0] is not None]
        cur.execute("DELETE FROM quality_event WHERE event_id = ANY(%s)", (events,))
    c.commit()
    c.close()


def _insert(c, created, product_type, data):
    with c.cursor() as cur:
        cur.execute("INSERT INTO inspection (equipment_id, product_type, source) VALUES ('EQ-001', %s, 'test') "
                    "RETURNING inspection_id", (product_type,))
        iid = cur.fetchone()[0]
        cur.execute("INSERT INTO inspection_image (inspection_id, content_type, data) VALUES (%s, 'image/png', %s)",
                    (iid, data))
    c.commit()
    created.append(iid)
    return iid


def _row(c, iid):
    with c.cursor() as cur:
        cur.execute("SELECT status, is_defect, defect_class, anomaly_score, detections, model_version, error, "
                    "quality_event_id FROM inspection WHERE inspection_id = %s", (iid,))
        r = cur.fetchone()
    c.rollback()
    return r


def _drain(c, registry, ids):
    """다른 프로세스가 남긴 pending 건이 있어도 이 테스트가 넣은 건이 처리될 때까지만 돈다"""
    for _ in range(1000):
        if all(_row(c, i)[0] != "pending" for i in ids) or not worker.process_one(c, registry):
            break


def test_defect_creates_quality_event(conn):
    c, created = conn
    iid = _insert(c, created, "steel_surface", _png())
    _drain(c, FakeRegistry({"steel_surface": FakeInspector(0.9)}), [iid])
    status, is_defect, cls, score, dets, ver, err, event_id = _row(c, iid)
    assert (status, is_defect, cls, ver, err) == ("done", True, "scratches", "fake-1", None)
    assert score == pytest.approx(0.9) and dets[0]["class"] == "scratches"
    with c.cursor() as cur:
        cur.execute("SELECT equipment_id, defect_type, severity, note FROM quality_event WHERE event_id = %s",
                    (event_id,))
        eq, dtype, sev, note = cur.fetchone()
    c.rollback()
    assert (eq, dtype, sev) == ("EQ-001", "scratches", "medium") and f"#{iid}" in note


def test_ok_has_no_event(conn):
    c, created = conn
    iid = _insert(c, created, "steel_surface", _png())
    _drain(c, FakeRegistry({"steel_surface": FakeInspector(0.1)}), [iid])
    status, is_defect, cls, _, dets, _, _, event_id = _row(c, iid)
    assert (status, is_defect, cls, dets, event_id) == ("done", False, None, [], None)


def test_broken_image_is_error_and_loop_continues(conn):
    c, created = conn
    bad = _insert(c, created, "steel_surface", b"\x89PNG\r\n\x1a\n broken")
    good = _insert(c, created, "steel_surface", _png())
    _drain(c, FakeRegistry({"steel_surface": FakeInspector(0.1)}), [bad, good])
    assert _row(c, bad)[0] == "error" and "Error" in _row(c, bad)[6]
    assert _row(c, good)[0] == "done"


def test_product_type_without_model_stays_pending(conn):
    c, created = conn
    iid = _insert(c, created, "screw", _png())
    registry = FakeRegistry({"steel_surface": FakeInspector(0.1)})
    _drain(c, registry, [])
    assert _row(c, iid)[0] == "pending"
    assert db.count_pending(c).get("screw", 0) >= 1
