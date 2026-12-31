-- mini-mes: 핵심 3테이블 + 이상탐지 결과 테이블

CREATE TABLE IF NOT EXISTS equipment (
    equipment_id    VARCHAR(20) PRIMARY KEY,
    name            VARCHAR(100) NOT NULL,
    line_id         VARCHAR(20) NOT NULL,
    status          VARCHAR(20) NOT NULL DEFAULT 'idle', -- 가동 / 정지 / 점검 / idle
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS production_log (
    log_id          BIGSERIAL PRIMARY KEY,
    equipment_id    VARCHAR(20) NOT NULL REFERENCES equipment(equipment_id),
    ts              TIMESTAMPTZ NOT NULL DEFAULT now(),
    qty_good        INTEGER NOT NULL DEFAULT 0,
    qty_defect      INTEGER NOT NULL DEFAULT 0,
    cycle_time_sec  NUMERIC(10,2),           -- 1개 생산에 걸린 시간(초)
    planned_time_sec NUMERIC(10,2)           -- 계획된 가동 시간(초) - 가동률 계산용
);

CREATE INDEX IF NOT EXISTS idx_production_log_equipment_ts
    ON production_log (equipment_id, ts DESC);

CREATE TABLE IF NOT EXISTS quality_event (
    event_id            BIGSERIAL PRIMARY KEY,
    equipment_id        VARCHAR(20) NOT NULL REFERENCES equipment(equipment_id),
    production_log_id   BIGINT REFERENCES production_log(log_id), -- 어떤 생산실적 건에서 발생한 불량인지 (nullable: 생산실적과 무관한 이벤트도 있을 수 있음)
    ts                  TIMESTAMPTZ NOT NULL DEFAULT now(),
    defect_type         VARCHAR(50) NOT NULL,
    severity            VARCHAR(10) NOT NULL DEFAULT 'low', -- low / medium / high
    note                TEXT
);

CREATE INDEX IF NOT EXISTS idx_quality_event_equipment_ts
    ON quality_event (equipment_id, ts DESC);

CREATE INDEX IF NOT EXISTS idx_quality_event_production_log_id
    ON quality_event (production_log_id);

-- 5주차(이상탐지)에서 사용할 결과 테이블 - 미리 만들어둠
CREATE TABLE IF NOT EXISTS anomaly_result (
    result_id       BIGSERIAL PRIMARY KEY,
    equipment_id    VARCHAR(20) NOT NULL REFERENCES equipment(equipment_id),
    ts              TIMESTAMPTZ NOT NULL DEFAULT now(),
    anomaly_score   NUMERIC(10,4) NOT NULL,
    is_anomaly      BOOLEAN NOT NULL DEFAULT false
);

CREATE INDEX IF NOT EXISTS idx_anomaly_result_equipment_ts
    ON anomaly_result (equipment_id, ts DESC);

-- 열화 경보 이력 (anomaly-worker가 기록). 경보 1건 = 1행: 시작 시 추가, 해제 시 cleared_ts를 채운다.
-- raised_ts/cleared_ts = 경보를 켜고/끈 판정 대상 생산실적의 ts. cleared_ts가 NULL이면 경보 중
CREATE TABLE IF NOT EXISTS drift_alarm (
    alarm_id        BIGSERIAL PRIMARY KEY,
    equipment_id    VARCHAR(20) NOT NULL REFERENCES equipment(equipment_id),
    raised_ts       TIMESTAMPTZ NOT NULL,
    raised_score    NUMERIC(10,4) NOT NULL,
    threshold       NUMERIC(10,4) NOT NULL,
    cleared_ts      TIMESTAMPTZ,
    UNIQUE (equipment_id, raised_ts)
);
-- 설비당 진행 중인 경보는 하나만
CREATE UNIQUE INDEX IF NOT EXISTS uq_drift_alarm_open
    ON drift_alarm (equipment_id) WHERE cleared_ts IS NULL;

-- 정비 추천 (api/maintenance.py). 열화 경보가 짧은 시간에 반복된 설비를 규칙으로 골라 추천하고, 사람이 승인/거절한다
-- pending(승인 대기) -> approved(승인) -> done(정비 완료) / pending -> rejected(거절) / pending -> expired(48시간 동안 처리 안 함)
CREATE TABLE IF NOT EXISTS maintenance_recommendation (
    recommendation_id BIGSERIAL PRIMARY KEY,
    equipment_id      VARCHAR(20) NOT NULL REFERENCES equipment(equipment_id),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    window_start      TIMESTAMPTZ NOT NULL,             -- 경보를 센 구간
    window_end        TIMESTAMPTZ NOT NULL,
    alarm_count       INTEGER NOT NULL,
    evidence          JSONB NOT NULL,                   -- 추천 당시 근거 수치와 규칙 값
    reason            TEXT NOT NULL,
    reason_source     VARCHAR(10) NOT NULL DEFAULT 'template' CHECK (reason_source IN ('template', 'llm')),
    status            VARCHAR(10) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'done', 'expired')),
    decided_at        TIMESTAMPTZ,
    decision_note     TEXT,                             -- 거절이면 사유 (필수), 승인이면 메모 (선택)
    completed_at      TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_maintenance_recommendation_equipment_created
    ON maintenance_recommendation (equipment_id, created_at DESC);
-- 설비당 진행 중인 추천은 하나만
CREATE UNIQUE INDEX IF NOT EXISTS uq_maintenance_recommendation_open
    ON maintenance_recommendation (equipment_id) WHERE status IN ('pending', 'approved');

-- 보낸 정비 추천 Discord 알림 (api/maintenance_notify.py). 추천마다 종류별로 한 번만 보낸다
CREATE TABLE IF NOT EXISTS maintenance_notification (
    recommendation_id BIGINT NOT NULL REFERENCES maintenance_recommendation(recommendation_id) ON DELETE CASCADE,
    kind              VARCHAR(10) NOT NULL CHECK (kind IN ('created', 'expiring')),   -- 새 추천 / 만료 임박
    sent_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (recommendation_id, kind)
);

-- 초기 설비 3대 시드 데이터
INSERT INTO equipment (equipment_id, name, line_id, status) VALUES
    ('EQ-001', 'CNC 가공기 1호', 'LINE-A', 'idle'),
    ('EQ-002', 'CNC 가공기 2호', 'LINE-A', 'idle'),
    ('EQ-003', '포장 설비 1호', 'LINE-B', 'idle')
ON CONFLICT (equipment_id) DO NOTHING;

-- 일일 리포트 스냅샷 (POST /reports/daily, Helm CronJob이 매일 전날분 생성). KST 하루 기준, 같은 날짜를 다시 만들면 덮어씀
CREATE TABLE IF NOT EXISTS daily_report (
    report_date       DATE NOT NULL,
    equipment_id      VARCHAR(20) NOT NULL REFERENCES equipment(equipment_id),
    availability      NUMERIC(6,4) NOT NULL,
    quality_rate      NUMERIC(6,4) NOT NULL,
    oee               NUMERIC(6,4) NOT NULL,
    total_qty         INTEGER NOT NULL,
    total_defect      INTEGER NOT NULL,
    top_defect_type   VARCHAR(50),              -- 이벤트 건수 최다 불량 유형 (없으면 NULL)
    top_defect_events INTEGER NOT NULL,         -- 그 유형의 품질 이벤트 건수
    top_defect_qty    INTEGER NOT NULL,         -- 그 유형 이벤트에 연결된 불량 수량(개)
    anomaly_scored    INTEGER NOT NULL,         -- 급변 판정 건수
    anomaly_count     INTEGER NOT NULL,         -- 그중 이상
    drift_alarms      INTEGER NOT NULL,         -- 이날 시작한 열화 경보 수
    drift_alarm_sec   NUMERIC(12,1) NOT NULL,   -- 이날 열화 경보가 켜져 있던 시간 합(초)
    generated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (report_date, equipment_id)
);

-- 게임(factory-game) 현장 모드의 조치 이력. 가상 이벤트라 실제 설비 통계(OEE·이상탐지·정비 추천)는 이 테이블을 읽지 않는다
-- 조치를 끝낸 이상 1건 = 1행. duration_sec은 현장 모드가 켜져 있던 시간만 센 값 (created_at - started_at과 다를 수 있음)
CREATE TABLE IF NOT EXISTS field_incident (
    incident_id     BIGSERIAL PRIMARY KEY,
    play_id         VARCHAR(32) NOT NULL,               -- 게임 한 판 (이력용 무작위 값, 게임 접속용 ID가 아님)
    incident_no     INTEGER NOT NULL,                   -- 그 판에서 몇 번째 이상인지
    equipment_id    VARCHAR(20) NOT NULL REFERENCES equipment(equipment_id),
    started_at      TIMESTAMPTZ NOT NULL,
    cause           VARCHAR(20) NOT NULL,               -- factory-game/field.py CAUSES의 키
    actions         JSONB NOT NULL,                     -- 시도한 조치 (순서대로, 마지막이 정답)
    duration_sec    NUMERIC(10,1) NOT NULL CHECK (duration_sec >= 0),
    result          VARCHAR(10) NOT NULL CHECK (result IN ('first_try', 'retried')),   -- 한 번에 해결 / 틀린 뒤 해결
    availability    NUMERIC(5,1) NOT NULL,              -- 해결한 순간의 가동률·품질 (%)
    quality         NUMERIC(5,1) NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (play_id, incident_no)                       -- 게임이 다시 보내도 한 번만 저장
);

-- 게임(factory-game) 3분 출동의 순위표. 이름을 등록한 출동 1번 = 1행. 점수는 게임 서버가 계산한 값
CREATE TABLE IF NOT EXISTS rush_score (
    score_id      BIGSERIAL PRIMARY KEY,
    rush_id       VARCHAR(32) NOT NULL UNIQUE,          -- 출동 1번의 무작위 값. 다시 보내도 한 번만 저장
    nickname      VARCHAR(16) NOT NULL,                 -- 로그인이 없어 본인 확인은 하지 않는다
    score         INTEGER NOT NULL CHECK (score >= 0),
    stars         SMALLINT NOT NULL CHECK (stars BETWEEN 0 AND 3),
    solved        INTEGER NOT NULL CHECK (solved >= 0),             -- 해결한 이상 수
    first_try     INTEGER NOT NULL CHECK (first_try BETWEEN 0 AND solved),
    best_combo    INTEGER NOT NULL CHECK (best_combo >= 0),
    mttr_sec      NUMERIC(6,1),                         -- 평균 조치 시간 (하나도 못 고치면 NULL)
    end_reason    VARCHAR(10) NOT NULL CHECK (end_reason IN ('time', 'down')),   -- 끝까지 버팀 / 공장 멈춤
    rules_version SMALLINT NOT NULL,                    -- factory-game/rush.py RULES_VERSION. 같은 규칙끼리만 순위를 낸다
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_rush_score_rank ON rush_score (rules_version, score DESC, created_at);

-- 정밀가공 품질보증 데이터셋(KAMP, 2022-08-23~25 가공 1,085건). 기존 설비 테이블과 연결하지 않는 별도 도메인
-- 적재: api/load_machining_quality.py (원본 CSV는 커밋하지 않음 - README "사용 데이터")
-- 센서 값은 단위 미상(설비 원시값)이라 _raw. 원본 컬럼명 대응은 api/machining_quality.py
CREATE TABLE IF NOT EXISTS machining_quality_record (
    record_id          BIGSERIAL PRIMARY KEY,      -- SerialNo가 0/1로 두 번 나오는 경우가 있어 대리 키 사용
    serial_no          VARCHAR(30) NOT NULL,
    source_received_at TIMESTAMPTZ NOT NULL,       -- 원본 ReceivedDateTime (KST로 간주)
    received_at        TIMESTAMPTZ NOT NULL,       -- 조회 기준 시각. 기본은 원본과 같고, 재생(--replay-start) 적재면 이동한 시각
    pass_or_fail       SMALLINT NOT NULL CHECK (pass_or_fail IN (0, 1)),  -- 1=불합격(불량), 0=합격
    is_serial_conflict BOOLEAN NOT NULL DEFAULT false,  -- 같은 SerialNo 행이 둘 이상 (원본은 같은 시각에 0/1 한 쌍 - 라벨 노이즈 가능성)
    spindle_speed_max_raw        DOUBLE PRECISION NOT NULL,
    servo_current_x_max_raw      DOUBLE PRECISION NOT NULL,
    servo_current_z1_max_raw     DOUBLE PRECISION NOT NULL,
    servo_current_z2_max_raw     DOUBLE PRECISION NOT NULL,
    servo_current_z3_max_raw     DOUBLE PRECISION NOT NULL,
    servo_load_x_max_raw         DOUBLE PRECISION NOT NULL,
    servo_load_z1_max_raw        DOUBLE PRECISION NOT NULL,
    servo_load_z2_max_raw        DOUBLE PRECISION NOT NULL,
    servo_load_z3_max_raw        DOUBLE PRECISION NOT NULL,
    spindle_speed_mean_raw       DOUBLE PRECISION NOT NULL,
    servo_current_x_mean_raw     DOUBLE PRECISION NOT NULL,
    servo_current_z1_mean_raw    DOUBLE PRECISION NOT NULL,
    servo_current_z2_mean_raw    DOUBLE PRECISION NOT NULL,
    servo_current_z3_mean_raw    DOUBLE PRECISION NOT NULL,
    servo_load_x_mean_raw        DOUBLE PRECISION NOT NULL,
    servo_load_z1_mean_raw       DOUBLE PRECISION NOT NULL,
    servo_load_z2_mean_raw       DOUBLE PRECISION NOT NULL,
    servo_load_z3_mean_raw       DOUBLE PRECISION NOT NULL,
    spindle_speed_min_raw        DOUBLE PRECISION NOT NULL,
    servo_current_x_min_raw      DOUBLE PRECISION NOT NULL,
    servo_current_z1_min_raw     DOUBLE PRECISION NOT NULL,
    servo_current_z2_min_raw     DOUBLE PRECISION NOT NULL,
    servo_current_z3_min_raw     DOUBLE PRECISION NOT NULL,
    servo_load_x_min_raw         DOUBLE PRECISION NOT NULL,
    servo_load_z1_min_raw        DOUBLE PRECISION NOT NULL,
    servo_load_z2_min_raw        DOUBLE PRECISION NOT NULL,
    servo_load_z3_min_raw        DOUBLE PRECISION NOT NULL,
    spindle_speed_std_raw        DOUBLE PRECISION NOT NULL,
    servo_current_x_std_raw      DOUBLE PRECISION NOT NULL,
    servo_current_z1_std_raw     DOUBLE PRECISION NOT NULL,
    servo_current_z2_std_raw     DOUBLE PRECISION NOT NULL,
    servo_current_z3_std_raw     DOUBLE PRECISION NOT NULL,
    servo_load_x_std_raw         DOUBLE PRECISION NOT NULL,
    servo_load_z1_std_raw        DOUBLE PRECISION NOT NULL,
    servo_load_z2_std_raw        DOUBLE PRECISION NOT NULL,
    servo_load_z3_std_raw        DOUBLE PRECISION NOT NULL,
    spindle_load_max_raw         DOUBLE PRECISION NOT NULL,
    spindle_load_mean_raw        DOUBLE PRECISION NOT NULL,
    spindle_load_min_raw         DOUBLE PRECISION NOT NULL,
    spindle_load_std_raw         DOUBLE PRECISION NOT NULL,
    loaded_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (serial_no, source_received_at, pass_or_fail)  -- 재적재 시 중복 방지 (upsert 기준)
);

CREATE INDEX IF NOT EXISTS idx_machining_quality_record_received_at
    ON machining_quality_record (received_at);

-- 정밀가공 합격/불합격 배치 예측 (anomaly-worker/machining_predict.py가 학습 기간 이후 행만 예측해 덮어씀)
-- 지도 학습이라 설비 이상탐지(정상 데이터만 학습)와 별도. 원본 시각 기준으로 학습 기간과 예측 대상을 나눈다
CREATE TABLE IF NOT EXISTS machining_prediction (
    record_id        BIGINT PRIMARY KEY REFERENCES machining_quality_record (record_id) ON DELETE CASCADE,
    fail_probability DOUBLE PRECISION NOT NULL CHECK (fail_probability BETWEEN 0 AND 1),
    predicted_fail   SMALLINT NOT NULL CHECK (predicted_fail IN (0, 1)),
    model_name       VARCHAR(40) NOT NULL,
    threshold        DOUBLE PRECISION NOT NULL,
    trained_until    TIMESTAMPTZ NOT NULL,        -- 원본 시각(source_received_at) 기준 학습 구간 끝 (미포함)
    train_rows       INTEGER NOT NULL,
    train_fail       INTEGER NOT NULL,
    predicted_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 비전 검사 (10주차). 검사 이미지를 받으면 API가 pending으로 넣고, vision-worker가 판정해 결과를 채운다.
-- 이미지는 공개 데이터셋(MVTec AD·NEU-DET)이라 설비와의 연결은 시뮬레이터가 배정한 가상 연결 (source에 원본 경로 기록)
-- product_type이 모델을 고른다: MVTec 카테고리(metal_nut, screw)는 PatchCore 이상탐지, steel_surface는 YOLO 불량 유형 탐지
CREATE TABLE IF NOT EXISTS inspection (
    inspection_id     BIGSERIAL PRIMARY KEY,
    equipment_id      VARCHAR(20) NOT NULL REFERENCES equipment(equipment_id),
    production_log_id BIGINT REFERENCES production_log(log_id),     -- 어떤 생산실적 건의 제품인지 (선택)
    product_type      VARCHAR(30) NOT NULL,
    ts                TIMESTAMPTZ NOT NULL DEFAULT now(),           -- 촬영 시각
    source            VARCHAR(200),                                 -- 이미지 출처 (예: mvtec_ad/metal_nut/test/scratch/003.png)
    status            VARCHAR(10) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'error')),
    anomaly_score     DOUBLE PRECISION,                             -- PatchCore 이미지 점수 (YOLO는 최고 신뢰도)
    threshold         DOUBLE PRECISION,                             -- 판정에 쓴 기준 (모델 파일에 저장된 값)
    is_defect         BOOLEAN,
    defect_class      VARCHAR(50),                                  -- YOLO 최고 신뢰도 클래스, PatchCore는 'anomaly'
    detections        JSONB,                                        -- [{"class", "confidence", "box": [x1,y1,x2,y2]}] 원본 픽셀 좌표
    model_version     VARCHAR(100),
    error             TEXT,
    processed_at      TIMESTAMPTZ,
    quality_event_id  BIGINT REFERENCES quality_event(event_id),    -- 불량 판정 시 워커가 만든 품질 이벤트
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_inspection_equipment_ts
    ON inspection (equipment_id, ts DESC);
-- 워커가 대기 건만 빠르게 집도록
CREATE INDEX IF NOT EXISTS idx_inspection_pending
    ON inspection (inspection_id) WHERE status = 'pending';

-- 원본 이미지 (결과 테이블을 가볍게 유지하려고 분리). 쿠버네티스에서 API·워커가 볼륨을 공유하지 않아도 되도록 DB에 둔다
CREATE TABLE IF NOT EXISTS inspection_image (
    inspection_id BIGINT PRIMARY KEY REFERENCES inspection(inspection_id) ON DELETE CASCADE,
    content_type  VARCHAR(30) NOT NULL,
    data          BYTEA NOT NULL
);

-- RAG (11주차): 불량 유형별 작업표준서·조치 기준·과거 원인분석 보고서를 검색해 원인분석 에이전트의 근거로 쓴다.
-- 원문은 docs/rag-corpus/에 커밋한 가상 문서 (직접 작성, 실제 공정 문서 아님). 별도 벡터 DB 없이 pgvector 확장 사용
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS document (
    document_id   BIGSERIAL PRIMARY KEY,
    doc_id        VARCHAR(30) NOT NULL UNIQUE,                      -- 문서 번호 (예: ACT-MN-SCR). 원인분석 응답의 인용에 쓴다
    path          VARCHAR(200) NOT NULL UNIQUE,                     -- docs/rag-corpus/ 기준 상대 경로 (적재 기준 키)
    title         VARCHAR(200) NOT NULL,
    doc_type      VARCHAR(30) NOT NULL,                             -- 예: sop(작업표준서) / action(조치 기준) / rca_report(원인분석 보고서)
    product_type  VARCHAR(30),                                      -- 관련 제품 (inspection.product_type과 같은 값, 공통 문서는 NULL)
    defect_class  VARCHAR(50),                                      -- 관련 불량 유형 (공통 문서는 NULL)
    content_hash  CHAR(64) NOT NULL,                                -- 원문 SHA-256. 바뀐 문서만 다시 나누고 임베딩
    loaded_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS document_chunk (
    chunk_id      BIGSERIAL PRIMARY KEY,
    document_id   BIGINT NOT NULL REFERENCES document(document_id) ON DELETE CASCADE,
    chunk_index   INTEGER NOT NULL,                                 -- 문서 안 순서
    heading       VARCHAR(200),                                     -- 조각이 속한 절 제목 (인용 표시용)
    content       TEXT NOT NULL,
    UNIQUE (document_id, chunk_index)
);

-- 임베딩은 모델별로 따로 둔다: 로컬 다국어 모델과 Gemini 임베딩을 같은 조각으로 비교하기 위해서.
-- 모델마다 차원이 달라 차원 없는 vector 타입을 쓰고, 검색은 WHERE model = ... 로 한 모델만 대상으로 한다.
-- 문서가 수백 조각 수준이라 근사 인덱스(HNSW) 없이 정확 검색(전체 비교)으로 충분
CREATE TABLE IF NOT EXISTS chunk_embedding (
    chunk_id      BIGINT NOT NULL REFERENCES document_chunk(chunk_id) ON DELETE CASCADE,
    model         VARCHAR(100) NOT NULL,                            -- 임베딩 모델 이름 (예: intfloat/multilingual-e5-small)
    embedding     vector NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (chunk_id, model)
);
