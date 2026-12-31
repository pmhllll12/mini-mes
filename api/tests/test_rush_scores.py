"""게임 3분 출동 순위표: 저장, 중복 방지, 이름마다 최고 기록, 이번 주, 점수 규칙 구분"""
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from database import engine
from rush_scores import week_start

URL, RULES = "/rush-scores", 997        # 실제 기록과 섞이지 않는 규칙 번호


@pytest.fixture(autouse=True)
def clean():
    yield
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM rush_score WHERE rules_version IN (997, 998)"))


def body(name="공장장", score=3000, **more):
    return {"rush_id": uuid.uuid4().hex, "nickname": name, "score": score, "stars": 2, "solved": 15, "first_try": 12, "best_combo": 6,
            "mttr_sec": 7.5, "end_reason": "time", "rules_version": RULES, **more}


def post(client, *args, **more):
    r = client.post(URL, json=body(*args, **more))
    assert r.status_code == 201, r.text
    return r.json()


def board(client, **params):
    r = client.get(URL, params={"rules_version": RULES, **params})
    assert r.status_code == 200, r.text
    return r.json()


def set_time(row, when):
    with engine.begin() as conn:
        conn.execute(text("UPDATE rush_score SET created_at = :t WHERE score_id = :i"), {"t": when, "i": row["score_id"]})


def test_best_per_name_and_ties(client):
    first = post(client, "가나", 3000)
    post(client, "다라", 5000)
    low = post(client, "다라", 100)
    post(client, "마바", 3000)
    out = board(client, rush_id=low["rush_id"])
    assert [(i["rank"], i["nickname"], i["score"]) for i in out["items"]] == [(1, "다라", 5000), (2, "가나", 3000), (3, "마바", 3000)]
    assert out["players"] == 3 and out["me"]["rank"] == 1 and out["me"]["score"] == 5000
    assert "rush_id" not in out["items"][0] and board(client)["me"] is None
    short = board(client, limit=1, rush_id=first["rush_id"])
    assert len(short["items"]) == 1 and short["me"]["rank"] == 2 and short["players"] == 3      # 목록 밖이어도 내 순위는 나온다


def test_resend_keeps_the_first(client):
    sent = body("처음", 1000)
    first = client.post(URL, json=sent).json()
    again = client.post(URL, json={**sent, "nickname": "나중", "score": 9999})
    assert again.status_code == 201 and again.json() == first and board(client)["players"] == 1


def test_week_and_rules_are_separate(client):
    old, new = post(client, "가나", 9000), post(client, "가나", 2000)
    set_time(old, "2026-01-05T00:00:00+09:00")
    post(client, "다라", 8000, rules_version=998)
    week = board(client, period="week", rush_id=old["rush_id"])
    assert [i["score"] for i in week["items"]] == [2000] and week["me"]["score"] == 2000
    assert [i["score"] for i in board(client)["items"]] == [9000]
    set_time(new, "2026-01-05T00:00:00+09:00")
    assert board(client, period="week", rush_id=old["rush_id"]) == {"period": "week", "players": 0, "items": [], "me": None}


@pytest.mark.parametrize("now,start", [
    ("2027-01-03T14:59:59", "2026-12-27T15:00:00"),      # KST 일요일 23:59:59
    ("2027-01-03T15:00:00", "2027-01-03T15:00:00")])     # KST 월요일 00:00
def test_week_starts_on_monday_kst(now, start):
    utc = [datetime.fromisoformat(t).replace(tzinfo=timezone.utc) for t in (now, start)]
    assert week_start(utc[0]) == utc[1]


@pytest.mark.parametrize("more", [
    {"nickname": "x"}, {"nickname": "<b>이름</b>"}, {"nickname": "가" * 17}, {"nickname": "가나\n"}, {"score": -1}, {"stars": 4},
    {"first_try": 16}, {"end_reason": "quit"}, {"rush_id": "x"}, {"rules_version": 0}])
def test_bad_input_is_rejected(client, more):
    assert client.post(URL, json=body(**more)).status_code == 422


def test_nothing_solved_has_no_mttr(client):
    assert post(client, solved=0, first_try=0, best_combo=0, score=0, stars=0, mttr_sec=None, end_reason="down")["mttr_sec"] is None


def test_model_matches_schema_sql():
    """운영 DB는 create_all, 새 DB는 schema.sql이 만든다. 칸이 다르면 안 된다"""
    from models import RushScore
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT column_name, is_nullable FROM information_schema.columns WHERE table_name = 'rush_score'")).all()
    assert dict(map(tuple, rows)) == {c.name: "YES" if c.nullable else "NO" for c in RushScore.__table__.columns}
