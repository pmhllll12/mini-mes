from sqlalchemy import (
    LargeBinary, Column, String, Integer, Numeric, Boolean, Date, TIMESTAMP, BigInteger, ForeignKey, Float, SmallInteger, Text, text,
    CheckConstraint, Index, UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from database import Base
from machining_quality import SENSOR_COLUMNS


class Equipment(Base):
    __tablename__ = "equipment"

    equipment_id = Column(String(20), primary_key=True)
    name = Column(String(100), nullable=False)
    line_id = Column(String(20), nullable=False)
    status = Column(String(20), nullable=False, default="idle")
    created_at = Column(TIMESTAMP(timezone=True), server_default=text("now()"))


class ProductionLog(Base):
    __tablename__ = "production_log"

    log_id = Column(BigInteger, primary_key=True, autoincrement=True)
    equipment_id = Column(String(20), ForeignKey("equipment.equipment_id"), nullable=False)
    ts = Column(TIMESTAMP(timezone=True), server_default=text("now()"))
    qty_good = Column(Integer, default=0)
    qty_defect = Column(Integer, default=0)
    cycle_time_sec = Column(Numeric(10, 2))
    planned_time_sec = Column(Numeric(10, 2))


class QualityEvent(Base):
    __tablename__ = "quality_event"

    event_id = Column(BigInteger, primary_key=True, autoincrement=True)
    equipment_id = Column(String(20), ForeignKey("equipment.equipment_id"), nullable=False)
    production_log_id = Column(BigInteger, ForeignKey("production_log.log_id"), nullable=True)
    ts = Column(TIMESTAMP(timezone=True), server_default=text("now()"))
    defect_type = Column(String(50), nullable=False)
    severity = Column(String(10), default="low")
    note = Column(String)


class AnomalyResult(Base):
    __tablename__ = "anomaly_result"

    result_id = Column(BigInteger, primary_key=True, autoincrement=True)
    equipment_id = Column(String(20), ForeignKey("equipment.equipment_id"), nullable=False)
    ts = Column(TIMESTAMP(timezone=True), server_default=text("now()"))
    anomaly_score = Column(Numeric(10, 4), nullable=False)
    is_anomaly = Column(Boolean, default=False)


class DailyReport(Base):
    __tablename__ = "daily_report"

    report_date = Column(Date, primary_key=True)
    equipment_id = Column(String(20), ForeignKey("equipment.equipment_id"), primary_key=True)
    availability = Column(Numeric(6, 4), nullable=False)
    quality_rate = Column(Numeric(6, 4), nullable=False)
    oee = Column(Numeric(6, 4), nullable=False)
    total_qty = Column(Integer, nullable=False)
    total_defect = Column(Integer, nullable=False)
    top_defect_type = Column(String(50))
    top_defect_events = Column(Integer, nullable=False)
    top_defect_qty = Column(Integer, nullable=False)
    anomaly_scored = Column(Integer, nullable=False)
    anomaly_count = Column(Integer, nullable=False)
    drift_alarms = Column(Integer, nullable=False)
    drift_alarm_sec = Column(Numeric(12, 1), nullable=False)
    generated_at = Column(TIMESTAMP(timezone=True), server_default=text("now()"), nullable=False)


class DriftAlarm(Base):
    __tablename__ = "drift_alarm"

    alarm_id = Column(BigInteger, primary_key=True, autoincrement=True)
    equipment_id = Column(String(20), ForeignKey("equipment.equipment_id"), nullable=False)
    raised_ts = Column(TIMESTAMP(timezone=True), nullable=False)
    raised_score = Column(Numeric(10, 4), nullable=False)
    threshold = Column(Numeric(10, 4), nullable=False)
    cleared_ts = Column(TIMESTAMP(timezone=True))


class MaintenanceRecommendation(Base):
    """정비 추천 1건 (db/schema.sql과 같은 정의 - 운영 DB에서는 create_all이 이 테이블을 만든다)"""
    __tablename__ = "maintenance_recommendation"
    __table_args__ = (
        CheckConstraint("reason_source IN ('template', 'llm')"),
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'done', 'expired')"),
        Index("idx_maintenance_recommendation_equipment_created", "equipment_id", text("created_at DESC")),
        Index("uq_maintenance_recommendation_open", "equipment_id", unique=True,
              postgresql_where=text("status IN ('pending', 'approved')")),
    )

    recommendation_id = Column(BigInteger, primary_key=True, autoincrement=True)
    equipment_id = Column(String(20), ForeignKey("equipment.equipment_id"), nullable=False)
    created_at = Column(TIMESTAMP(timezone=True), server_default=text("now()"), nullable=False)
    window_start = Column(TIMESTAMP(timezone=True), nullable=False)
    window_end = Column(TIMESTAMP(timezone=True), nullable=False)
    alarm_count = Column(Integer, nullable=False)
    evidence = Column(JSONB, nullable=False)
    reason = Column(Text, nullable=False)
    reason_source = Column(String(10), nullable=False, server_default=text("'template'"))
    status = Column(String(10), nullable=False, server_default=text("'pending'"))
    decided_at = Column(TIMESTAMP(timezone=True))
    decision_note = Column(Text)
    completed_at = Column(TIMESTAMP(timezone=True))


class MaintenanceNotification(Base):
    """보낸 정비 추천 알림. 추천마다 종류별로 한 번만 보낸다 (운영 DB에서는 create_all이 이 테이블을 만든다)"""
    __tablename__ = "maintenance_notification"
    __table_args__ = (CheckConstraint("kind IN ('created', 'expiring')"),)

    recommendation_id = Column(BigInteger, ForeignKey("maintenance_recommendation.recommendation_id", ondelete="CASCADE"),
                               primary_key=True)
    kind = Column(String(10), primary_key=True)
    sent_at = Column(TIMESTAMP(timezone=True), server_default=text("now()"), nullable=False)


class FieldIncident(Base):
    """게임 현장 모드의 조치 이력 1건 (db/schema.sql과 같은 정의 - 운영 DB에서는 create_all이 이 테이블을 만든다)"""
    __tablename__ = "field_incident"
    __table_args__ = (
        CheckConstraint("duration_sec >= 0"),
        CheckConstraint("result IN ('first_try', 'retried')"),
        UniqueConstraint("play_id", "incident_no"),
    )

    incident_id = Column(BigInteger, primary_key=True, autoincrement=True)
    play_id = Column(String(32), nullable=False)
    incident_no = Column(Integer, nullable=False)
    equipment_id = Column(String(20), ForeignKey("equipment.equipment_id"), nullable=False)
    started_at = Column(TIMESTAMP(timezone=True), nullable=False)
    cause = Column(String(20), nullable=False)
    actions = Column(JSONB, nullable=False)
    duration_sec = Column(Numeric(10, 1), nullable=False)
    result = Column(String(10), nullable=False)
    availability = Column(Numeric(5, 1), nullable=False)
    quality = Column(Numeric(5, 1), nullable=False)
    created_at = Column(TIMESTAMP(timezone=True), server_default=text("now()"), nullable=False)


class RushScore(Base):
    """게임 3분 출동의 순위표 1건 (db/schema.sql과 같은 정의 - 운영 DB에서는 create_all이 이 테이블을 만든다)"""
    __tablename__ = "rush_score"
    __table_args__ = (
        CheckConstraint("score >= 0"),
        CheckConstraint("stars BETWEEN 0 AND 3"),
        CheckConstraint("solved >= 0"),
        CheckConstraint("first_try BETWEEN 0 AND solved"),
        CheckConstraint("best_combo >= 0"),
        CheckConstraint("end_reason IN ('time', 'down')"),
        Index("idx_rush_score_rank", "rules_version", text("score DESC"), "created_at"),
    )

    score_id = Column(BigInteger, primary_key=True, autoincrement=True)
    rush_id = Column(String(32), nullable=False, unique=True)
    nickname = Column(String(16), nullable=False)
    score = Column(Integer, nullable=False)
    stars = Column(SmallInteger, nullable=False)
    solved = Column(Integer, nullable=False)
    first_try = Column(Integer, nullable=False)
    best_combo = Column(Integer, nullable=False)
    mttr_sec = Column(Numeric(6, 1))
    end_reason = Column(String(10), nullable=False)
    rules_version = Column(SmallInteger, nullable=False)
    created_at = Column(TIMESTAMP(timezone=True), server_default=text("now()"), nullable=False)


class MachiningQualityRecord(Base):
    """정밀가공 품질보증 데이터셋(KAMP) 1건. 설비 테이블과 연결하지 않는 별도 도메인 (db/schema.sql 주석 참고)"""
    __tablename__ = "machining_quality_record"
    # schema.sql과 같은 제약·인덱스. 이미 운영 중인 DB(schema.sql이 다시 실행되지 않음)에서는 api 시작 시 create_all이
    # 이 테이블을 처음 만드는데, UNIQUE가 빠지면 적재 스크립트의 upsert(ON CONFLICT)가 실패한다
    __table_args__ = (
        UniqueConstraint("serial_no", "source_received_at", "pass_or_fail"),
        CheckConstraint("pass_or_fail IN (0, 1)"),
        Index("idx_machining_quality_record_received_at", "received_at"),
    )

    record_id = Column(BigInteger, primary_key=True, autoincrement=True)
    serial_no = Column(String(30), nullable=False)
    source_received_at = Column(TIMESTAMP(timezone=True), nullable=False)
    received_at = Column(TIMESTAMP(timezone=True), nullable=False)
    pass_or_fail = Column(SmallInteger, nullable=False)
    is_serial_conflict = Column(Boolean, nullable=False, server_default=text("false"))
    loaded_at = Column(TIMESTAMP(timezone=True), server_default=text("now()"), nullable=False)


# 센서 40열은 api/machining_quality.py의 대응표 그대로 (전부 단위 미상 원시값)
for _column in SENSOR_COLUMNS.values():
    setattr(MachiningQualityRecord, _column, Column(Float, nullable=False))


class MachiningPrediction(Base):
    """정밀가공 합격/불합격 배치 예측 (anomaly-worker/machining_predict.py가 씀, API는 읽기만). schema.sql과 같은 정의"""
    __tablename__ = "machining_prediction"
    __table_args__ = (
        CheckConstraint("fail_probability BETWEEN 0 AND 1"),
        CheckConstraint("predicted_fail IN (0, 1)"),
    )

    record_id = Column(BigInteger, ForeignKey("machining_quality_record.record_id", ondelete="CASCADE"), primary_key=True)
    fail_probability = Column(Float, nullable=False)
    predicted_fail = Column(SmallInteger, nullable=False)
    model_name = Column(String(40), nullable=False)
    threshold = Column(Float, nullable=False)
    trained_until = Column(TIMESTAMP(timezone=True), nullable=False)
    train_rows = Column(Integer, nullable=False)
    train_fail = Column(Integer, nullable=False)
    predicted_at = Column(TIMESTAMP(timezone=True), server_default=text("now()"), nullable=False)


class Inspection(Base):
    """비전 검사 1건 (db/schema.sql과 같은 정의). API가 pending으로 넣고 vision-worker가 판정 결과를 채운다"""
    __tablename__ = "inspection"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'done', 'error')"),
        Index("idx_inspection_equipment_ts", "equipment_id", text("ts DESC")),
        Index("idx_inspection_pending", "inspection_id", postgresql_where=text("status = 'pending'")),
    )

    inspection_id = Column(BigInteger, primary_key=True, autoincrement=True)
    equipment_id = Column(String(20), ForeignKey("equipment.equipment_id"), nullable=False)
    production_log_id = Column(BigInteger, ForeignKey("production_log.log_id"))
    product_type = Column(String(30), nullable=False)
    ts = Column(TIMESTAMP(timezone=True), server_default=text("now()"), nullable=False)
    source = Column(String(200))
    status = Column(String(10), nullable=False, server_default=text("'pending'"))
    anomaly_score = Column(Float)
    threshold = Column(Float)
    is_defect = Column(Boolean)
    defect_class = Column(String(50))
    detections = Column(JSONB)
    model_version = Column(String(100))
    error = Column(String)
    processed_at = Column(TIMESTAMP(timezone=True))
    quality_event_id = Column(BigInteger, ForeignKey("quality_event.event_id"))
    created_at = Column(TIMESTAMP(timezone=True), server_default=text("now()"), nullable=False)


class InspectionImage(Base):
    """검사 원본 이미지 (결과 테이블과 분리)"""
    __tablename__ = "inspection_image"

    inspection_id = Column(BigInteger, ForeignKey("inspection.inspection_id", ondelete="CASCADE"), primary_key=True)
    content_type = Column(String(30), nullable=False)
    data = Column(LargeBinary, nullable=False)
