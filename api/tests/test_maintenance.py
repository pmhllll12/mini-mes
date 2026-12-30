"""정비 추천. 실제 설비(시뮬레이터·워커가 쓰는 행)와 섞이지 않게 테스트 전용 설비를 만들어 쓴다"""
import csv
import io
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
import requests
from fastapi import HTTPException
from sqlalchemy import text

import main
import maintenance as maint
import maintenance_notify as notify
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
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)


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
    provider = FakeProvider(f"{EQ} 설비에서 경보가\n짧은 시간에 반복됐습니다.")
    monkeypatch.setattr(main, "get_nlq_provider", lambda requested, prompt: prompts.append(prompt) or provider)
    _alarms(db, datetime.now(timezone.utc), FIVE)
    [rec] = _generate(client)
    assert rec["reason"] == f"{EQ} 설비에서 경보가 짧은 시간에 반복됐습니다." and rec["reason_source"] == "llm"
    assert prompts == [maint.REASON_SYSTEM_PROMPT]
    [stored] = client.get(f"{BASE}?equipment_ids={EQ}").json()
    assert stored["reason_source"] == "llm"


@pytest.mark.parametrize("provider", [
    FakeProvider("경보가 5번 울렸습니다."),  # 근거에 있는 숫자라도 뜻을 틀리게 쓸 수 있어 받지 않는다
    FakeProvider("경보가 반복", stop="max_tokens"),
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


WEBHOOK = "https://discord.invalid/api/webhooks/1/secret-token"


@pytest.fixture()
def discord(monkeypatch):
    """보낸 메시지를 모으는 가짜 Discord. status를 바꾸거나 error를 넣어 실패를 흉내 낸다"""
    class Fake:
        sent, status, error = [], 204, None

    fake = Fake()
    fake.sent = []

    def post(url, json, timeout):
        assert url == WEBHOOK
        if fake.error:
            raise fake.error
        fake.sent.append(json)
        res = requests.Response()
        res.status_code = fake.status
        return res
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", WEBHOOK)
    monkeypatch.setenv("MES_PUBLIC_URL", "https://mes.example/")
    monkeypatch.setattr(notify.requests, "post", post)
    return fake


def test_new_recommendation_is_notified_once(client, db, discord):
    _alarms(db, datetime.now(timezone.utc), FIVE)
    [rec] = _generate(client)
    assert _generate(client) == []
    [message] = discord.sent
    [embed] = message["embeds"]
    assert embed["title"] == f"정비 추천 · {EQ} 테스트 설비"
    assert rec["reason"] in embed["description"] and embed["url"] == "https://mes.example/maintenance"
    assert message["allowed_mentions"] == {"parse": []}


def test_reminder_is_sent_once_before_expiry(db, discord):
    rid = _add_rec(db, 0, "pending")
    created = db.get(models.MaintenanceRecommendation, rid).created_at
    for hours in (0, 35, 36.5, 37.5, 47):
        notify.notify_pending(db, [EQ], created + timedelta(hours=hours))
    titles = [m["embeds"][0]["title"] for m in discord.sent]
    assert titles == [f"정비 추천 · {EQ} 테스트 설비", f"정비 추천 만료 약 12시간 전 · {EQ} 테스트 설비"]


def test_reminder_is_not_delayed_when_hourly_run_is_slightly_early(db, discord):
    rid = _add_rec(db, 0, "pending")
    created = db.get(models.MaintenanceRecommendation, rid).created_at
    notify.notify_pending(db, [EQ], created)
    # 만료 12시간 전 실행이 1초 일러도 다음 시간으로 밀리지 않는다 (12-30 서버에서 1시간 늦은 사례)
    assert notify.notify_pending(db, [EQ], created + timedelta(hours=36, seconds=-1)) == 1
    assert "만료 약 12시간 전" in discord.sent[-1]["embeds"][0]["title"]


@pytest.mark.parametrize("status", ["approved", "rejected", "done", "expired"])
def test_handled_recommendation_is_not_notified(db, discord, status):
    _add_rec(db, 40, status)
    assert notify.notify_pending(db, [EQ]) == 0 and discord.sent == []


@pytest.mark.parametrize("status,error", [(429, None), (204, requests.ConnectionError(f"failed: {WEBHOOK}"))])
def test_failed_notification_keeps_recommendation_and_retries(client, db, discord, caplog, status, error):
    _alarms(db, datetime.now(timezone.utc), FIVE)
    discord.status, discord.error = status, error
    [rec] = _generate(client)
    assert rec["status"] == "pending"
    assert "발송 실패" in caplog.text and "secret-token" not in caplog.text
    discord.sent, discord.status, discord.error = [], 204, None
    _generate(client)
    _generate(client)
    assert len(discord.sent) == 1


def test_concurrent_runs_send_only_one(db, discord, monkeypatch):
    _add_rec(db, 0, "pending")
    fast_post = notify.requests.post

    def slow_post(*args, **kwargs):
        time.sleep(0.5)  # 두 실행이 발송 구간에서 겹치게
        return fast_post(*args, **kwargs)
    monkeypatch.setattr(notify.requests, "post", slow_post)

    def run(_):
        with SessionLocal() as session:
            return notify.notify_pending(session, [EQ])
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(run, range(2))) == [0, 1]
    assert len(discord.sent) == 1


def test_no_webhook_sends_nothing(client, db, discord, monkeypatch):
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "")
    _alarms(db, datetime.now(timezone.utc), FIVE)
    assert len(_generate(client)) == 1 and discord.sent == []


def test_message_shows_evidence_and_deadline():
    created = datetime(2026, 12, 26, 13, 5, tzinfo=timezone.utc)
    rec = models.MaintenanceRecommendation(
        equipment_id=EQ, created_at=created, alarm_count=5, reason="이유",
        evidence={"cycle_time_sec_alarm": 18.24, "cycle_time_sec_baseline": 15.05,
                  "defect_rate_alarm": 0.069, "defect_rate_baseline": 0.0331})
    [embed] = notify.build_message(rec, "설비", "created", created)["embeds"]
    assert [f["value"] for f in embed["fields"]] == ["5번", "18.24초 (평소 15.05초)", "6.9% (평소 3.3%)", "12-28 22:05"]
    assert "url" not in embed


def _evidence(cycle=None, cycle_base=None, defect=None, defect_base=None):
    return {"cycle_time_sec_alarm": cycle, "cycle_time_sec_baseline": cycle_base,
            "defect_rate_alarm": defect, "defect_rate_baseline": defect_base}


@pytest.mark.parametrize("evidence,expected", [
    # 12-28 점검에서 "다소"·"많이"로 갈렸던 두 추천 (+19%, +21%)
    (_evidence(9.52, 8.02, 0.0543, 0.0333), ["많이 길어졌", "많이 높아졌"]),
    (_evidence(9.74, 8.02, 0.0839, 0.0341), ["많이 길어졌", "많이 높아졌"]),
    (_evidence(11, 10, 0.039, 0.03), ["조금 길어졌", "조금 높아졌"]),
    (_evidence(11.5, 10, 0.045, 0.03), ["많이 길어졌", "많이 높아졌"]),  # 경계값은 "많이"
    (_evidence(10.4, 10, 0.03, 0.03), ["비슷", "비슷"]),
    (_evidence(9, 10, 0.01, 0.03), ["조금 짧아졌", "많이 낮아졌"]),
    (_evidence(9, None, 0.01, 0), []),
])
def test_degree_words_come_from_numbers(evidence, expected):
    assert list(maint.degree_phrases(evidence).values()) == expected


@pytest.mark.parametrize("answer,ok", [
    ("사이클타임이 평소보다 많이 길어졌고 불량률도 조금 높아졌습니다. 점검을 추천합니다.", True),
    ("사이클타임이 평소보다 다소 길어졌고 불량률도 조금 높아졌습니다.", False),
    ("사이클타임이 평소보다 조금 길어졌고 불량률도 많이 높아졌습니다.", False),  # 서로 바뀜
    ("사이클타임이 평소보다 많이 길어졌습니다.", False),  # 불량률이 빠짐
    ("경보가 매우 잦았고 사이클타임이 많이 길어졌으며 불량률이 조금 높아졌습니다.", False),
])
def test_llm_answer_must_keep_degree_words(answer, ok):
    prompts = []

    class Provider(FakeProvider):
        def run(self, user_text, run_tool, max_rounds):
            prompts.append(user_text)
            return super().run(user_text, run_tool, max_rounds)
    rec = models.MaintenanceRecommendation(equipment_id="EQ-002", evidence=_evidence(12, 10, 0.04, 0.03))
    assert maint.llm_reason(Provider(answer), rec) == (answer if ok else None)
    assert "많이 길어졌습니다" in prompts[0] and not any(c.isdigit() for c in prompts[0].replace("EQ-002", ""))
