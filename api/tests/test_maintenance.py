"""정비 추천. 실제 설비(시뮬레이터·워커가 쓰는 행)와 섞이지 않게 테스트 전용 설비를 만들어 쓴다"""
import csv
import io
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import text

import main
import maintenance as maint
import models
from database import SessionLocal, engine
from nlq_providers import NLQResult

EQ = "EQ-TEST-MNT"
BASE = "/maintenance-recommendations"


@pytest.fixture(autouse=True)
def equipment(cleanup_test_rows):
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO equipment (equipment_id, name, line_id) VALUES (:e, '테스트 설비', 'LINE-T')"), {"e": EQ})
    try:
        yield
    finally:
        with engine.begin() as conn:
            for table in ("maintenance_recommendation", "drift_alarm", "production_log", "equipment"):
                conn.execute(text(f"DELETE FROM {table} WHERE equipment_id = :e"), {"e": EQ})


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    """개발 PC에 키가 있어도 테스트가 실제 LLM을 부르지 않게 한다"""
    def unavailable(requested, system_prompt=None):
        raise HTTPException(status_code=503, detail="LLM 없음")
    monkeypatch.setattr(main, "get_nlq_provider", unavailable)


class FakeProvider:
    name = "fake"

    def __init__(self, answer="", stop="answer", error=None):
        self.answer, self.stop, self.error = answer, stop, error

    def run(self, user_text, run_tool, max_rounds):
        assert max_rounds == 0
        if self.error:
            raise self.error
        return NLQResult(self.name, "fake-1", self.answer, self.stop)


@pytest.fixture()
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _alarms(db, now, minutes_ago, duration=10):
    for m in minutes_ago:
        raised = now - timedelta(minutes=m)
        db.add(models.DriftAlarm(equipment_id=EQ, raised_ts=raised, raised_score=1.2, threshold=1.0,
                                 cleared_ts=raised + timedelta(minutes=duration)))
    db.commit()


FIVE = [300, 240, 180, 120, 60]


def _generate(client):
    res = client.post(f"{BASE}/generate?equipment_ids={EQ}")
    assert res.status_code == 200
    return res.json()


def test_four_alarms_or_old_alarms_are_not_enough(client, db):
    now = datetime.now(timezone.utc)
    _alarms(db, now, FIVE[1:] + [400, 500])  # 6시간 안에는 4건
    assert _generate(client) == []


def test_five_alarms_create_one_recommendation(client, db):
    _alarms(db, datetime.now(timezone.utc), FIVE)
    [rec] = _generate(client)
    assert rec["status"] == "pending" and rec["alarm_count"] == 5 and rec["reason_source"] == "template"
    assert rec["evidence"]["alarm_minutes"] == 50
    assert "5번" in rec["reason"]
    # 생산실적이 없으면 비교 문장을 빼고도 만들어진다
    assert rec["evidence"]["cycle_time_sec_alarm"] is None and "사이클타임" not in rec["reason"]
    assert _generate(client) == []  # 진행 중인 추천이 있으면 다시 만들지 않음


def test_evidence_compares_alarm_period_with_normal_period(client, db):
    now = datetime.now(timezone.utc)
    _alarms(db, now, FIVE)
    for minutes, cycle, defect in ((295, 15, 10), (235, 15, 10), (200, 99, 50), (60 * 24, 12, 3), (60 * 48, 12, 3)):
        db.add(models.ProductionLog(equipment_id=EQ, ts=now - timedelta(minutes=minutes), cycle_time_sec=cycle,
                                    qty_good=100 - defect, qty_defect=defect, planned_time_sec=60))
    db.commit()
    [rec] = _generate(client)
    ev = rec["evidence"]
    # 경보 사이(200분 전)의 값은 어느 쪽에도 들어가지 않는다
    assert (ev["cycle_time_sec_alarm"], ev["cycle_time_sec_baseline"]) == (15, 12)
    assert (ev["defect_rate_alarm"], ev["defect_rate_baseline"]) == (0.1, 0.03)
    assert "+25%" in rec["reason"]


def test_approve_then_complete(client, db):
    _alarms(db, datetime.now(timezone.utc), FIVE)
    rid = _generate(client)[0]["recommendation_id"]
    assert client.post(f"{BASE}/{rid}/complete").status_code == 409  # 승인 전 완료 불가

    approved = client.post(f"{BASE}/{rid}/approve")  # 본문 없이도 가능
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved" and approved.json()["decided_at"]
    assert client.post(f"{BASE}/{rid}/reject", json={"note": "늦음"}).status_code == 409

    done = client.post(f"{BASE}/{rid}/complete").json()
    assert done["status"] == "done" and done["completed_at"]


def test_reject_requires_reason(client, db):
    _alarms(db, datetime.now(timezone.utc), FIVE)
    rid = _generate(client)[0]["recommendation_id"]
    assert client.post(f"{BASE}/{rid}/reject", json={"note": "  "}).status_code == 422
    rejected = client.post(f"{BASE}/{rid}/reject", json={"note": "어제 점검함"}).json()
    assert rejected["status"] == "rejected" and rejected["decision_note"] == "어제 점검함"
    assert _generate(client) == []  # 24시간 안에는 다시 추천하지 않음


def test_recommends_again_after_cooldown_counting_only_alarms_after_completion(db):
    now = datetime.now(timezone.utc)
    completed = now - timedelta(minutes=150)
    db.add(models.MaintenanceRecommendation(
        equipment_id=EQ, created_at=now - timedelta(hours=30), window_start=now - timedelta(hours=36),
        window_end=now - timedelta(hours=30), alarm_count=5, evidence={}, reason="이전", status="done",
        completed_at=completed))
    _alarms(db, now, FIVE)
    assert maint.generate_recommendations(db, [EQ], now) == []  # 완료 뒤 경보는 2건뿐

    _alarms(db, now, [140, 100, 80], duration=5)
    [rec] = maint.generate_recommendations(db, [EQ], now)
    assert rec.alarm_count == 5 and rec.window_start == completed


def test_list_filters_and_csv(client, db):
    now = datetime.now(timezone.utc)
    common = dict(equipment_id=EQ, window_start=now, window_end=now, alarm_count=5, evidence={}, reason="r")
    db.add_all([
        models.MaintenanceRecommendation(created_at=now - timedelta(days=60), status="rejected", **common),
        models.MaintenanceRecommendation(created_at=now - timedelta(days=50), status="approved", **common),
        models.MaintenanceRecommendation(created_at=now - timedelta(days=2), status="done", **common),
    ])
    db.commit()
    url = f"{BASE}?equipment_ids={EQ}&days=30"
    # 오래됐어도 정비 전인 건은 남고, 끝난 건은 기간으로 걸러진다
    assert [r["status"] for r in client.get(url).json()] == ["done", "approved"]
    assert [r["status"] for r in client.get(url + "&status=done").json()] == ["done"]
    rows = list(csv.DictReader(io.StringIO(client.get(url + "&format=csv").text)))
    assert [r["status"] for r in rows] == ["done", "approved"]


def test_database_allows_only_one_open_recommendation(db):
    now = datetime.now(timezone.utc)
    common = dict(equipment_id=EQ, window_start=now, window_end=now, alarm_count=5, evidence={}, reason="r")
    db.add(models.MaintenanceRecommendation(status="approved", **common))
    db.commit()
    db.add(models.MaintenanceRecommendation(status="pending", **common))
    with pytest.raises(maint.IntegrityError, match="uq_maintenance_recommendation_open"):
        db.commit()
    db.rollback()


def test_unknown_recommendation_is_404(client):
    assert client.post(f"{BASE}/999999999/approve").status_code == 404


def test_llm_reason_replaces_template(client, db, monkeypatch):
    prompts = []
    provider = FakeProvider(f"{EQ} 설비에서 6시간 동안\n경보가 5번 반복됐습니다. 제품 1개당 시간을 봐 주세요.")
    monkeypatch.setattr(main, "get_nlq_provider", lambda requested, prompt: prompts.append(prompt) or provider)
    _alarms(db, datetime.now(timezone.utc), FIVE)
    [rec] = _generate(client)
    assert rec["reason"] == f"{EQ} 설비에서 6시간 동안 경보가 5번 반복됐습니다. 제품 1개당 시간을 봐 주세요." and rec["reason_source"] == "llm"
    assert prompts == [maint.REASON_SYSTEM_PROMPT]
    [stored] = client.get(f"{BASE}?equipment_ids={EQ}").json()
    assert stored["reason_source"] == "llm"


@pytest.mark.parametrize("provider", [
    FakeProvider("경보가 5번 울렸고 고장 확률은 87%입니다."),  # 근거에 없는 숫자
    FakeProvider("경보가 5번 울렸고 불량이 11개 늘었습니다."),
    FakeProvider("경보가 5번", stop="max_tokens"),
    FakeProvider(""),
    FakeProvider("가" * 501),
    FakeProvider(error=TimeoutError()),
])
def test_unusable_llm_answer_keeps_template(client, db, monkeypatch, provider):
    monkeypatch.setattr(main, "get_nlq_provider", lambda requested, prompt: provider)
    _alarms(db, datetime.now(timezone.utc), FIVE)
    [rec] = _generate(client)
    assert rec["reason_source"] == "template" and "설비 점검을 추천합니다" in rec["reason"]


def _add_rec(db, hours_ago, status):
    now = datetime.now(timezone.utc)
    rec = models.MaintenanceRecommendation(equipment_id=EQ, created_at=now - timedelta(hours=hours_ago), window_start=now,
                                           window_end=now, alarm_count=5, evidence={}, reason="r", status=status)
    db.add(rec)
    db.commit()
    return rec.recommendation_id


def test_pending_expires_after_48_hours_and_can_be_recommended_again(client, db):
    rid = _add_rec(db, 49, "pending")
    res = client.post(f"{BASE}/{rid}/approve")
    assert res.status_code == 409 and "만료" in res.json()["detail"]
    _alarms(db, datetime.now(timezone.utc), FIVE)
    assert len(_generate(client)) == 1


@pytest.mark.parametrize("hours,status", [(47, "pending"), (49, "approved")])
def test_recent_or_approved_recommendation_does_not_expire(client, db, hours, status):
    _add_rec(db, hours, status)
    assert [r["status"] for r in client.get(f"{BASE}?equipment_ids={EQ}").json()] == [status]


def test_maintenance_page(client):
    res = client.get("/maintenance")
    assert res.status_code == 200 and "__" not in res.text
    assert 'href="/maintenance"' in client.get("/chat").text
    assert 'href="/maintenance"' in client.get("/inspect").text
