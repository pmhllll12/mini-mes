"""
정비 추천: 열화 경보(drift_alarm)가 짧은 시간에 반복된 설비를 골라 정비를 추천하고, 사람이 승인/거절한다.

- 추천 여부는 규칙으로만 정한다 (같은 데이터면 같은 결과). 경보 1건마다 추천하면 승인할 사람이 다 볼 수 없어 반복을 기준으로 한다.
  기본값(6시간에 5건, 설비당 24시간에 1번)은 서버 30일 경보 703건을 재생해 하루 평균 약 1건이 되도록 정했다 (2026-12-23)
- 이유 문장은 LLM이 쓰되(write_llm_reasons), 실패하거나 숫자를 쓰면 고정 문장(template_reason)을 그대로 둔다.
  숫자는 화면이 evidence에서 직접 보여 준다 (12-23 서버에서 Gemini가 경보 중 값 17.76초를 "차이가 17.76초"라고 잘못 썼다).
  "조금", "많이" 같은 정도 표현도 코드가 정한다 (12-28 점검: 사이클타임 +19%는 "다소", +21%는 "많이"라고 썼다)
- 상태: pending(승인 대기) -> approved(승인) -> done(정비 완료) / pending -> rejected(거절) / pending -> expired(48시간 미처리).
  설비당 진행 중(pending, approved) 추천은 1건뿐이다 (DB 부분 유일 인덱스)
- 시뮬레이터 설비는 정비에 반응하지 않는다. 정비 효과가 아니라 추천 -> 승인 -> 기록 흐름을 다룬다
"""
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from sqlalchemy import func, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import DriftAlarm, MaintenanceRecommendation as Rec

WINDOW_HOURS = float(os.getenv("MAINT_WINDOW_HOURS", "6"))
MIN_ALARMS = int(os.getenv("MAINT_MIN_ALARMS", "5"))
COOLDOWN_HOURS = float(os.getenv("MAINT_COOLDOWN_HOURS", "24"))
EXPIRE_HOURS = float(os.getenv("MAINT_EXPIRE_HOURS", "48"))
BASELINE_DAYS = 7

log = logging.getLogger("uvicorn.error")

OPEN_STATUSES = ("pending", "approved")

MAINTENANCE_CSV_COLUMNS = [
    "recommendation_id", "equipment_id", "created_at", "window_start", "window_end", "alarm_count",
    "status", "reason", "decided_at", "decision_note", "completed_at",
]

# 경보가 켜져 있던 구간과, 그 전 7일 중 경보가 없던 구간의 생산실적을 비교한다.
# 사이클타임은 급변 이상 몇 건에 끌려가지 않게 중앙값을 쓴다
_ALARM_PRODUCTION_SQL = text("""
    SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY p.cycle_time_sec) AS cycle,
           sum(p.qty_defect)::float / nullif(sum(p.qty_good + p.qty_defect), 0) AS defect_rate
    FROM production_log p
    WHERE p.equipment_id = :eq AND p.ts >= :start AND p.ts <= :end
      AND EXISTS (SELECT 1 FROM drift_alarm a WHERE a.equipment_id = p.equipment_id AND a.raised_ts >= :start
                  AND p.ts >= a.raised_ts AND (a.cleared_ts IS NULL OR p.ts < a.cleared_ts))
""")
_BASELINE_PRODUCTION_SQL = text("""
    SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY p.cycle_time_sec) AS cycle,
           sum(p.qty_defect)::float / nullif(sum(p.qty_good + p.qty_defect), 0) AS defect_rate
    FROM production_log p
    WHERE p.equipment_id = :eq AND p.ts >= :start AND p.ts < :end
      AND NOT EXISTS (SELECT 1 FROM drift_alarm a WHERE a.equipment_id = p.equipment_id
                      AND p.ts >= a.raised_ts AND (a.cleared_ts IS NULL OR p.ts < a.cleared_ts))
""")


class MaintenanceStateError(Exception):
    """지금 상태에서 할 수 없는 처리 (이미 승인·거절된 추천 등)"""


def _round(value, digits: int) -> Optional[float]:
    return None if value is None else round(float(value), digits)


def build_evidence(db: Session, equipment_id: str, alarms: List[DriftAlarm], start: datetime, end: datetime) -> dict:
    during = db.execute(_ALARM_PRODUCTION_SQL, {"eq": equipment_id, "start": start, "end": end}).one()
    base = db.execute(_BASELINE_PRODUCTION_SQL,
                      {"eq": equipment_id, "start": start - timedelta(days=BASELINE_DAYS), "end": start}).one()
    alarm_sec = sum((min(a.cleared_ts or end, end) - a.raised_ts).total_seconds() for a in alarms)
    return {
        "alarm_count": len(alarms),
        "alarm_minutes": round(alarm_sec / 60, 1),
        "alarm_active": any(a.cleared_ts is None for a in alarms),
        "last_alarm_ts": max(a.raised_ts for a in alarms).isoformat(),
        "cycle_time_sec_alarm": _round(during.cycle, 2),
        "cycle_time_sec_baseline": _round(base.cycle, 2),
        "defect_rate_alarm": _round(during.defect_rate, 4),
        "defect_rate_baseline": _round(base.defect_rate, 4),
        "baseline_days": BASELINE_DAYS,
        "rule": {"window_hours": WINDOW_HOURS, "min_alarms": MIN_ALARMS, "cooldown_hours": COOLDOWN_HOURS},
    }


def template_reason(evidence: dict) -> str:
    """근거 수치만으로 만드는 고정 문장. 비교할 값이 없는 항목은 뺀다"""
    parts = [f"최근 {evidence['rule']['window_hours']:g}시간에 열화 경보가 {evidence['alarm_count']}번 울렸습니다"
             f"(합계 {evidence['alarm_minutes']:g}분)."]
    cycle, cycle_base = evidence["cycle_time_sec_alarm"], evidence["cycle_time_sec_baseline"]
    if cycle is not None and cycle_base:
        parts.append(f"경보 중 사이클타임은 {cycle:g}초로 평소 {cycle_base:g}초 대비 {(cycle / cycle_base - 1) * 100:+.0f}%입니다.")
    rate, rate_base = evidence["defect_rate_alarm"], evidence["defect_rate_baseline"]
    if rate is not None and rate_base is not None:
        parts.append(f"경보 중 불량률은 {rate * 100:.1f}%, 평소는 {rate_base * 100:.1f}%입니다.")
    parts.append("설비 점검을 추천합니다.")
    return " ".join(parts)


# 정도 표현 기준 (평소 대비 변화율): 첫 값 미만이면 "비슷", 둘째 값 미만이면 "조금", 그 이상이면 "많이".
# 문장을 일관되게 쓰기 위한 기준일 뿐 추천 여부에는 쓰지 않는다. 불량률은 값이 작아 비율이 크게 움직이므로 넓게 잡는다
CYCLE_DEGREES = (0.05, 0.15)
DEFECT_DEGREES = (0.2, 0.5)
# LLM이 마음대로 고르면 안 되는 정도 표현. 근거에 있는 "조금"·"많이"만 쓸 수 있다
DEGREE_WORDS = ("조금", "많이", "다소", "약간", "살짝", "소폭", "제법", "꽤", "상당", "크게", "대폭", "훨씬", "매우", "아주",
                "굉장", "급격", "현저", "확연", "눈에 띄", "두 배", "세 배", "절반")


def _degree(value: Optional[float], base: Optional[float], limits: tuple, up: str, down: str) -> Optional[str]:
    """평소 대비 변화를 나타내는 말의 앞부분 (예: "많이 길어졌"). 비교할 값이 없으면 None"""
    if value is None or not base:
        return None
    change = round(value / base - 1, 4)
    if abs(change) < limits[0]:
        return "비슷"
    return f"{'조금' if abs(change) < limits[1] else '많이'} {up if change > 0 else down}"


def degree_phrases(evidence: dict) -> dict:
    """LLM에 넘기는 변화 표현. 답에도 그대로 있어야 한다"""
    phrases = {
        "사이클타임": _degree(evidence["cycle_time_sec_alarm"], evidence["cycle_time_sec_baseline"], CYCLE_DEGREES,
                         "길어졌", "짧아졌"),
        "불량률": _degree(evidence["defect_rate_alarm"], evidence["defect_rate_baseline"], DEFECT_DEGREES,
                       "높아졌", "낮아졌"),
    }
    return {name: phrase for name, phrase in phrases.items() if phrase}


def reason_facts(phrases: dict) -> str:
    lines = ["- 최근 열화 경보가 짧은 시간에 반복해서 울렸습니다."]
    for name, phrase in phrases.items():
        lines.append(f"- 경보 중 {name}은 " + ("평소와 비슷했습니다." if phrase == "비슷" else f"평소보다 {phrase}습니다."))
    return "\n".join(lines)


REASON_SYSTEM_PROMPT = """너는 제조 현장의 정비 담당자에게 정비 추천 이유를 설명한다. 추천할지는 이미 규칙이 정했고, 너는 이유만 쓴다.

- 한국어 존댓말 2~3문장. 제목, 목록, 마크다운 없이 문장만 쓴다.
- 숫자를 쓰지 않는다. 수치는 화면이 따로 보여 준다. 방향과 정도만 말한다.
- 정도 표현은 근거에 있는 말을 그대로 쓴다. 예: 근거가 "많이 길어졌습니다"이면 "많이 길어졌고"로 쓴다. "다소", "약간", "상당히", "크게" 같은 다른 말로 바꾸거나 새로 붙이지 않는다.
- 고장 원인이나 교체할 부품을 추측하지 않는다. 정비하면 좋아진다고 단정하지 않는다.
- 평소와 비교해 무엇이 달라졌는지를 쉬운 말로 먼저 말한다. 근거에 있는 항목을 빠뜨리지 않는다."""

MAX_REASON_CHARS = 500


def llm_reason(provider, rec: Rec) -> Optional[str]:
    """LLM이 쓴 이유. 쓸 수 없는 답이면 None (끊긴 답, 너무 긴 답, 숫자가 들어간 답, 정도 표현이 근거와 다른 답)"""
    phrases = degree_phrases(rec.evidence)
    prompt = f"설비: {rec.equipment_id}\n근거:\n{reason_facts(phrases)}\n\n이 설비의 정비를 추천하는 이유를 써라."
    # max_rounds=0이면 도구 호출 없이 답변만 받는다
    result = provider.run(prompt, lambda name, args: (False, "도구를 쓸 수 없습니다"), 0)
    answer = " ".join(result.answer.split())
    if result.stop != "answer" or not answer or len(answer) > MAX_REASON_CHARS:
        log.warning("정비 추천 이유: 쓸 수 없는 답 (stop=%s, %d자)", result.stop, len(answer))
        return None
    if re.search(r"\d", answer.replace(rec.equipment_id, "")):
        log.warning("정비 추천 이유: 숫자가 들어간 답은 쓰지 않음")
        return None
    facts = " ".join(phrases.values())
    wrong = [w for w in DEGREE_WORDS if w in answer and w not in facts] + [p for p in phrases.values() if p not in answer]
    if wrong:
        log.warning("정비 추천 이유: 정도 표현이 근거와 다른 답은 쓰지 않음 (%s)", ", ".join(wrong))
        return None
    return answer


def write_llm_reasons(db: Session, recs: List[Rec], provider) -> None:
    """이미 저장된 추천의 고정 문장을 LLM 문장으로 바꾼다. LLM이 어떤 이유로 실패해도 추천은 그대로 남는다"""
    for rec in recs:
        try:
            answer = llm_reason(provider, rec)
        except Exception as e:  # 제공자 SDK마다 시간 초과 등의 예외 종류가 달라 모두 받는다
            log.warning("정비 추천 이유 작성 실패 (%s): %s", provider.name, type(e).__name__)
            continue
        if answer:
            rec.reason, rec.reason_source = answer, "llm"
            db.commit()


def expire_pending(db: Session, now: Optional[datetime] = None) -> int:
    """승인 대기로 EXPIRE_HOURS가 지난 추천을 만료 처리. 승인된 추천은 만료하지 않는다.
    예약 실행이 늦거나 멈춰도 지난 추천을 승인할 수 없도록 조회·처리 직전에도 부른다"""
    now = now or datetime.now(timezone.utc)
    count = db.execute(
        update(Rec).where(Rec.status == "pending", Rec.created_at <= now - timedelta(hours=EXPIRE_HOURS))
        .values(status="expired").execution_options(synchronize_session=False)
    ).rowcount
    db.commit()
    return count


def generate_recommendations(db: Session, equipment_ids: List[str], now: Optional[datetime] = None) -> List[Rec]:
    """규칙에 맞는 설비마다 추천 1건을 만든다. 여러 번 불러도 같은 설비에 겹쳐 만들지 않는다"""
    now = now or datetime.now(timezone.utc)
    expire_pending(db, now)
    created = []
    for eq_id in equipment_ids:
        mine = db.query(Rec).filter(Rec.equipment_id == eq_id)
        if mine.filter(Rec.status.in_(OPEN_STATUSES)).first():
            continue
        if mine.filter(Rec.created_at > now - timedelta(hours=COOLDOWN_HOURS)).first():
            continue

        start = now - timedelta(hours=WINDOW_HOURS)
        # 정비를 마친 뒤의 경보만 센다 (정비 전 경보로 다시 추천하지 않게)
        last_done = db.query(func.max(Rec.completed_at)).filter(Rec.equipment_id == eq_id).scalar()
        if last_done and last_done > start:
            start = last_done
        alarms = (
            db.query(DriftAlarm)
            .filter(DriftAlarm.equipment_id == eq_id, DriftAlarm.raised_ts >= start, DriftAlarm.raised_ts <= now)
            .all()
        )
        if len(alarms) < MIN_ALARMS:
            continue

        evidence = build_evidence(db, eq_id, alarms, start, now)
        rec = Rec(equipment_id=eq_id, created_at=now, window_start=start, window_end=now, alarm_count=len(alarms),
                  evidence=evidence, reason=template_reason(evidence), reason_source="template", status="pending")
        try:
            with db.begin_nested():
                db.add(rec)
        except IntegrityError as e:
            # 동시에 실행된 다른 요청이 먼저 만든 경우만 넘어간다
            if "uq_maintenance_recommendation_open" not in str(e.orig):
                raise
            continue
        created.append(rec)
    db.commit()
    return created


def list_recommendations(db: Session, equipment_ids: List[str], start: datetime, status: Optional[str] = None,
                         limit: Optional[int] = None) -> List[Rec]:
    """최신순. 진행 중(승인 대기·정비 전) 추천은 기간보다 오래됐어도 포함한다"""
    expire_pending(db)
    q = db.query(Rec).filter(
        Rec.equipment_id.in_(equipment_ids),
        (Rec.created_at >= start) | Rec.status.in_(OPEN_STATUSES),
    )
    if status:
        q = q.filter(Rec.status == status)
    q = q.order_by(Rec.created_at.desc(), Rec.recommendation_id.desc())
    return (q.limit(limit) if limit else q).all()


STATUS_LABEL = {"pending": "승인 대기", "approved": "승인됨", "rejected": "거절됨", "done": "정비 완료",
                "expired": "만료됨"}


def _transition(db: Session, recommendation_id: int, expected: str, **values) -> Optional[Rec]:
    """expected 상태일 때만 바꾼다. 두 사람이 동시에 눌러도 한 명만 성공한다. 없는 번호면 None"""
    expire_pending(db)
    changed = db.execute(
        update(Rec).where(Rec.recommendation_id == recommendation_id, Rec.status == expected).values(**values)
        .execution_options(synchronize_session=False)
    ).rowcount
    db.commit()
    rec = db.get(Rec, recommendation_id, populate_existing=True)
    if rec is not None and not changed:
        raise MaintenanceStateError(
            f"'{STATUS_LABEL[expected]}' 상태에서만 처리할 수 있습니다 (지금: {STATUS_LABEL[rec.status]})")
    return rec


def approve(db: Session, recommendation_id: int, note: Optional[str] = None) -> Optional[Rec]:
    return _transition(db, recommendation_id, "pending", status="approved", decision_note=note, decided_at=func.now())


def reject(db: Session, recommendation_id: int, note: str) -> Optional[Rec]:
    return _transition(db, recommendation_id, "pending", status="rejected", decision_note=note, decided_at=func.now())


def complete(db: Session, recommendation_id: int) -> Optional[Rec]:
    return _transition(db, recommendation_id, "approved", status="done", completed_at=func.now())
