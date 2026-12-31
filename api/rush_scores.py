"""
게임(factory-game) 3분 출동의 순위표. 점수는 게임 서버가 계산해 보내고, 여기서는 저장하고 순위만 낸다.

- 순위는 같은 점수 규칙(rules_version)끼리, 이름마다 가장 높은 기록 하나로 낸다. 동점이면 먼저 세운 기록이 위
- 이번 주는 KST 월요일 00:00부터
"""
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from models import RushScore as Row
from report import KST


def week_start(now: Optional[datetime] = None) -> datetime:
    today = (now or datetime.now(timezone.utc)).astimezone(KST).replace(hour=0, minute=0, second=0, microsecond=0)
    return today - timedelta(days=today.weekday())


def save(db: Session, values: dict) -> Row:
    """같은 출동이면 먼저 저장된 것을 그대로 둔다 (다시 보내거나 다른 이름으로 또 등록해도 한 줄)"""
    db.execute(insert(Row).values(**values).on_conflict_do_nothing(index_elements=["rush_id"]))
    db.commit()
    return db.query(Row).filter_by(rush_id=values["rush_id"]).one()


def board(db: Session, rules_version: int, period: str, rush_id: Optional[str], limit: int, now: Optional[datetime] = None) -> dict:
    """상위 limit명과, rush_id를 등록한 이름의 순위(me). 그 기간에 기록이 없으면 me는 None"""
    query = db.query(Row).filter(Row.rules_version == rules_version)
    if period == "week":
        query = query.filter(Row.created_at >= week_start(now))
    order = (Row.score.desc(), Row.created_at, Row.score_id)
    best = query.distinct(Row.nickname).order_by(Row.nickname, *order).subquery()
    ranked = db.query(best, func.row_number().over(order_by=(best.c.score.desc(), best.c.created_at, best.c.score_id)).label("rank")).subquery()
    me = None
    if rush_id is not None:
        name = db.query(Row.nickname).filter_by(rush_id=rush_id).scalar()
        me = db.query(ranked).filter(ranked.c.nickname == name).first()
    return {"period": period, "players": db.query(func.count()).select_from(ranked).scalar(),
            "items": db.query(ranked).order_by(ranked.c.rank).limit(limit).all(), "me": me}
