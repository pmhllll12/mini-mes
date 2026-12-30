"""
게임(factory-game) 현장 모드의 조치 이력. 게임 서버가 보낸 것을 저장하고 이력과 평균 조치 시간(MTTR)을 돌려준다.

가상 이벤트라 실제 설비 통계(OEE·이상탐지·정비 추천)는 이 테이블을 읽지 않는다.
"""
from typing import Optional

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from models import FieldIncident as Row


def save(db: Session, values: dict) -> Row:
    """같은 판의 같은 번호면 먼저 저장된 것을 그대로 둔다 (게임이 응답을 못 받고 다시 보내도 한 줄)"""
    db.execute(insert(Row).values(**values).on_conflict_do_nothing(index_elements=["play_id", "incident_no"]))
    db.commit()
    return db.query(Row).filter_by(play_id=values["play_id"], incident_no=values["incident_no"]).one()


def _mttr(db: Session, play_id: Optional[str] = None) -> dict:
    query = db.query(func.count(), func.avg(Row.duration_sec))
    if play_id is not None:
        query = query.filter(Row.play_id == play_id)
    count, mean = query.one()
    return {"count": count, "mttr_sec": None if mean is None else round(float(mean), 1)}


def history(db: Session, play_id: Optional[str], limit: int) -> dict:
    """목록은 play_id를 아는 판의 것만. 전체는 평균과 건수만 알려 준다"""
    items = []
    if play_id is not None:
        items = db.query(Row).filter_by(play_id=play_id).order_by(Row.incident_no.desc()).limit(limit).all()
    return {"items": items, "play": _mttr(db, play_id) if play_id is not None else None, "all": _mttr(db)}
