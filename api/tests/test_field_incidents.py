"""게임 현장 모드의 조치 이력: 저장, 중복 방지, MTTR, 실제 설비 데이터와 분리"""
import uuid

import pytest
from sqlalchemy import text

from database import engine

URL = "/field-incidents"


@pytest.fixture
def play():
    """시험용 판 번호 두 개. upsert로 넣은 행은 conftest가 추적하지 못하므로 여기서 지운다"""
    ids = [uuid.uuid4().hex for _ in range(2)]
    yield ids
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM field_incident WHERE play_id = ANY(:ids)"), {"ids": ids})


def body(play, no=1, **more):
    return {"play_id": play, "incident_no": no, "equipment_id": "EQ-002", "started_at": "2026-12-30T01:02:03+00:00", "cause": "cooling",
            "actions": ["cooling"], "duration_sec": 12.5, "result": "first_try", "availability": 95.0, "quality": 99.0, **more}


def test_save_and_read_back(client, play):
    saved = client.post(URL, json=body(play[0]))
    assert saved.status_code == 201 and saved.json()["duration_sec"] == 12.5
    assert client.post(URL, json=body(play[0], 2, actions=["jam", "cooling"], result="retried", duration_sec=30.5)).status_code == 201
    got = client.get(URL, params={"play_id": play[0]}).json()
    assert [i["incident_no"] for i in got["items"]] == [2, 1] and got["items"][0]["actions"] == ["jam", "cooling"]
    assert got["play"] == {"count": 2, "mttr_sec": 21.5}
    assert len(client.get(URL, params={"play_id": play[0], "limit": 1}).json()["items"]) == 1


def test_resend_is_saved_once(client, play):
    first = client.post(URL, json=body(play[0])).json()
    again = client.post(URL, json=body(play[0], duration_sec=99))
    assert again.status_code == 201 and again.json() == first
    assert client.get(URL, params={"play_id": play[0]}).json()["play"]["count"] == 1


def test_other_plays_only_count_in_the_average(client, play):
    before = client.get(URL).json()
    assert before["items"] == [] and before["play"] is None
    client.post(URL, json=body(play[0], duration_sec=10))
    client.post(URL, json=body(play[1], duration_sec=20))
    got = client.get(URL, params={"play_id": play[0]}).json()
    assert [i["play_id"] for i in got["items"]] == [play[0]] and got["play"]["mttr_sec"] == 10
    assert got["all"]["count"] == before["all"]["count"] + 2
    assert client.get(URL, params={"play_id": uuid.uuid4().hex}).json()["play"] == {"count": 0, "mttr_sec": None}


@pytest.mark.parametrize("more,status", [
    ({"equipment_id": "EQ-999"}, 404), ({"result": "failed"}, 422), ({"duration_sec": -1}, 422), ({"actions": []}, 422),
    ({"cause": "<script>"}, 422), ({"started_at": "2026-12-30T01:02:03"}, 422), ({"play_id": "x"}, 422), ({"incident_no": 0}, 422)])
def test_bad_input_is_rejected(client, play, more, status):
    assert client.post(URL, json=body(play[0], **more)).status_code == status


def test_real_equipment_data_is_untouched(client, play):
    counts = text("SELECT (SELECT count(*) FROM quality_event), (SELECT count(*) FROM drift_alarm), (SELECT count(*) FROM anomaly_result)")
    status = client.get("/equipment/EQ-002").json()["status"]
    with engine.connect() as conn:
        before = conn.execute(counts).one()
    client.post(URL, json=body(play[0]))
    with engine.connect() as conn:
        assert conn.execute(counts).one() == before
    assert client.get("/equipment/EQ-002").json()["status"] == status


def test_model_matches_schema_sql():
    """운영 DB는 create_all, 새 DB는 schema.sql이 만든다. 칸이 다르면 안 된다"""
    from models import FieldIncident
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT column_name, is_nullable FROM information_schema.columns WHERE table_name = 'field_incident'")).all()
    assert dict(map(tuple, rows)) == {c.name: "YES" if c.nullable else "NO" for c in FieldIncident.__table__.columns}
