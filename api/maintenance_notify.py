"""
정비 추천 Discord 알림: 승인 대기 추천이 새로 생겼을 때(created), 만료가 가까울 때(expiring) 한 번씩 보낸다.

- 매시간 도는 추천 생성(POST /maintenance-recommendations/generate) 끝에 부른다
- 보낸 기록은 maintenance_notification에 남겨 같은 알림을 두 번 보내지 않는다. 실패하면 기록이 없으므로 다음 실행 때 다시 보낸다
- DISCORD_WEBHOOK_URL이 없으면 아무것도 하지 않는다. 웹훅 URL은 비밀값이라 로그에 남기지 않는다
"""
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import List, Optional

import requests
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from maintenance import EXPIRE_HOURS
from models import Equipment, MaintenanceNotification as Sent, MaintenanceRecommendation as Rec
from report import KST

REMIND_HOURS = float(os.getenv("MAINT_REMIND_HOURS", "12"))
# 추천도 알림도 매시 같은 분에 실행되어 몇 초 차이로 기준을 못 넘기면 1시간 늦어지므로 여유를 둔다
REMIND_MARGIN = timedelta(minutes=5)
TIMEOUT_SEC = 10
COLORS = {"created": 0x2F6FDE, "expiring": 0xE67E22}

log = logging.getLogger("uvicorn.error")


def build_message(rec: Rec, equipment_name: str, kind: str, now: datetime, public_url: str = "") -> dict:
    expires = rec.created_at + timedelta(hours=EXPIRE_HOURS)
    hours_left = max(1, round((expires - now).total_seconds() / 3600))
    title = "정비 추천" if kind == "created" else f"정비 추천 만료 약 {hours_left}시간 전"
    ev = rec.evidence
    fields = [("열화 경보", f"{rec.alarm_count}번")]
    if ev.get("cycle_time_sec_alarm") is not None and ev.get("cycle_time_sec_baseline") is not None:
        fields.append(("경보 중 사이클타임", f"{ev['cycle_time_sec_alarm']:g}초 (평소 {ev['cycle_time_sec_baseline']:g}초)"))
    if ev.get("defect_rate_alarm") is not None and ev.get("defect_rate_baseline") is not None:
        fields.append(("경보 중 불량률", f"{ev['defect_rate_alarm'] * 100:.1f}% (평소 {ev['defect_rate_baseline'] * 100:.1f}%)"))
    fields.append(("처리 기한", expires.astimezone(KST).strftime("%m-%d %H:%M")))
    embed = {
        "title": f"{title} · {rec.equipment_id} {equipment_name}",
        "description": rec.reason,
        "color": COLORS[kind],
        "fields": [{"name": n, "value": v, "inline": True} for n, v in fields],
    }
    if public_url:
        link = f"{public_url.rstrip('/')}/maintenance"
        embed["url"] = link
        embed["description"] += f"\n\n[승인·거절하러 가기]({link})"
    # LLM이 쓴 문장이 들어가므로 멘션(@everyone 등)은 모두 끈다
    return {"embeds": [embed], "allowed_mentions": {"parse": []}}


def _send(url: str, message: dict) -> bool:
    try:
        res = requests.post(url, json=message, timeout=TIMEOUT_SEC)
    except requests.RequestException as e:  # 예외 문구에는 웹훅 URL이 들어가므로 종류만 남긴다
        log.warning("정비 추천 알림 발송 실패: %s", type(e).__name__)
        return False
    if not res.ok:
        log.warning("정비 추천 알림 발송 실패: HTTP %s", res.status_code)
    return res.ok


def notify_pending(db: Session, equipment_ids: List[str], now: Optional[datetime] = None) -> int:
    """승인 대기 추천 중 아직 알리지 않은 것을 보내고 보낸 건수를 돌려준다. 발송 실패는 예외로 올리지 않는다"""
    url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    if not url:
        return 0
    now = now or datetime.now(timezone.utc)
    pending = [r[0] for r in db.query(Rec.recommendation_id).filter(
        Rec.equipment_id.in_(equipment_ids), Rec.status == "pending").order_by(Rec.recommendation_id)]
    sent = 0
    for rec_id in pending:
        rec, name = (db.query(Rec, Equipment.name).join(Equipment, Equipment.equipment_id == Rec.equipment_id)
                     .filter(Rec.recommendation_id == rec_id).populate_existing().one())
        if rec.status != "pending":  # 앞 알림을 보내는 사이 처리된 추천
            continue
        left = rec.created_at + timedelta(hours=EXPIRE_HOURS) - now
        kind = "expiring" if left <= timedelta(hours=REMIND_HOURS) + REMIND_MARGIN else "created"
        # 기록을 먼저 넣고 발송에 성공해야 커밋한다. 동시에 실행된 다른 요청은 이 행을 기다렸다가 건너뛴다
        claimed = db.execute(insert(Sent).values(recommendation_id=rec_id, kind=kind)
                             .on_conflict_do_nothing().returning(Sent.kind)).first()
        if claimed and _send(url, build_message(rec, name, kind, now, os.getenv("MES_PUBLIC_URL", ""))):
            db.commit()
            sent += 1
        else:
            db.rollback()
    return sent
