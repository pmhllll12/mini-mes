import csv
import html
import io
import json
import logging
import os
import time
from dataclasses import asdict
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from typing import List, Literal, Optional

from fastapi import FastAPI, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
from sqlalchemy import func
from sqlalchemy.orm import Session

from database import get_db, engine, Base
import models
import schemas
from oee import calculate_oee
from quality import calculate_defect_summary
from anomaly import DRIFT_ALARM_CSV_COLUMNS, list_drift_alarms, summarize_anomalies
import machining_quality_query as mqq
import field_incidents
import inspection as insp
import maintenance as maint
import maintenance_notify
import rag
import rush_scores
from embedders import EmbedderUnavailable, get_embedder, search_models
from report import REPORT_COLUMNS, build_daily_report, load_daily_reports, save_daily_report, yesterday_kst
from nlq_providers import SYSTEM_PROMPT, ClaudeProvider, GeminiProvider, NLQProviderError, OpenAICompatProvider, user_message
from nlq_quota import DailyQuota
from nlq_tools import TOOL_NAMES, ToolError, execute_tool

# 로컬 개발 편의를 위해 앱 시작 시 테이블 자동 생성
# (운영에서는 schema.sql / 마이그레이션 도구를 통해 관리)
Base.metadata.create_all(bind=engine)

# metrics 모듈은 import 시점(REGISTRY.register)에 곧바로 DB를 조회하므로,
# 테이블이 만들어지는 create_all 이후에 import해야 한다.
from metrics import HTTP_REQUEST_COUNT, HTTP_REQUEST_LATENCY, NLQ_REQUESTS, NLQ_TOOL_CALLS, http_labels  # noqa: E402

app = FastAPI(title="mini-mes", version="0.1.0")
log = logging.getLogger("uvicorn.error")


@app.middleware("http")
async def prometheus_http_middleware(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    duration = time.perf_counter() - start

    method, path = http_labels(request.scope)
    HTTP_REQUEST_COUNT.labels(method, path, response.status_code).inc()
    HTTP_REQUEST_LATENCY.labels(method, path).observe(duration)
    return response


@app.get("/metrics")
def metrics_endpoint():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


# 설비 status 규칙:
# - 생산실적 수신 시 qty_good+qty_defect > 0 이면 running, 0이면 stopped로 갱신한다.
# - 마지막 생산실적 이후 STALE_MINUTES 이상 새 데이터가 없으면 조회 시점에 stopped로 간주한다.
# - 생산실적이 한 번도 없었던 설비는 시드 상태(idle)를 그대로 보여준다.
STALE_MINUTES = 5


@app.get("/health")
def health():
    return {"status": "ok"}


def _effective_status(stored_status: str, last_log_ts: Optional[datetime]) -> str:
    if last_log_ts is not None and datetime.now(timezone.utc) - last_log_ts > timedelta(minutes=STALE_MINUTES):
        return "stopped"
    return stored_status


# ---------- 설비 ----------

@app.get("/equipment", response_model=List[schemas.EquipmentStatus])
def list_equipment(db: Session = Depends(get_db)):
    equipments = db.query(models.Equipment).all()
    latest_ts_by_equipment = dict(
        db.query(models.ProductionLog.equipment_id, func.max(models.ProductionLog.ts))
        .group_by(models.ProductionLog.equipment_id)
        .all()
    )
    return [
        schemas.EquipmentStatus(
            equipment_id=eq.equipment_id,
            name=eq.name,
            line_id=eq.line_id,
            status=_effective_status(eq.status, latest_ts_by_equipment.get(eq.equipment_id)),
        )
        for eq in equipments
    ]


@app.get("/equipment/{equipment_id}", response_model=schemas.EquipmentStatus)
def get_equipment(equipment_id: str, db: Session = Depends(get_db)):
    eq = db.query(models.Equipment).filter_by(equipment_id=equipment_id).first()
    if not eq:
        raise HTTPException(status_code=404, detail="equipment not found")

    last_log_ts = (
        db.query(func.max(models.ProductionLog.ts))
        .filter(models.ProductionLog.equipment_id == equipment_id)
        .scalar()
    )
    return schemas.EquipmentStatus(
        equipment_id=eq.equipment_id,
        name=eq.name,
        line_id=eq.line_id,
        status=_effective_status(eq.status, last_log_ts),
    )


# ---------- 생산실적 수집 (설비/시뮬레이터가 호출) ----------

@app.post("/production-logs", response_model=schemas.ProductionLogOut, status_code=201)
def create_production_log(payload: schemas.ProductionLogIn, db: Session = Depends(get_db)):
    eq = db.query(models.Equipment).filter_by(equipment_id=payload.equipment_id).first()
    if not eq:
        raise HTTPException(status_code=404, detail="unknown equipment_id")

    log = models.ProductionLog(**payload.model_dump())
    db.add(log)

    eq.status = "running" if (payload.qty_good + payload.qty_defect) > 0 else "stopped"

    db.commit()
    db.refresh(log)
    return log


# ---------- 품질 이벤트 수집 ----------

@app.post("/quality-events", response_model=schemas.QualityEventOut, status_code=201)
def create_quality_event(payload: schemas.QualityEventIn, db: Session = Depends(get_db)):
    eq = db.query(models.Equipment).filter_by(equipment_id=payload.equipment_id).first()
    if not eq:
        raise HTTPException(status_code=404, detail="unknown equipment_id")

    if payload.production_log_id is not None:
        log = db.query(models.ProductionLog).filter_by(log_id=payload.production_log_id).first()
        if not log:
            raise HTTPException(status_code=404, detail="unknown production_log_id")
        if log.equipment_id != payload.equipment_id:
            raise HTTPException(
                status_code=400,
                detail="production_log_id belongs to a different equipment_id",
            )

    event = models.QualityEvent(**payload.model_dump())
    db.add(event)
    db.commit()
    db.refresh(event)
    return event


@app.get("/quality/defect-summary", response_model=List[schemas.DefectSummary])
def get_defect_summary(
    equipment_ids: Optional[List[str]] = Query(
        None, description="비워두면 등록된 모든 설비를 대상으로 함"
    ),
    hours: int = 24,
    db: Session = Depends(get_db),
):
    """설비별·불량유형별 불량 집계.

    quality_event.production_log_id로 production_log와 연결하여,
    불량유형(defect_type)별 이벤트 건수와 실제 불량 수량(qty_defect) 합을 함께 보여준다.
    """
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=hours)
    return calculate_defect_summary(db, equipment_ids, start, end)


# ---------- 집계 (가동률/생산실적 조회) ----------

@app.get("/equipment/{equipment_id}/oee", response_model=schemas.OeeResponse)
def get_oee(
    equipment_id: str,
    hours: int = 24,
    db: Session = Depends(get_db),
):
    """최근 N시간(기본 24시간) 동안의 가동률(OEE) 계산"""
    eq = db.query(models.Equipment).filter_by(equipment_id=equipment_id).first()
    if not eq:
        raise HTTPException(status_code=404, detail="unknown equipment_id")

    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=hours)
    return calculate_oee(db, equipment_id, start, end)


def _resolve_equipment_ids(db: Session, equipment_ids: Optional[List[str]]) -> List[str]:
    """equipment_ids가 없으면(=None) 등록된 전체 설비를 대상으로 한다.
    현장에서 '설비 하나하나 따로 뽑아야 했던' 불편함을 없애는 핵심 지점.
    """
    if equipment_ids:
        return equipment_ids
    return [row.equipment_id for row in db.query(models.Equipment.equipment_id).all()]


@app.get("/oee", response_model=List[schemas.OeeResponse])
def get_oee_bulk(
    equipment_ids: Optional[List[str]] = Query(
        None, description="비워두면 등록된 모든 설비를 대상으로 함 (?equipment_ids=EQ-001&equipment_ids=EQ-002)"
    ),
    hours: int = 24,
    db: Session = Depends(get_db),
):
    """여러 설비(또는 전체 설비)의 가동률을 한 번에 조회.
    기존에는 설비마다 화면을 따로 열어 뽑아야 했던 것을 한 번의 호출로 해결.
    """
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=hours)

    targets = _resolve_equipment_ids(db, equipment_ids)
    if not targets:
        raise HTTPException(status_code=404, detail="no equipment registered")

    return [calculate_oee(db, eq_id, start, end) for eq_id in targets]


# ---------- 이상탐지 결과 조회 (anomaly-worker가 기록) ----------

@app.get("/anomalies", response_model=List[schemas.AnomalySummary])
def get_anomalies(
    equipment_ids: Optional[List[str]] = Query(
        None, description="비워두면 등록된 모든 설비를 대상으로 함 (?equipment_ids=EQ-001&equipment_ids=EQ-002)"
    ),
    hours: int = 24,
    db: Session = Depends(get_db),
):
    """여러 설비(또는 전체 설비)의 최근 N시간 이상탐지 결과를 한 번에 조회 (/oee와 같은 방식)"""
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=hours)

    targets = _resolve_equipment_ids(db, equipment_ids)
    if not targets:
        raise HTTPException(status_code=404, detail="no equipment registered")

    return summarize_anomalies(db, targets, start, end)


@app.get("/drift-alarms", response_model=List[schemas.DriftAlarmOut])
def get_drift_alarms(
    equipment_ids: Optional[List[str]] = Query(
        None, description="비워두면 등록된 모든 설비를 대상으로 함 (?equipment_ids=EQ-001&equipment_ids=EQ-002)"
    ),
    hours: int = 24,
    format: str = Query("json", pattern="^(json|csv)$", description="csv면 바로 내려받기"),
    db: Session = Depends(get_db),
):
    """최근 N시간과 겹치는 열화 경보 이력 (anomaly-worker가 drift_alarm에 기록).
    진행 중인 경보는 cleared_ts가 null, active가 true.
    """
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=hours)

    targets = _resolve_equipment_ids(db, equipment_ids)
    if not targets:
        raise HTTPException(status_code=404, detail="no equipment registered")

    alarms = list_drift_alarms(db, targets, start, end)
    if format == "json":
        return alarms

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(DRIFT_ALARM_CSV_COLUMNS)
    for a in alarms:
        writer.writerow([
            v.isoformat() if isinstance(v, datetime) else ("" if v is None else v)
            for v in (a[c] for c in DRIFT_ALARM_CSV_COLUMNS)
        ])
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=drift_alarms_{start.date()}_{end.date()}.csv"},
    )


# ---------- 게임 현장 모드의 조치 이력 (가상 이벤트, 실제 설비 통계와 섞지 않는다) ----------

@app.post("/field-incidents", response_model=schemas.FieldIncidentOut, status_code=201)
def create_field_incident(payload: schemas.FieldIncidentIn, db: Session = Depends(get_db)):
    """게임 서버가 클러스터 안에서 부른다 (공개 주소의 POST는 basic-auth). 같은 이상을 다시 보내면 처음 저장한 것을 돌려준다"""
    if not db.query(models.Equipment).filter_by(equipment_id=payload.equipment_id).first():
        raise HTTPException(status_code=404, detail="unknown equipment_id")
    return field_incidents.save(db, payload.model_dump())


@app.get("/field-incidents", response_model=schemas.FieldHistoryOut)
def get_field_incidents(
    play_id: Optional[str] = Query(None, pattern="^[0-9a-f]{32}$", description="비우면 목록 없이 전체 평균만"),
    limit: int = Query(10, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """한 판의 최근 조치 이력과 평균 조치 시간(MTTR). all은 모든 판의 평균"""
    return field_incidents.history(db, play_id, limit)


# ---------- 게임 3분 출동의 순위표 ----------

@app.post("/rush-scores", response_model=schemas.RushScoreOut, status_code=201)
def create_rush_score(payload: schemas.RushScoreIn, db: Session = Depends(get_db)):
    """게임 서버가 클러스터 안에서 부른다 (공개 주소의 POST는 basic-auth). 같은 출동을 다시 보내면 처음 저장한 것을 돌려준다"""
    return rush_scores.save(db, payload.model_dump())


@app.get("/rush-scores", response_model=schemas.RushBoardOut)
def get_rush_scores(
    rules_version: int = Query(..., ge=1, le=1000, description="점수 규칙 번호. 같은 규칙끼리만 순위를 낸다"),
    period: Literal["all", "week"] = Query("all", description="week는 KST 월요일 00:00부터"),
    rush_id: Optional[str] = Query(None, pattern="^[0-9a-f]{32}$", description="이 출동을 등록한 이름의 순위를 me로 받는다"),
    limit: int = Query(10, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """3분 출동 순위. 이름마다 최고 기록 하나, 동점이면 먼저 세운 기록이 위"""
    return rush_scores.board(db, rules_version, period, rush_id, limit)


# ---------- 정비 추천 (규칙이 추천, 사람이 승인/거절) ----------

@app.post("/maintenance-recommendations/generate", response_model=List[schemas.MaintenanceRecommendationOut])
def generate_maintenance_recommendations(
    equipment_ids: Optional[List[str]] = Query(None, description="비워두면 등록된 모든 설비를 대상으로 함"),
    db: Session = Depends(get_db),
):
    """열화 경보가 반복된 설비의 정비 추천을 만들고, 이번에 새로 만든 것만 돌려준다 (없으면 빈 목록).
    진행 중인 추천이 있거나 최근에 추천한 설비는 건너뛰므로 여러 번 불러도 안전하다.
    이유는 LLM이 쓰고, LLM 설정이 없거나 실패하면 고정 문장을 쓴다. 설비당 하루 1건 이하라 방문자 질문 상한(NLQ_DAILY_LIMIT)에는 넣지 않는다.
    승인 대기 추천은 새로 생겼을 때와 만료가 가까울 때 Discord로 알린다 (DISCORD_WEBHOOK_URL이 있을 때만).
    """
    targets = _resolve_equipment_ids(db, equipment_ids)
    recs = maint.generate_recommendations(db, targets)
    if recs:
        try:
            provider = get_nlq_provider(None, maint.REASON_SYSTEM_PROMPT)
        except HTTPException as e:
            log.info("정비 추천 이유는 고정 문장 사용: %s", e.detail)
        else:
            maint.write_llm_reasons(db, recs, provider)
    maintenance_notify.notify_pending(db, targets)
    return recs


@app.get("/maintenance-recommendations", response_model=List[schemas.MaintenanceRecommendationOut])
def get_maintenance_recommendations(
    equipment_ids: Optional[List[str]] = Query(None, description="비워두면 등록된 모든 설비를 대상으로 함"),
    status: Optional[str] = Query(None, pattern="^(pending|approved|rejected|done|expired)$"),
    days: int = Query(30, ge=1, le=366),
    limit: int = Query(100, ge=1, le=500, description="json만 적용 (csv는 기간 전체)"),
    format: str = Query("json", pattern="^(json|csv)$", description="csv면 바로 내려받기"),
    db: Session = Depends(get_db),
):
    """최근 N일 정비 추천, 최신순. 진행 중(pending, approved)인 추천은 기간보다 오래됐어도 포함"""
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=days)
    rows = maint.list_recommendations(db, _resolve_equipment_ids(db, equipment_ids), start, status,
                                      limit if format == "json" else None)
    if format == "json":
        return rows

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(maint.MAINTENANCE_CSV_COLUMNS)
    for r in rows:
        writer.writerow([
            v.isoformat() if isinstance(v, datetime) else ("" if v is None else v)
            for v in (getattr(r, c) for c in maint.MAINTENANCE_CSV_COLUMNS)
        ])
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=maintenance_{start.date()}_{end.date()}.csv"},
    )


def _maintenance_action(action, *args):
    try:
        rec = action(*args)
    except maint.MaintenanceStateError as e:
        raise HTTPException(status_code=409, detail=str(e))
    if rec is None:
        raise HTTPException(status_code=404, detail="maintenance recommendation not found")
    return rec


@app.post("/maintenance-recommendations/{recommendation_id}/approve", response_model=schemas.MaintenanceRecommendationOut)
def approve_maintenance(recommendation_id: int, payload: Optional[schemas.MaintenanceApproveIn] = None,
                        db: Session = Depends(get_db)):
    """승인 대기 중인 추천을 승인 (메모는 선택)"""
    return _maintenance_action(maint.approve, db, recommendation_id, payload.note if payload else None)


@app.post("/maintenance-recommendations/{recommendation_id}/reject", response_model=schemas.MaintenanceRecommendationOut)
def reject_maintenance(recommendation_id: int, payload: schemas.MaintenanceRejectIn, db: Session = Depends(get_db)):
    """승인 대기 중인 추천을 거절 (사유 필수)"""
    return _maintenance_action(maint.reject, db, recommendation_id, payload.note)


@app.post("/maintenance-recommendations/{recommendation_id}/complete", response_model=schemas.MaintenanceRecommendationOut)
def complete_maintenance(recommendation_id: int, db: Session = Depends(get_db)):
    """승인된 정비를 마쳤다고 표시. 이후 추천은 이 시각 뒤의 경보만 센다"""
    return _maintenance_action(maint.complete, db, recommendation_id)


# ---------- 비전 검사 (판정은 vision-worker) ----------

@app.post("/inspections", response_model=schemas.InspectionOut, status_code=202)
def create_inspection(
    equipment_id: str = Form(...),
    product_type: str = Form(..., description="모델 종류: metal_nut, screw(이상탐지) / steel_surface(불량 유형 탐지)"),
    file: UploadFile = File(..., description="검사 이미지 (png, jpeg, bmp, 기본 최대 5MB)"),
    production_log_id: Optional[int] = Form(None),
    ts: Optional[datetime] = Form(None, description="촬영 시각 (시간대 포함 ISO 8601, 생략 시 지금)"),
    source: Optional[str] = Form(None, description="이미지 출처 (공개 데이터셋 원본 경로 등)"),
    db: Session = Depends(get_db),
):
    """검사 이미지를 접수한다 (202). 판정은 vision-worker가 비동기로 하며, GET /inspections/{id}로 결과 확인.
    불량으로 판정되면 워커가 품질 이벤트를 만들고 quality_event_id에 연결한다."""
    data = file.file.read(insp.MAX_IMAGE_BYTES + 1)
    try:
        return insp.create_inspection(db, equipment_id=equipment_id, product_type=product_type, data=data,
                                      production_log_id=production_log_id, ts=ts, source=source)
    except insp.InspectionInputError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))


@app.get("/inspections", response_model=List[schemas.InspectionOut])
def get_inspections(
    equipment_ids: Optional[List[str]] = Query(
        None, description="비워두면 등록된 모든 설비를 대상으로 함 (?equipment_ids=EQ-001&equipment_ids=EQ-002)"
    ),
    hours: int = Query(24, ge=1, le=24 * 31),
    status: Optional[str] = Query(None, pattern="^(pending|done|error)$"),
    is_defect: Optional[bool] = None,
    product_type: Optional[str] = None,
    limit: int = Query(100, ge=1, le=insp.MAX_LIST, description="json만 적용 (csv는 기간 전체)"),
    format: str = Query("json", pattern="^(json|csv)$", description="csv면 바로 내려받기"),
    db: Session = Depends(get_db),
):
    """최근 N시간(촬영 시각 기준) 검사 목록, 최신순"""
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=hours)
    targets = _resolve_equipment_ids(db, equipment_ids)
    if not targets:
        raise HTTPException(status_code=404, detail="no equipment registered")
    rows = insp.list_inspections(db, targets, start, end, status=status, is_defect=is_defect,
                                 product_type=product_type, limit=limit if format == "json" else None)
    if format == "json":
        return rows

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(insp.INSPECTION_CSV_COLUMNS)
    for r in rows:
        writer.writerow([
            v.isoformat() if isinstance(v, datetime) else ("" if v is None else v)
            for v in (getattr(r, c) for c in insp.INSPECTION_CSV_COLUMNS)
        ])
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=inspections_{start.date()}_{end.date()}.csv"},
    )


@app.get("/inspections/{inspection_id}", response_model=schemas.InspectionOut)
def get_inspection(inspection_id: int, db: Session = Depends(get_db)):
    row = db.get(models.Inspection, inspection_id)
    if not row:
        raise HTTPException(status_code=404, detail="inspection not found")
    return row


@app.get("/inspections/{inspection_id}/image")
def get_inspection_image(inspection_id: int, db: Session = Depends(get_db)):
    found = insp.get_image(db, inspection_id)
    if not found:
        raise HTTPException(status_code=404, detail="inspection image not found")
    content_type, data = found
    return Response(content=data, media_type=content_type)


# ---------- RAG 문서 검색 (가상 작업표준서·조치 기준·원인분석 보고서) ----------

@app.get("/rag/search", response_model=schemas.RagSearchOut)
def rag_search(
    q: str = Query(..., min_length=1, max_length=500, description="검색 질문 (한국어·영어)"),
    k: int = Query(5, ge=1, le=20),
    product_type: Optional[str] = Query(None, description="이 제품 문서 + 공통 문서만 (metal_nut, screw, steel_surface)"),
    defect_class: Optional[str] = Query(None, description="이 불량 유형 문서 + 유형 없는 문서만"),
    doc_type: Optional[List[str]] = Query(None, description="sop / action / rca_report (여러 개 가능)"),
    model: Optional[str] = Query(None, description="임베딩 모델 (비우면 기본, RAG_SEARCH_MODELS에 있는 것만)"),
):
    """문서 조각을 의미 검색한다. 문서는 load_rag_corpus.py로 적재 (docs/rag-corpus/, 모두 가상 문서)"""
    allowed = search_models()
    name = model or allowed[0]
    if name not in allowed:
        raise HTTPException(status_code=400, detail=f"model must be one of {allowed}")
    if doc_type and not set(doc_type) <= set(rag.DOC_TYPES):
        raise HTTPException(status_code=400, detail=f"doc_type must be in {list(rag.DOC_TYPES)}")
    try:
        embedder = get_embedder(name)
        with engine.connect() as conn:
            hits = rag.search(conn, embedder, q, k, product_type=product_type, defect_class=defect_class,
                              doc_types=doc_type)
            indexed = rag.indexed_chunks(conn, embedder.name)
    except EmbedderUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    return {"model": embedder.name, "query": q, "indexed_chunks": indexed,
            "results": [vars(h) for h in hits]}


# ---------- 정밀가공 품질 (KAMP 데이터셋, 설비 테이블과 별도 도메인) ----------

@app.get("/machining-quality", response_model=schemas.MachiningQualityListOut)
def get_machining_quality(
    start: Optional[datetime] = Query(None, description="received_at 시작 (생략 시 처음부터)"),
    end: Optional[datetime] = Query(None, description="received_at 끝 (생략 시 지금, 지금보다 늦으면 지금으로 자름)"),
    pass_or_fail: Optional[int] = Query(None, ge=0, le=1, description="1=불합격(불량), 0=합격, 생략 시 전체"),
    include_serial_conflict: bool = Query(True, description="false면 SerialNo 중복 행(라벨 노이즈 가능성) 제외"),
    include_constant: bool = Query(False, description="true면 전 행 같은 값인 센서 열 13개도 포함"),
    limit: int = Query(500, ge=1, le=5000, description="json 최대 건수 (csv는 제한 없음)"),
    format: str = Query("json", pattern="^(json|csv)$", description="csv면 바로 내려받기"),
    db: Session = Depends(get_db),
):
    """가공 1건 단위 센서 요약 + 합격/불합격 판정. 재생 적재 중이면 아직 도착하지 않은(미래 시각) 행은 보이지 않는다"""
    start, end = mqq.resolve_range(start, end)
    if start and start > end:
        raise HTTPException(status_code=400, detail="start가 end(또는 지금)보다 늦습니다")

    total, rows = mqq.list_records(
        db, start, end, pass_or_fail, include_serial_conflict, limit if format == "json" else None
    )
    if format == "json":
        records = [mqq.record_to_dict(r, include_constant) for r in rows]
        return {"total": total, "returned": len(records), "truncated": total > len(records), "records": records}

    columns = mqq.csv_columns(include_constant)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(columns)
    for r in rows:
        writer.writerow([
            v.isoformat() if isinstance(v, datetime) else v for v in (getattr(r, c) for c in columns)
        ])
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=machining_quality_{end.date()}.csv"},
    )


@app.get("/machining-quality/summary", response_model=schemas.MachiningQualitySummaryOut)
def get_machining_quality_summary(
    start: Optional[datetime] = Query(None, description="received_at 시작 (생략 시 처음부터)"),
    end: Optional[datetime] = Query(None, description="received_at 끝 (생략 시 지금)"),
    bucket: str = Query("day", pattern="^(hour|day)$", description="불합격률 집계 단위 (KST)"),
    include_serial_conflict: bool = Query(True, description="false면 SerialNo 중복 행 제외"),
    db: Session = Depends(get_db),
):
    """기간 전체·시간/일별 불합격률과 합격/불합격 그룹의 센서 평균 비교 (상수 열 제외, 차이가 큰 순).
    prediction: 배치 예측(anomaly-worker/machining_predict.py)이 있으면 학습 기간 이후 행의 예측 vs 실제 판정"""
    start, end = mqq.resolve_range(start, end)
    if start and start > end:
        raise HTTPException(status_code=400, detail="start가 end(또는 지금)보다 늦습니다")
    return mqq.summarize(db, start, end, bucket, include_serial_conflict)


# ---------- 자연어 질의 (LLM function calling) ----------

NLQ_MAX_ROUNDS = int(os.getenv("NLQ_MAX_ROUNDS", "3"))
NLQ_TIMEOUT_SEC = float(os.getenv("NLQ_TIMEOUT_SEC", "60"))
# 공개 서버용 남용 방지 - 하루 질문 수 상한(0이면 없음), 허용 제공자(쉼표 구분, 비우면 전부)
NLQ_QUOTA = DailyQuota(int(os.getenv("NLQ_DAILY_LIMIT", "0") or 0))


def get_nlq_provider(requested: Optional[str], system_prompt: str = SYSTEM_PROMPT):
    """요청의 provider > 환경변수 NLQ_PROVIDER > 설정된 제공자(claude, gemini, openai_compat 순).
    설정이 없으면 503 - 자연어 질의만 비활성이고 다른 API는 영향 없음.
    openai_compat(로컬 Ollama 등)은 키 대신 OPENAI_COMPAT_BASE_URL·OPENAI_COMPAT_MODEL로 설정 (키는 선택)."""
    configured = {
        "claude": os.getenv("ANTHROPIC_API_KEY", "").strip(),
        "gemini": os.getenv("GEMINI_API_KEY", "").strip(),
        "openai_compat": os.getenv("OPENAI_COMPAT_BASE_URL", "").strip() and os.getenv("OPENAI_COMPAT_MODEL", "").strip(),
    }
    name = requested or os.getenv("NLQ_PROVIDER", "").strip().lower() or next((p for p in configured if configured[p]), None)
    if name is None:
        raise HTTPException(status_code=503, detail="자연어 질의 비활성: ANTHROPIC_API_KEY, GEMINI_API_KEY 또는 OPENAI_COMPAT_BASE_URL·OPENAI_COMPAT_MODEL을 설정하세요")
    if name not in configured:
        raise HTTPException(status_code=400, detail=f"알 수 없는 provider: {name} (claude, gemini, openai_compat)")
    allowed = [p.strip() for p in os.getenv("NLQ_ALLOWED_PROVIDERS", "").split(",") if p.strip()]
    if allowed and name not in allowed:
        raise HTTPException(status_code=403, detail=f"이 서버에서 허용하지 않는 provider: {name} (허용: {', '.join(allowed)})")
    if not configured[name]:
        raise HTTPException(status_code=503, detail=f"자연어 질의 비활성: {name} 설정이 없습니다")
    if name == "claude":
        return ClaudeProvider(configured[name], os.getenv("CLAUDE_MODEL") or "claude-opus-5", NLQ_TIMEOUT_SEC,
                              system_prompt=system_prompt)
    if name == "openai_compat":
        return OpenAICompatProvider(os.getenv("OPENAI_COMPAT_BASE_URL").strip(), os.getenv("OPENAI_COMPAT_MODEL").strip(),
                                    NLQ_TIMEOUT_SEC, api_key=os.getenv("OPENAI_COMPAT_API_KEY", "").strip(),
                                    system_prompt=system_prompt)
    return GeminiProvider(configured[name], os.getenv("GEMINI_MODEL") or "gemini-flash-latest", NLQ_TIMEOUT_SEC,
                          system_prompt=system_prompt)


@app.post("/query", response_model=schemas.QueryOut)
def natural_language_query(payload: schemas.QueryIn, db: Session = Depends(get_db)):
    """자연어 질문 -> LLM이 읽기 전용 도구(설비 목록, OEE, 불량 집계, 이상탐지)를 골라 호출 -> 답변.
    응답에 호출한 도구·인자·결과를 함께 담아 답변의 근거를 확인할 수 있게 한다.
    """
    provider = get_nlq_provider(payload.provider)
    if not NLQ_QUOTA.try_acquire():
        q = NLQ_QUOTA.status()
        raise HTTPException(status_code=429, detail=f"오늘 자연어 질의 한도({q['limit']}회)를 모두 사용했습니다. "
                                                    f"{q['resets_at']:%m-%d %H:%M} KST에 초기화됩니다")

    def run_tool(name: str, args: dict):
        label = name if name in TOOL_NAMES else "unknown"
        try:
            result = execute_tool(db, name, args)
        except ToolError as e:
            NLQ_TOOL_CALLS.labels(provider.name, label, "false").inc()
            return False, str(e)
        NLQ_TOOL_CALLS.labels(provider.name, label, "true").inc()
        return True, result

    try:
        result = provider.run(user_message(payload.question), run_tool, NLQ_MAX_ROUNDS)
    except NLQProviderError as e:
        # 답을 못 준 질문은 하루 상한에서 빼 준다 (제공자 503 과부하 등으로 방문자 몫이 줄지 않게).
        # 반복 재시도 남용은 앞단 rateLimit(IP당)이 막는다
        NLQ_QUOTA.release()
        NLQ_REQUESTS.labels(provider.name, "error").inc()
        log.warning("자연어 질의 제공자 오류 (%s): %s", provider.name, e)
        # 제공자 한도 초과는 429 (잠시 뒤 다시 시도), 그 밖은 503.
        # 502는 쓰지 않는다 - Cloudflare가 origin의 502/504를 자체 오류 페이지로 바꿔 detail이 사라진다
        raise HTTPException(status_code=429 if e.status == 429 else 503, detail=str(e))
    NLQ_REQUESTS.labels(provider.name, result.stop).inc()
    return asdict(result)


@app.get("/query/quota", response_model=schemas.QueryQuotaOut)
def natural_language_query_quota():
    """오늘(KST) 자연어 질의 사용량. limit·remaining이 null이면 상한 없음"""
    return NLQ_QUOTA.status()


def game_link(url: str) -> str:
    """AI 공장장 게임(factory-game/)으로 가는 메뉴 링크. 게임을 배포하지 않은 환경에서는 빈 문자열이라 메뉴에 안 보인다"""
    url = url.strip()
    return f'<a href="{html.escape(url)}">AI 공장장 게임</a>' if url.startswith(("https://", "http://")) else ""


GAME_LINK = game_link(os.getenv("GAME_PUBLIC_URL", ""))

# 채팅 화면 - /query를 부르는 정적 페이지. 대시보드 링크는 배포 환경마다 달라 GRAFANA_PUBLIC_URL로 받는다
CHAT_HTML = (Path(__file__).parent / "static" / "chat.html").read_text(encoding="utf-8").replace(
    "__GRAFANA_URL__", os.getenv("GRAFANA_PUBLIC_URL", "").strip() or "http://localhost:3000").replace("__GAME_LINK__", GAME_LINK)


# 채팅 화면 보조 파일(intro.css·intro.js 인트로 애니메이션)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/chat")


@app.get("/chat", response_class=HTMLResponse, include_in_schema=False)
def chat_page():
    return CHAT_HTML


# 비전검사 화면 - 이미지 업로드(POST /inspections) → 판정 폴링 → 원본 위에 박스 표시, 최근 검사 목록.
# 제품 종류는 API가 받는 값(INSPECTION_PRODUCT_TYPES)을 그대로 넣는다
INSPECT_HTML = (Path(__file__).parent / "static" / "inspect.html").read_text(encoding="utf-8").replace(
    "__GRAFANA_URL__", os.getenv("GRAFANA_PUBLIC_URL", "").strip() or "http://localhost:3000").replace("__GAME_LINK__", GAME_LINK)


@app.get("/inspect", response_class=HTMLResponse, include_in_schema=False)
def inspect_page():
    return INSPECT_HTML.replace("__PRODUCT_TYPES__", json.dumps(insp.product_types()))


# 정비 추천 화면 - 추천 카드(근거·승인·거절·완료)와 지난 이력. 규칙 값은 서버 설정을 그대로 보여 준다
MAINTENANCE_HTML = (Path(__file__).parent / "static" / "maintenance.html").read_text(encoding="utf-8").replace(
    "__GRAFANA_URL__", os.getenv("GRAFANA_PUBLIC_URL", "").strip() or "http://localhost:3000").replace(
    "__GAME_LINK__", GAME_LINK).replace("__RULE__", json.dumps({
        "window_hours": maint.WINDOW_HOURS, "min_alarms": maint.MIN_ALARMS, "expire_hours": maint.EXPIRE_HOURS}))


@app.get("/maintenance", response_class=HTMLResponse, include_in_schema=False)
def maintenance_page():
    return MAINTENANCE_HTML


# ---------- 일일 리포트 (예약 리포트) ----------

@app.post("/reports/daily", response_model=List[schemas.DailyReportOut])
def create_daily_report(
    report_date: Optional[date] = Query(None, alias="date", description="KST 날짜 (생략 시 어제). 끝난 날짜만"),
    db: Session = Depends(get_db),
):
    """전체 설비의 하루(KST) 요약을 계산해 daily_report에 저장 (같은 날짜는 덮어씀).
    Helm 차트의 CronJob이 매일 새벽 인자 없이 호출해 전날 리포트를 만든다.
    """
    yesterday = yesterday_kst()
    report_date = report_date or yesterday
    if report_date > yesterday:
        raise HTTPException(status_code=400, detail=f"아직 끝나지 않은 날짜입니다 (생성 가능한 마지막 날짜: {yesterday})")

    targets = _resolve_equipment_ids(db, None)
    if not targets:
        raise HTTPException(status_code=404, detail="no equipment registered")
    return save_daily_report(db, build_daily_report(db, report_date, targets))


@app.get("/reports/daily", response_model=List[schemas.DailyReportOut])
def get_daily_reports(
    equipment_ids: Optional[List[str]] = Query(
        None, description="비워두면 등록된 모든 설비를 대상으로 함 (?equipment_ids=EQ-001&equipment_ids=EQ-002)"
    ),
    start_date: Optional[date] = Query(None, description="생략 시 end_date 6일 전 (최근 7일)"),
    end_date: Optional[date] = Query(None, description="생략 시 어제 (KST)"),
    format: str = Query("json", pattern="^(json|csv)$", description="csv면 바로 내려받기"),
    db: Session = Depends(get_db),
):
    """저장된 일일 리포트 조회 (생성된 날짜만 나옴). 여러 날짜·여러 설비를 한 번에"""
    end_date = end_date or yesterday_kst()
    start_date = start_date or (end_date - timedelta(days=6))
    if start_date > end_date:
        raise HTTPException(status_code=400, detail="start_date가 end_date보다 늦습니다")

    reports = load_daily_reports(db, start_date, end_date, _resolve_equipment_ids(db, equipment_ids))
    if format == "json":
        return reports

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(REPORT_COLUMNS)
    for r in reports:
        writer.writerow([
            v.isoformat() if isinstance(v, (date, datetime)) else ("" if v is None else v)
            for v in (getattr(r, c) for c in REPORT_COLUMNS)
        ])
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=daily_report_{start_date}_{end_date}.csv"},
    )


@app.get("/export/production-logs")
def export_production_logs(
    equipment_ids: Optional[List[str]] = Query(
        None, description="비워두면 전체 설비 대상"
    ),
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    db: Session = Depends(get_db),
):
    """조건(기간·설비, 여러 개 동시 지정 가능)을 넘기면 바로 CSV로 내려주는
    셀프서비스 익스포트. 화면에서 조건 걸고 다운로드 -> 엑셀 재가공하던
    과정을 API 호출 한 번으로 대체한다.
    """
    end = end or datetime.now(timezone.utc)
    start = start or (end - timedelta(days=1))

    targets = _resolve_equipment_ids(db, equipment_ids)

    rows = (
        db.query(models.ProductionLog)
        .filter(
            models.ProductionLog.equipment_id.in_(targets),
            models.ProductionLog.ts >= start,
            models.ProductionLog.ts <= end,
        )
        .order_by(models.ProductionLog.equipment_id, models.ProductionLog.ts)
        .all()
    )

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["equipment_id", "ts", "qty_good", "qty_defect", "cycle_time_sec", "planned_time_sec"]
    )
    for r in rows:
        writer.writerow(
            [r.equipment_id, r.ts.isoformat(), r.qty_good, r.qty_defect, r.cycle_time_sec, r.planned_time_sec]
        )
    buffer.seek(0)

    filename = f"production_logs_{start.date()}_{end.date()}.csv"
    return StreamingResponse(
        buffer,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )
