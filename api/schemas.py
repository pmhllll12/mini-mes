from datetime import date, datetime
from typing import Annotated, Any, Dict, List, Literal, Optional
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class ProductionLogIn(BaseModel):
    """설비 시뮬레이터/센서가 보내는 생산실적 데이터"""
    equipment_id: str
    qty_good: int = 0
    qty_defect: int = 0
    cycle_time_sec: Optional[float] = None
    planned_time_sec: Optional[float] = None


class ProductionLogOut(ProductionLogIn):
    model_config = ConfigDict(from_attributes=True)

    log_id: int
    ts: datetime


class QualityEventIn(BaseModel):
    equipment_id: str
    production_log_id: Optional[int] = None  # 이 불량이 발생한 생산실적 건 (선택)
    defect_type: str
    severity: str = "low"
    note: Optional[str] = None


class QualityEventOut(QualityEventIn):
    model_config = ConfigDict(from_attributes=True)

    event_id: int
    ts: datetime


class EquipmentStatus(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    equipment_id: str
    name: str
    line_id: str
    status: str


class DefectSummary(BaseModel):
    """설비별·불량유형별 불량 집계 응답"""
    equipment_id: str
    defect_type: str
    event_count: int        # 해당 설비/불량유형의 품질 이벤트 건수
    total_qty_defect: int   # production_log에 연결된 이벤트들의 불량 수량 합


class OeeResponse(BaseModel):
    """가동률(OEE) 집계 응답"""
    equipment_id: str
    period_start: datetime
    period_end: datetime
    availability: float   # 가동률 (계획시간 대비 실제가동시간)
    quality_rate: float   # 양품률 (총생산 대비 양품)
    oee: float            # 종합설비효율 = availability * quality_rate
    total_qty: int
    total_defect: int


class AnomalyPoint(BaseModel):
    ts: datetime              # 판정 대상 생산실적의 ts
    anomaly_score: float      # 클수록 이상 (Isolation Forest)


class AnomalySummary(BaseModel):
    """설비별 이상탐지 결과 응답 (anomaly_result 기준)"""
    equipment_id: str
    period_start: datetime
    period_end: datetime
    scored_count: int             # 기간 내 판정된 생산실적 건수
    anomaly_count: int            # 그중 is_anomaly = true 건수
    max_score: Optional[float]    # 기간 내 최대 이상 점수 (판정 0건이면 null)
    last_scored_ts: Optional[datetime]
    anomalies: List[AnomalyPoint]  # is_anomaly = true 인 건 (최신순)


class DailyReportOut(BaseModel):
    """일일 리포트 1행 (설비 1대 x KST 하루, daily_report 스냅샷)"""
    model_config = ConfigDict(from_attributes=True)

    report_date: date
    equipment_id: str
    availability: float
    quality_rate: float
    oee: float
    total_qty: int
    total_defect: int
    top_defect_type: Optional[str]  # 이벤트 건수 최다 불량 유형 (없으면 null)
    top_defect_events: int          # 그 유형의 품질 이벤트 건수
    top_defect_qty: int             # 그 유형 이벤트에 연결된 불량 수량(개)
    anomaly_scored: int
    anomaly_count: int
    drift_alarms: int               # 이날 시작한 열화 경보 수
    drift_alarm_sec: float          # 이날 열화 경보가 켜져 있던 시간 합(초)
    generated_at: datetime


class DriftAlarmOut(BaseModel):
    """열화 경보 1건 (drift_alarm 기준). ts는 경보를 켜고/끈 판정 대상 생산실적의 ts"""
    equipment_id: str
    raised_ts: datetime
    cleared_ts: Optional[datetime]  # null이면 경보 중
    active: bool
    duration_sec: Optional[float]   # 해제된 경보만 (raised_ts ~ cleared_ts)
    raised_score: float             # 경보를 켠 구간의 열화 점수
    threshold: float


class QueryIn(BaseModel):
    """자연어 질의 요청"""
    question: str = Field(min_length=1, max_length=500)
    provider: Optional[Literal["claude", "gemini", "openai_compat"]] = None  # 생략 시 NLQ_PROVIDER 또는 설정된 제공자


class QueryToolCall(BaseModel):
    name: str
    input: Dict[str, Any]
    ok: bool
    result: Optional[Any] = None   # 도구가 돌려준 데이터 (답변의 근거)
    error: Optional[str] = None


class QueryOut(BaseModel):
    """자연어 질의 응답 - 답변과 함께 호출한 도구·인자·결과를 돌려줘 근거를 확인할 수 있게 한다"""
    provider: str
    model: str
    answer: str
    stop: str                      # answer | max_rounds | max_tokens | refusal
    tool_calls: List[QueryToolCall]


class QueryQuotaOut(BaseModel):
    """자연어 질의 하루 사용량 (KST 자정에 초기화). limit·remaining이 None이면 상한 없음"""
    limit: Optional[int]
    used: int
    remaining: Optional[int]
    resets_at: datetime


class MachiningQualityRecordOut(BaseModel):
    """정밀가공 품질 기록 1건 (KAMP 데이터셋). sensors 값은 단위 미상 원시값 (_raw)"""
    record_id: int
    serial_no: str
    received_at: datetime           # 조회 기준 시각 (재생 적재면 이동한 시각)
    source_received_at: datetime    # 원본 ReceivedDateTime (KST로 간주)
    pass_or_fail: int               # 1=불합격(불량), 0=합격
    is_serial_conflict: bool        # 같은 SerialNo 행이 둘 이상 (라벨 노이즈 가능성)
    sensors: Dict[str, float]


class MachiningQualityListOut(BaseModel):
    total: int                      # 조건에 맞는 전체 건수
    returned: int
    truncated: bool                 # limit 때문에 일부만 돌려줬는지
    records: List[MachiningQualityRecordOut]


class MachiningQualityBucket(BaseModel):
    bucket_start: datetime          # KST 기준 시/일 시작
    total: int
    fail: int
    fail_rate: Optional[float]


class MachiningSensorComparison(BaseModel):
    """합격/불합격 그룹의 센서 평균 비교. effect_size = (불합격 평균 - 합격 평균) / 합동 표준편차"""
    column: str
    pass_mean: Optional[float]
    fail_mean: Optional[float]
    effect_size: Optional[float]


class MachiningPredictionSummary(BaseModel):
    """배치 예측(센서만 보고 불합격 확률) vs 실제 판정. 학습 기간(원본 시각 trained_until 이전) 이후 행만 대상"""
    model: str
    threshold: float
    trained_until: datetime         # 원본 시각 기준 학습 구간 끝 (미포함)
    train_rows: int
    train_fail: int
    predicted_at: datetime
    evaluated: int                  # 조회 기간 안에서 예측이 있는(학습 기간 이후·도착한) 행 수
    actual_fail: int
    predicted_fail: int
    true_positive: int
    false_positive: int
    false_negative: int
    true_negative: int
    precision: Optional[float]
    recall: Optional[float]
    agreement_rate: Optional[float]  # 예측과 실제 판정이 같은 비율
    note: str


class MachiningQualitySummaryOut(BaseModel):
    start: Optional[datetime]
    end: datetime
    bucket: Literal["hour", "day"]
    include_serial_conflict: bool
    total: int
    fail: int
    fail_rate: Optional[float]
    buckets: List[MachiningQualityBucket]
    sensor_comparison: List[MachiningSensorComparison]   # 차이(|effect_size|)가 큰 순
    excluded_constant_columns: List[str]
    prediction: Optional[MachiningPredictionSummary]   # 배치 예측을 실행하지 않았으면 null


class InspectionDetection(BaseModel):
    """검출 1건. box는 원본 이미지 픽셀 좌표 [x1, y1, x2, y2]"""
    model_config = ConfigDict(populate_by_name=True)

    class_: str = Field(alias="class", serialization_alias="class")
    confidence: float
    box: List[float]


class InspectionOut(BaseModel):
    """비전 검사 1건. status=pending이면 판정 필드가 null (vision-worker가 채움)"""
    model_config = ConfigDict(from_attributes=True)

    inspection_id: int
    equipment_id: str
    production_log_id: Optional[int]
    product_type: str
    ts: datetime
    source: Optional[str]
    status: Literal["pending", "done", "error"]
    anomaly_score: Optional[float]
    threshold: Optional[float]
    is_defect: Optional[bool]
    defect_class: Optional[str]
    detections: Optional[List[InspectionDetection]]
    model_version: Optional[str]
    error: Optional[str]
    processed_at: Optional[datetime]
    quality_event_id: Optional[int]


class RagSearchHit(BaseModel):
    """문서 조각 1개. doc_id(문서 번호)와 heading(절 제목)으로 인용한다"""
    doc_id: str
    title: str
    doc_type: Literal["sop", "action", "rca_report"]
    product_type: Optional[str]
    defect_class: Optional[str]
    path: str
    chunk_id: int
    heading: Optional[str]
    content: str
    score: float = Field(description="코사인 유사도 (모델마다 분포가 달라 모델 간 비교에는 쓰지 않음)")


class RagSearchOut(BaseModel):
    model: str
    query: str
    indexed_chunks: int = Field(description="이 모델로 임베딩된 조각 수 (0이면 적재 안 됨)")
    results: List[RagSearchHit]


FieldKey = Annotated[str, Field(pattern="^[a-z_]{1,20}$")]


class FieldIncidentIn(BaseModel):
    """게임 현장 모드에서 조치를 끝낸 이상 1건. 원인·조치는 factory-game/field.py CAUSES의 키"""
    play_id: str = Field(pattern="^[0-9a-f]{32}$")
    incident_no: int = Field(ge=1, le=1_000_000)
    equipment_id: str
    started_at: AwareDatetime
    cause: FieldKey
    actions: List[FieldKey] = Field(min_length=1, max_length=10)
    duration_sec: float = Field(ge=0, le=1_000_000)
    result: Literal["first_try", "retried"]
    availability: float = Field(ge=0, le=100)
    quality: float = Field(ge=0, le=100)


class FieldIncidentOut(FieldIncidentIn):
    model_config = ConfigDict(from_attributes=True)

    incident_id: int
    created_at: datetime


class MttrOut(BaseModel):
    """평균 조치 시간. 이력이 없으면 mttr_sec은 null"""
    count: int
    mttr_sec: Optional[float]


class FieldHistoryOut(BaseModel):
    items: List[FieldIncidentOut]
    play: Optional[MttrOut]
    all: MttrOut


class RushScoreIn(BaseModel):
    """게임 3분 출동 1번의 결과. 점수는 게임 서버가 계산한 값"""
    rush_id: str = Field(pattern="^[0-9a-f]{32}$")
    nickname: str = Field(pattern="^[0-9A-Za-z가-힣_ -]{2,16}$")
    score: int = Field(ge=0, le=1_000_000)
    stars: int = Field(ge=0, le=3)
    solved: int = Field(ge=0, le=1000)
    first_try: int = Field(ge=0, le=1000)
    best_combo: int = Field(ge=0, le=1000)
    mttr_sec: Optional[float] = Field(ge=0, le=10_000)
    end_reason: Literal["time", "down"]
    rules_version: int = Field(ge=1, le=1000)

    @model_validator(mode="after")
    def first_try_within_solved(self):
        if self.first_try > self.solved:
            raise ValueError("first_try must not exceed solved")
        return self


class RushScoreOut(RushScoreIn):
    model_config = ConfigDict(from_attributes=True)

    score_id: int
    created_at: datetime


class RushRankOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    rank: int
    nickname: str
    score: int
    stars: int
    solved: int
    created_at: datetime


class RushBoardOut(BaseModel):
    """이름마다 최고 기록 하나로 낸 순위. players는 순위에 오른 이름 수, me는 물어본 출동을 등록한 이름의 순위"""
    period: Literal["all", "week"]
    players: int
    items: List[RushRankOut]
    me: Optional[RushRankOut]


class MaintenanceRecommendationOut(BaseModel):
    """정비 추천 1건. evidence는 추천 당시 근거 수치와 규칙 값"""
    model_config = ConfigDict(from_attributes=True)

    recommendation_id: int
    equipment_id: str
    created_at: datetime
    window_start: datetime
    window_end: datetime
    alarm_count: int
    evidence: Dict[str, Any]
    reason: str
    reason_source: Literal["template", "llm"]
    status: Literal["pending", "approved", "rejected", "done", "expired"]
    decided_at: Optional[datetime]
    decision_note: Optional[str]
    completed_at: Optional[datetime]


class MaintenanceApproveIn(BaseModel):
    note: Optional[str] = Field(None, max_length=500)


class MaintenanceRejectIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    note: str = Field(min_length=1, max_length=500, description="거절 사유 (필수)")
