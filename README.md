# mini-mes

제조 설비의 생산실적·가동률(OEE)·품질 이력을 수집하고 집계하는 미니 MES(Manufacturing Execution System) 개인 프로젝트입니다.
Docker Compose → K3s/Helm → Terraform → CI/CD 순으로 인프라를 단계적으로 고도화하며 만들고 있습니다.

> **현재 상태:** 7주 로드맵 완료 (핵심 API + 설비 시뮬레이터, 불량 이력 연결, Prometheus/Grafana 모니터링·Discord 알림, GitHub Actions CI, Helm 차트 + k3d 로컬 검증, 이상탐지 워커 + 가상 데이터 기준 성능 평가, 자연어 질의 API — Gemini 13/13 통과, Claude 미평가, 예약 리포트).
> **실제 공개 데이터 연동 (2026-10-13):** 설비 시뮬레이터와 별도로 KAMP "정밀가공 품질보증 AI 데이터셋"(CNC 가공 1,085건, 합격/불합격 판정)을 적재해 조회 API·자연어 질의·Grafana에서 다룹니다 (아래 "사용 데이터").
> **배포 상태:** **https://mes.pmhllll12.cloud** 에서 운영 중입니다 (2026-10-02~). Oracle Cloud 상시 무료 ARM VM(오사카, Terraform으로 생성) 위 K3s에 Helm 차트로 배포했고, 포트를 열지 않고 Cloudflare Tunnel로 공개합니다. VM 재고를 기다리는 동안에는 같은 구성을 개인 PC k3d에서 임시로 공개했습니다.
> **비전검사 (2026-12-02~, 8~10주차):** 공개 데이터셋(MVTec AD·NEU-DET)으로 PatchCore 이상탐지와 YOLO 불량 유형 탐지를 학습하고, ONNX로 변환해 CPU 워커가 검사 이미지를 판정합니다. 불량이면 품질 이벤트를 자동으로 만듭니다 (아래 "비전검사"). 2026-12-08 서버에 배포해 **https://mes.pmhllll12.cloud/inspect** 에서 동작합니다 (시뮬레이터가 설비별로 검사 이미지를 보내고 워커가 판정, 업로드는 관리자 인증). 같은 날 RAG 문서 검색(`/rag/search`)도 서버에 올렸습니다.
> **학습 GPU 원격 모니터링 (2026-12-08~):** 비전검사 모델을 학습하는 집 PC(WSL2, RTX 3050)의 GPU 온도·사용률·VRAM·전력을 서버 Prometheus가 Cloudflare Tunnel(Access 서비스 토큰으로 보호)을 거쳐 수집하고, Grafana "학습 GPU" row와 Discord 알림(GPU 온도 위험·GPU 노드 다운)으로 봅니다 (`infra/gpu-node/`, [docs/infra.md](docs/infra.md#학습-gpu-원격-모니터링)). 차트·대시보드·알림 규칙은 2026-12-08 서버에 배포했고, 수집은 Cloudflare 터널·Access 토큰 설정 전이라 꺼 둔 상태입니다(`deploy.sh … --set monitoring.gpuNode.enabled=false`, 켜 두면 "GPU 노드 다운"이 계속 발송됨).
> **시연 영상 (1분 42초):** https://youtu.be/lURO3deVYwU — 자연어 질의 채팅(근거 표시)·Grafana 대시보드·API 문서를 실제 서버에서 녹화 (2026-10-02, `tools/demo-video/`로 자동 녹화)

프로젝트 소개 페이지(GitHub Pages, Jekyll): https://pmhllll12.github.io/mini-mes/ — 소스는 `docs/` (로컬 미리보기: `cd docs && jekyll serve --port 4002` → http://localhost:4002/mini-mes/)

![Grafana 대시보드](docs/assets/images/grafana-dashboard.png)

*Grafana "mini-mes 개요" 대시보드 (2026-09-30, 시뮬레이터 가상 데이터: 급변 이상 5%·점진적 열화가 섞인 5분 실행분). 위에서부터 OEE·가동률·양품률, 불량 집계, API 요청·지연시간, 이상 점수(점선 = 설비별 threshold)·열화 점수와 경보 상태, 자연어 질의 요청·도구 호출.*

## 배경

제조 현장에서 수율 데이터 관리와 가공 품질 관리를 담당하며, MES에서 데이터를 뽑는 일이 가장 불편했습니다.
설비마다 화면을 따로 열어 조건을 걸고, 다운로드한 뒤 엑셀에서 다시 합치고 가공해야 했습니다.
이 경험을 바탕으로, 그 데이터를 다루는 시스템을 직접 설계해 보는 프로젝트입니다.

팀 프로젝트 [SUPERSUB](https://github.com/pmhllll12/super-sub.cloud)에서 FastAPI·K3s 기반 서비스의
백엔드/DB 작업에 참여한 경험을 이어, 이 프로젝트에서는 인프라 구성과 배포 자동화를 처음부터 직접 설계하는 것을 목표로 합니다.

## 실무 불편함 → 설계 반영

| 실무에서 겪은 불편함 | 이 프로젝트의 해결 | 상태 |
|---|---|---|
| 화면에서 기간·설비 조건을 매번 수동 설정 | API 파라미터로 조건 지정 | 구현 |
| 설비를 하나씩 따로 조회 | `equipment_ids` 다중 지정, 생략 시 전체 설비 일괄 조회 | 구현 |
| 다운로드 후 엑셀에서 재가공 | 조건에 맞는 CSV를 바로 내려받는 export API | 구현 |
| 사람이 매번 조작해야 해서 자동화 불가 | REST API 제공 | 구현 |
| 원하는 정보를 말로 묻고 싶음 | 자연어 질의 `POST /query` (LLM function calling, 읽기 전용 도구) | 구현 |
| 같은 리포트를 반복해서 수동 추출 | 예약 리포트: 매일 새벽 전날 설비별 요약을 DB에 스냅샷으로 저장(K8s CronJob), 기간·설비 지정 조회·CSV (메일 발송은 미구현) | 구현 |

## 구현된 API

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/health` | 상태 확인 |
| GET | `/equipment`, `/equipment/{id}` | 설비 목록·상세 조회 (status 자동 갱신, 아래 규칙 참고) |
| POST | `/production-logs` | 생산실적 수집 |
| POST | `/quality-events` | 품질 이벤트(불량 유형·심각도) 수집 |
| GET | `/equipment/{id}/oee?hours=` | 단일 설비 OEE |
| GET | `/oee?equipment_ids=&hours=` | 여러 설비(생략 시 전체) OEE 일괄 조회 |
| GET | `/quality/defect-summary?equipment_ids=&hours=` | 설비별·불량유형별 불량 집계 |
| GET | `/anomalies?equipment_ids=&hours=` | 여러 설비(생략 시 전체) 이상탐지 결과 일괄 조회 (판정 건수, 이상 건수, 최대 점수, 이상 판정 목록) |
| POST | `/reports/daily?date=` | 일일 리포트 생성·저장 (KST 하루, 생략 시 어제, 끝난 날짜만, 같은 날짜는 덮어씀). Helm CronJob이 매일 00:10 KST 호출 |
| GET | `/reports/daily?equipment_ids=&start_date=&end_date=&format=json\|csv` | 저장된 일일 리포트 조회 (기본 최근 7일): 설비별 가동률·양품률·OEE, 생산·불량 수량, 최다 불량 유형(건수·수량), 급변 이상 건수, 열화 경보 횟수·시간 |
| GET | `/drift-alarms?equipment_ids=&hours=&format=json\|csv` | 기간과 겹치는 열화 경보 이력 (시작·해제 시각, 진행 중 여부, 지속 시간, 시작 점수), `format=csv`면 바로 내려받기 |
| POST | `/field-incidents` | 게임 현장 모드의 조치 이력 저장 (게임 서버가 호출, 다시 보내도 한 번만 저장) |
| GET | `/field-incidents?play_id=&limit=` | 한 판의 조치 이력과 평균 조치 시간(MTTR). 가상 이벤트라 설비 통계와 분리 |
| POST | `/rush-scores` | 게임 3분 출동의 순위 등록 (게임 서버가 호출, 다시 보내도 한 번만 저장) |
| GET | `/rush-scores?rules_version=&period=all\|week&rush_id=&limit=` | 3분 출동 순위. 이름마다 최고 기록 하나 |
| POST | `/maintenance-recommendations/generate` | 열화 경보가 반복된 설비(기본 6시간에 5건 이상, 설비당 24시간에 1번)의 정비 추천 생성. 판단은 규칙만 사용, 이유 문장은 LLM이 작성(실패하면 고정 문장) |
| GET | `/maintenance-recommendations?equipment_ids=&status=&days=&format=json\|csv` | 정비 추천과 근거 수치·처리 이력 |
| POST | `/maintenance-recommendations/{id}/approve`, `/reject`, `/complete` | 사람이 승인·거절(사유 필수)·정비 완료 처리. 이미 처리된 추천이면 409. 48시간 동안 처리하지 않으면 자동 만료. Helm CronJob이 매시 5분에 생성 API 호출. 새 추천과 만료 12시간 전 미처리 추천은 Discord로 한 번씩 알림(`DISCORD_WEBHOOK_URL`이 있을 때) |
| GET | `/export/production-logs?equipment_ids=&start=&end=` | 생산실적 CSV 다운로드 |
| GET | `/machining-quality?start=&end=&pass_or_fail=&include_serial_conflict=&include_constant=&limit=&format=json\|csv` | 정밀가공 품질(KAMP) 가공 건 목록, `format=csv`면 바로 내려받기. 상수 열 13개는 기본 제외. 공개 서버에서는 basic-auth (원본 재배포 방지) |
| GET | `/machining-quality/summary?start=&end=&bucket=hour\|day&include_serial_conflict=` | 정밀가공 불합격률(전체·KST 시/일별), 합격·불합격 그룹 간 차이가 큰 센서(효과크기 순), 배치 예측이 있으면 `prediction`(예측 vs 실제 판정, 학습 기간 이후·도착한 행만) |
| POST | `/inspections` | 검사 이미지 등록 (multipart: `equipment_id`, `product_type`, `file`, 선택 `production_log_id`) → `pending`으로 저장하고 202. 판정은 vision-worker가 함 |
| GET | `/inspections?equipment_ids=&hours=&status=&is_defect=&product_type=&format=json\|csv` | 검사 결과 목록 (점수·threshold·불량 여부·클래스·검출 박스·연결된 품질 이벤트), `/inspections/{id}`, `/inspections/{id}/image` |
| GET | `/inspect` | 비전검사 화면: 이미지 업로드 → 판정 결과와 검출 박스 표시, 최근 24시간 검사 목록 |
| GET | `/maintenance` | 정비 추천 화면: 근거 수치와 이유, 승인·거절·완료, 지난 이력 |
| GET | `/rag/search?q=&k=&product_type=&defect_class=&doc_type=` | RAG 문서 검색: 가상 작업표준서·조치 기준·원인분석 보고서의 절(`##`) 단위 조각을 의미 검색, 문서 번호(`doc_id`)·절 제목·유사도 반환 |
| POST | `/query` | 자연어 질의 — LLM이 읽기 전용 도구를 호출해 답변 + 근거(호출한 도구·인자·결과) 반환 (API 키 필요) |

자연어 질의 도구 8개는 **MCP 서버**(`api/mcp_server.py`, stdio)로도 노출해 Claude Desktop·Claude Code 같은 외부 에이전트가 직접 호출할 수 있습니다. 도구 정의·검증 코드는 `/query`와 같고, 호출마다 DB 읽기 전용 트랜잭션에서 실행합니다. 설치·클라이언트 설정은 [docs/nlq.md](docs/nlq.md) "MCP 서버" 절.

## 설비 status 규칙

생산실적 수신 시 `qty_good+qty_defect`가 0보다 크면 `running`, 0이면 `stopped`로 갱신하며, 마지막 생산실적 이후 5분 이상 새 데이터가 없으면 조회 시점에 `stopped`로 표시한다 (한 번도 생산실적이 없었던 설비는 시드 상태인 `idle`을 유지).

## OEE 계산

OEE = 가동률 × 양품률 (성능 가동률은 제외한 단순화 버전)

- 실제 가동시간 = 사이클타임(제품 1개당 초) × 생산 수량. 구간별 계획시간을 상한으로 적용
- 가동률 = 실제 가동시간 합 / 계획시간 합 (항상 0~1)
- 양품률 = 양품 수 / (양품 + 불량)

## 사용 데이터

| 데이터 | 출처 | 기간 | 용도 |
|---|---|---|---|
| 설비 생산실적·품질 이벤트 (EQ-001~003) | `simulator/simulate.py`가 만든 **가상 데이터** | 실행 시점 | OEE·불량 집계·이상탐지 |
| 정밀가공 품질 (`machining_quality_record`) | [KAMP 인공지능 중소벤처 제조플랫폼](https://www.kamp-ai.kr) "정밀가공 품질보증 AI 데이터셋" (**실제 공개 데이터**) | 2022-08-23 ~ 2022-08-25 | 불합격률·센서 비교 조회, 자연어 질의, Grafana |

**정밀가공 품질보증 데이터셋 (KAMP)**

- **라이선스:** KAMP 이용약관을 따릅니다. 원본 파일은 저장소·이미지에 넣지 않고(`data/raw/`는 gitignore), 공개 서버에서는 전체를 내려받을 수 있는 목록 API(`GET /machining-quality`)를 basic-auth로 잠갔습니다. 집계(`/summary`)·자연어 질의·Grafana만 공개합니다.
- **받는 법:** kamp-ai.kr에서 "정밀가공 품질보증 AI 데이터셋"을 내려받아, 압축 안의 `data/정밀가공_품질보증_데이터셋.csv`(원본 파일명)를 `data/raw/precision_machining_quality_dataset.csv`로 복사합니다. UTF-8, 1,085행 × 43열.
- **구조:** 한 행 = 가공 1건. `SerialNo`, `ReceivedDateTime`, 센서 요약 40열(SpindleSpeed·SpindleLoad·ServoCurrent/ServoLoad X·Z1·Z2·Z3의 max·mean·min·std), `passorfail`(1=불합격(불량), 0=합격 — 99건, 9.1%).
- **가정·처리**
  - `ReceivedDateTime`에는 시간대 표기가 없어 **KST로 간주**했습니다 (가정).
  - 센서 단위는 가이드북에 정의가 없어 **단위 미상(설비 원시값)** 으로 두고 컬럼명에 `_raw`를 붙였습니다 (`api/machining_quality.py`에 원본 → DB 컬럼 대응표).
  - 전 행이 같은 값인 센서 열 13개(Z2축 8개, `_min` 5개)는 테이블에는 저장하고 조회·센서 비교에서는 뺍니다.
  - 같은 `SerialNo`·같은 시각에 합격·불합격 행이 한 쌍씩 붙은 경우가 99쌍 있습니다. 두 행 모두 보존하고 `is_serial_conflict`로 표시합니다 (대리 키 `record_id`). **불합격 99건이 전부 이 쌍에 속해**, 중복 쌍을 빼면 불합격이 0건이 됩니다. 쌍 안의 두 행은 센서 값이 99쌍 모두 달라 서로 다른 가공 기록으로 보이지만, SerialNo가 겹친 이유는 확인하지 못했습니다.
- **적재·갱신:** `api/load_machining_quality.py` (멱등 upsert, 적재 전후 행 수 출력). 원본 시각은 `source_received_at`에 그대로 두고, 조회 기준 시각 `received_at`은 `--replay-start`로 옮길 수 있습니다.

```bash
# compose (api 이미지 사용) - 원본 시각 그대로
docker compose run --rm -v ./data:/data:ro api python load_machining_quality.py --csv /data/raw/precision_machining_quality_dataset.csv
# 라이브 데모용 재생: 원본 첫 행이 지금이 되도록 received_at을 원본 간격 그대로 옮김 (약 55시간에 걸쳐 "도착")
docker compose run --rm -v ./data:/data:ro api python load_machining_quality.py --csv /data/raw/precision_machining_quality_dataset.csv --replay-start now
```

- 조회는 항상 `received_at <= 지금`인 행만 봅니다 (재생 중 아직 도착하지 않은 행 숨김). 자연어 질의는 "2022년 8월 24일"처럼 원본 날짜로 물으면 원본 시각 기준으로 조회합니다.
- Helm(`machiningData.enabled`, 서버에서 켬): CSV는 `deploy.sh`가 로컬 `data/raw/`에서 ConfigMap으로 올리고, 설치·업그레이드 훅 Job이 테이블이 비었을 때만 재생 적재, CronJob이 3일마다 03:00 KST 재생을 다시 시작합니다.

## 실행

Docker와 Docker Compose가 필요합니다.

```bash
git clone https://github.com/pmhllll12/mini-mes.git
cd mini-mes
docker compose up --build -d
```

- API 문서(Swagger): http://localhost:8001/docs
- Prometheus: http://localhost:9090 / Grafana: http://localhost:3000 (admin/admin)
- 호스트 포트는 `docker-compose.yml`의 `8001:8000`에서 바꿀 수 있습니다.

### 설비 시뮬레이터

실제 설비 데이터가 아니라, 정상 패턴과 이상 패턴을 섞어 생성하는 가상 데이터입니다.
1회 전송이 `--window-sec`초 분량의 생산실적이고, 생산 수량은 사이클타임과 구간 길이에서 계산합니다.
불량이 발생한 생산실적 건에는 해당 `production_log_id`를 가리키는 품질 이벤트(불량 유형: scratch/dimension_out/burr/discoloration)를 함께 전송하며, ANOMALY 구간에서는 `dimension_out` 비중이 높아지도록 가중치를 다르게 둡니다.
`--drift-rate`를 주면 사이클타임·불량률이 여러 구간에 걸쳐 서서히 나빠지는 점진적 열화도 만듭니다 (기본 0 = 끔, 열화 경보 평가용).

```bash
cd simulator
python3 simulate.py --api-url http://localhost:8001 --interval 2 --anomaly-rate 0.2 --max-ticks 30
```

계속 데이터를 흘려보내려면 compose의 `sim` 프로필을 씁니다 (api 이미지에 `simulator/`를 마운트해 실행, 이상 5%·열화 1%). 기본 `docker compose up`에는 포함되지 않으며, 이상탐지 학습용 정상 데이터를 만들 때는 먼저 멈춥니다.

```bash
docker compose --profile sim up -d simulator   # 시작 (Docker를 다시 켜도 자동 재시작)
docker compose stop simulator                  # 학습 데이터 만들기 전에 정지
```

### 조회 예시

```bash
# 전체 설비 OEE를 한 번에
curl "http://localhost:8001/oee?hours=1"

# 특정 설비 2개만
curl "http://localhost:8001/oee?equipment_ids=EQ-001&equipment_ids=EQ-003&hours=1"

# 전체 설비 최근 1시간 이상탐지 결과
curl "http://localhost:8001/anomalies?hours=1"

# 전체 설비 생산실적을 CSV로
curl "http://localhost:8001/export/production-logs?start=2020-01-01T00:00:00Z" -o report.csv

# 일일 리포트: 어제(KST) 분 생성 → 최근 7일을 CSV로 (Helm에서는 CronJob이 매일 00:10에 생성, compose에서는 직접 호출)
curl -X POST "http://localhost:8001/reports/daily"
curl "http://localhost:8001/reports/daily?format=csv" -o daily_report.csv
```

```json
{
  "equipment_id": "EQ-001",
  "availability": 0.8865,
  "quality_rate": 0.9375,
  "oee": 0.8311,
  "total_qty": 112,
  "total_defect": 7
}
```

## 이상탐지 (예지보전)

`anomaly-worker/`는 API와 분리된 별도 컨테이너로, 생산실적을 두 탐지기로 판정해 경보를 두 갈래로 냅니다.
설계 과정·모델별 비교·전체 평가 표는 **[이상탐지 상세 문서](docs/anomaly-detection.md)**([GitHub Pages](https://pmhllll12.github.io/mini-mes/anomaly-detection/))에 정리했습니다.

| | 급변 경보 | 열화 경보 |
|---|---|---|
| 잡는 것 | 한 구간에서 크게 튀는 이상 (공구 파손 등) | 여러 구간에 걸쳐 서서히 나빠지는 열화 (마모 등) |
| 모델 | `/models` — 설비별 Isolation Forest + 범위 이탈 robust z-score (v2), 구간 1건 특징 | `/models/drift` — v2 + 최근 5구간 이동 특징 (`--rolling-window 5`) |
| 결과 | `anomaly_result`에 기록 → `GET /anomalies` | 경보 시작/해제를 `drift_alarm`에 기록 → `GET /drift-alarms`, 판정 건별 점수는 `mes_drift_*` 메트릭 |
| Grafana | "이상 점수 추이", "이상 탐지 횟수" | "열화 점수 추이", "열화 경보 상태" |

- 특징: 생산실적 1건당 사이클타임, 구간당 생산 수량(`qty_good+qty_defect`), 불량률. 기준값·threshold는 모두 학습(정상) 데이터의 99% 분위수로 정합니다.
- 워커는 10초마다 아직 판정하지 않은 최근 24시간 생산실적을 판정합니다. `anomaly_result`에 log_id가 없어 생산실적의 `ts`를 그대로 쓰고 `(equipment_id, ts)`로 중복 기록을 막으며, 학습 구간(`train_end` 이전)은 판정하지 않습니다.
- 모델 파일이 없으면 죽지 않고 `모델 없음` 로그를 남기고 대기하며, 학습이 끝나면 재시작 없이 새 모델을 읽습니다. 모델은 `anomaly_models` 볼륨(`/models`)에 저장돼 컨테이너를 재시작해도 유지됩니다.
- 열화 경보는 2구간 연속 열화 판정 **또는** 사이클타임 CUSUM 초과면 시작하고, 현재 구간 사이클타임이 기준선 근처(z < 1.5)로 2구간 연속 돌아오면 해제합니다. 급변으로 판정된 구간은 판단을 보류합니다(중복 경보·깜빡임 방지). 값은 `DRIFT_*` 환경변수로 바꾸거나 끌 수 있습니다.

### 학습 (정상 데이터만 사용)

모델은 **정상 데이터만으로** 학습합니다. 이상이 섞인 구간이 들어가지 않도록 `train.py`는 학습 구간 시작(`--since`)을 반드시 받습니다.

```bash
# 1) 정상 전용 시뮬레이터를 돌리기 직전 시각을 기록
TRAIN_SINCE=$(date -u +%Y-%m-%dT%H:%M:%SZ)

# 2) 이상 비율 0으로 학습용 데이터 생성 (설비당 300건)
(cd simulator && python3 simulate.py --api-url http://localhost:8001 --interval 0 --anomaly-rate 0 --max-ticks 300)

# 3) 그 구간만으로 설비별 모델 학습 (anomaly_models 볼륨에 저장)
docker compose run --rm anomaly-worker python train.py --since "$TRAIN_SINCE"
#    열화 경보용 모델 (선택) - 없으면 급변 판정만 동작
docker compose run --rm anomaly-worker python train.py --since "$TRAIN_SINCE" --rolling-window 5 --model-dir /models/drift

# 4) 워커 로그 확인 (모델 로드 → 이후 들어오는 생산실적 판정)
docker compose logs -f anomaly-worker
```

학습 구간 안에 다른 시뮬레이터(이상 비율 > 0)가 동시에 데이터를 보내고 있으면 안 됩니다. 나중에 학습할 때는 `--until`로 정상 구간의 끝 시각도 지정합니다.

> **주의:** `docker compose down -v`는 DB 볼륨(`mes_pgdata`)과 함께 **모델 볼륨(`anomaly_models`)도 지웁니다.** 그 뒤에는 워커가 `모델 없음` 상태로 대기하므로, 위 1)~3)을 다시 실행해 재학습해야 합니다.

### 성능 평가

> **이 결과는 시뮬레이터가 만든 가상 데이터 기준이며 실제 설비 성능이 아니다.**

시뮬레이터에 `--labels-file`을 주면 `POST /production-logs` 응답의 `(equipment_id, ts)`와 이상 여부를 `simulator/labels.jsonl`(`.gitignore` 대상, DB에는 저장하지 않음)에 남기고, `evaluate/evaluate.py`가 이를 워커 판정과 `(equipment_id, ts)`로 맞춰 precision/recall/F1을 계산합니다. 학습 데이터와 평가 데이터는 **서로 다른 시뮬레이터 실행분**이고, 설계를 바꾼 뒤에는 새로 만든 실행분으로만 공식 수치를 냅니다. 평가 명령은 [상세 문서](docs/anomaly-detection.md#평가-방법)에 있습니다.

**급변 판정 (현재 모델 v2)**

| 항목 | 값 |
|---|---|
| 학습 데이터 | 설비당 300건 (총 900건), `--anomaly-rate 0` 실행분, 2026-09-28 03:36:04~03:36:12 UTC |
| 평가 데이터 | 설비당 500건 (총 1500건), `--anomaly-rate 0.2` 별도 실행분(v2 설계 이후 생성), 04:22:05~04:22:19 UTC — 학습 구간과 겹침 없음 |
| 평가 데이터 이상 비율 | 19.3% (289 / 1500) |
| threshold | 학습 데이터 점수의 99% 분위수 — EQ-001 1.0009, EQ-002 1.0002, EQ-003 1.1228 (평가 데이터로 조정하지 않음) |

| 설비 | 평가 건수 | 이상 비율 | TP | FP | FN | TN | Precision | Recall | F1 |
|---|---|---|---|---|---|---|---|---|---|
| EQ-001 | 500 | 17.4% | 87 | 6 | 0 | 407 | 0.935 | 1.000 | 0.967 |
| EQ-002 | 500 | 20.2% | 101 | 11 | 0 | 388 | 0.902 | 1.000 | 0.948 |
| EQ-003 | 500 | 20.2% | 101 | 8 | 0 | 391 | 0.927 | 1.000 | 0.962 |
| **전체** | 1500 | 19.3% | 289 | 25 | 0 | 1186 | **0.920** | **1.000** | **0.959** |

- 같은 평가 데이터에서 이전 모델(v1, Isolation Forest 단독)은 P 0.812 / R 0.388 / F1 0.525였습니다. **v1의 recall이 낮았던 원인:** Isolation Forest는 학습 범위 밖의 값을 얼마나 멀리 벗어났는지와 관계없이 같은 점수로 매겨(점수 포화), 사이클타임만 크게 벗어난 이상이 정상 경계와 구분되지 않았습니다 → 범위 밖으로 멀어질수록 커지는 robust z-score를 결합해 해결.
- recall 1.000은 시뮬레이터의 급변 이상(사이클타임 2~3.5배)이 정상(±5%)에서 매우 멀리 떨어진 쉬운 이상이기 때문입니다. 평가 데이터 기준 오탐률은 약 2.1%(25/1211)입니다.

**열화 경보** (점진적 열화 모드 `--drift-rate`: 20구간 동안 사이클타임 1.0→1.3배, 불량률 3→10%)

- 점진적 열화에는 v2의 recall이 0.407로 낮고, 이동 구간 특징(열화 경보 모델)은 0.612로 더 일찍 잡습니다(진행도 50~75% 구간 recall 0.44 → 0.95). 대신 급변 이상 직후로 경보가 번져 급변 판정에 쓰면 F1이 0.970 → 0.861로 떨어지므로, 두 경보를 나눴습니다.
- 열화 경보 평가 실행분(2026-10-01, 1500건, 에피소드 26개, 값은 별도 검증 실행분에서 고정): 에피소드 26/26 감지(이전 규칙 21/26), 에피소드당 경보 1.00번, 첫 경보는 20구간 중 9번째(중앙값, 이전 10번째). 열화가 끝난 뒤 경보가 꺼지기까지 중앙값 1구간(이전 4구간)이고, 오경보는 정상 1000구간당 1.1로 같습니다. 열화 초반(진행도 25% 미만)은 여전히 대부분 놓칩니다. 경보 정책은 `evaluate/drift_alarm_eval.py`로 오프라인 재생해 비교합니다.

**실제 데이터(정밀가공 KAMP) 오프라인 평가** (2026-10-13, `evaluate/machining_anomaly_eval.py`, [상세](docs/anomaly-detection.md#실제-데이터-적용-정밀가공-품질kamp-오프라인-평가-2026-10-13))

- 같은 v2 모델을 중복이 아닌 합격 행으로만 학습하고, 불합격 99건(전부 SerialNo 중복 쌍)을 이상으로 평가했습니다. 쌍 안의 두 행은 센서 값이 달라 행 단위로 나눴습니다.
- 결과: AUC 약 0.59, 워커 기본 기준값(0.99)에서 recall 0.004. 쌍의 합격 행을 정상에 넣든 빼든 비슷합니다. 같은 쌍 안에서는 불합격 쪽 점수가 높은 비율이 0.75입니다.
- 원인: 불합격은 센서 몇 개(예: `spindle_load_std`, 단독 AUC 0.91)에서만 조금 이동한 것이라, "얼마나 드문가"를 보는 비지도 점수에는 잘 드러나지 않습니다. 비지도 워커에는 적용하지 않았습니다.
- **지도 학습**(`evaluate/machining_supervised_eval.py`, 쌍의 두 행을 같은 쪽에 두는 교차검증과 시간 순 분할): 로지스틱 회귀 AUC 0.988 / F1 0.942, 랜덤 포레스트 AUC 0.997 / F1 0.993 (교차검증). 쌍의 합격 행 오탐 0, 센서로 중복 여부를 가리는 대조 실험 AUC 약 0.5라 중복 기록이 아니라 불합격 자체를 구분합니다. 다만 스핀들 부하 3개로 만든 규칙 하나(깊이 2 트리)로도 F1 0.92라, 라벨이 이 신호로 매겨졌을 가능성이 있고 설비 1대·3일 데이터라 일반화는 확인하지 못했습니다.
- **서비스 적용 (배치 예측, 2026-10-14):** `anomaly-worker/machining_predict.py`가 원본 08-23~24(675행, 불합격 65)로 로지스틱 회귀를 학습하고, 08-25(410행)만 예측해 `machining_prediction`에 저장합니다. `/machining-quality/summary`의 `prediction`이 도착한 행의 예측 vs 실제 판정을 보여 줍니다. 로컬 결과: 예측 불합격 32, 실제 불합격 34 중 32 일치(precision 1.000, recall 0.941, 오탐 0, 쌍의 합격 행 오탐 0). 실시간이 아니라 실행 시 한 번에 예측하는 배치이고, 위 해석 주의가 그대로 적용됩니다 (모델은 예측 결과를 보기 전에 두 후보 중 더 단순한 쪽으로 고정).

```bash
docker compose run --rm anomaly-worker python machining_predict.py [--train-until 2022-08-25] [--dry-run]   # 적재 후 1회
```

## 비전검사

> **이 결과는 공개 데이터셋(MVTec AD, NEU-DET)의 평가 분할 기준이며 실제 생산 라인 성능이 아니다.** 검사 이미지와 설비(EQ-001~003)의 연결은 시뮬레이터가 배정한 가상 연결입니다.

학습은 로컬 GPU에서 PyTorch로 하고, 서비스는 ONNX로 변환한 모델을 `vision-worker` 컨테이너가 **CPU에서 PyTorch 없이** 실행합니다. 데이터 분할·학습 규칙·학습과 서비스의 일관성 확인·전체 결과는 **[비전검사 상세 문서](docs/vision.md)**([GitHub Pages](https://pmhllll12.github.io/mini-mes/vision/))에 정리했습니다.

- `POST /inspections`로 이미지를 받으면 API는 `pending`으로 저장만 하고, 워커가 대기 건을 하나씩(`FOR UPDATE SKIP LOCKED`) 판정합니다. 결과 기록과 불량일 때의 `quality_event` 생성은 한 트랜잭션입니다.
- 모델이 없는 제품 종류는 `pending`으로 남기고, 모델 파일이 바뀌면 재시작 없이 다시 읽습니다. 깨진 이미지는 `error`로 남기고 다음 건으로 넘어갑니다.
- 기존 이상탐지와 같은 원칙: PatchCore는 정상 이미지만 학습하고, threshold는 val 분할에서 정하며 test는 한 번만 평가합니다.

| 제품 | 데이터 | 모델 | test 결과 |
|---|---|---|---|
| `metal_nut` | MVTec AD | PatchCore (wide_resnet50_2) | image AUROC 0.998, P 0.939 / R 1.000 / F1 0.968 |
| `screw` | MVTec AD | PatchCore (wide_resnet50_2) | image AUROC 0.954, P 0.903 / R 0.949 / F1 0.926 |
| `steel_surface` | NEU-DET (6종) | YOLO11n | mAP50 0.747, mAP50-95 0.439 (crazing AP50 0.385로 가장 약함) |

CPU 추론 시간(로컬 i7-8700, 디코딩 포함 평균)은 metal_nut 0.31초, screw 0.43초, steel_surface 0.05초이고, 모델 3개를 올린 워커는 메모리를 약 2GiB 씁니다.

```bash
# 학습 환경 (Windows + CUDA, 설치 순서는 vision/requirements.txt 주석)
.venv-vision/Scripts/python.exe vision/check_env.py
# 데이터 분할 (원본은 data/raw/mvtec_ad, data/raw/neu_det - 커밋하지 않음)
.venv-vision/Scripts/python.exe vision/prepare_mvtec.py
.venv-vision/Scripts/python.exe vision/prepare_neu.py
# 학습 (지표는 MLflow mlruns/에 기록)
.venv-vision/Scripts/python.exe vision/train_anomaly.py --category metal_nut
.venv-vision/Scripts/python.exe vision/train_anomaly.py --category screw
.venv-vision/Scripts/python.exe vision/train_yolo.py
# ONNX 변환 → vision/export/<product_type>/ (PyTorch와 출력 비교, 오차가 크면 실패)
.venv-vision/Scripts/python.exe vision/export_onnx.py patchcore vision/models/metal_nut_wide_resnet50_2
.venv-vision/Scripts/python.exe vision/export_onnx.py patchcore vision/models/screw_wide_resnet50_2
.venv-vision/Scripts/python.exe vision/export_onnx.py yolo vision/models/neu_yolo11n_e100_640
# 시뮬레이터용 검사 이미지 풀 (test 분할만)
.venv-vision/Scripts/python.exe vision/make_inspection_pool.py

# 서비스: vision-worker가 vision/export를 읽고, 시뮬레이터가 이미지 풀에서 검사 이미지를 보냄
docker compose up -d --build vision-worker
docker compose --profile sim up -d simulator
# 화면: http://localhost:8001/inspect
```

## RAG 문서 검색 (11주차, 진행 중)

> **검색 대상 문서는 모두 직접 작성한 가상 문서입니다** ([docs/rag-corpus/](docs/rag-corpus/README.md)). 실제 공정 문서가 아니므로, 이후 원인분석 에이전트 평가는 "근거를 제대로 찾아 인용하는가"를 보는 것이지 실제 원인을 맞히는지가 아닙니다.

- 문서 28개(공통 절차 1, 제품별 작업표준서 3, 불량 유형별 조치 기준 15, 과거 원인분석 보고서 9)를 `##` 절 단위 조각 157개로 나눠 pgvector에 저장합니다. 별도 벡터 DB는 없습니다.
- 임베딩: 로컬 `intfloat/multilingual-e5-small`(MIT, 384차원) 공식 ONNX를 API 안에서 **onnxruntime으로 실행**합니다 (torch 없음, sentence-transformers 결과와 최대 오차 1e-7 확인). Gemini 임베딩(`gemini-embedding-001`)도 같은 인터페이스로 붙어 있습니다 (평가는 무료 한도를 써서 보류).
- 적재는 멱등입니다. 바뀐 문서만 다시 나누고, 지정한 모델의 임베딩이 없는 조각만 임베딩합니다 (157개 13초, 변경 없으면 0.1초).
- 검색은 조건(제품·불량 유형·문서 종류)을 건 정확 검색이고 약 20ms입니다. 제품 조건을 주면 공통 문서도 함께 찾습니다.
- 메모리: fp32 모델을 쓰면 API 프로세스가 약 0.9~1.2GiB로 늘어납니다 (가중치 470MB, 그중 단어 사전 임베딩이 약 380MB). int8 양자화본(`download_rag_model.py --int8`, 118MB)은 아래 평가에서 품질이 같고 메모리가 절반이라 Helm 차트 기본값을 int8로 두었습니다 (k3d에서 api 파드 약 0.5GiB).

### 검색 평가 (12-04, `evaluate/rag_eval.py`)

질문 50개(증상→조치 기준 30, 작업표준서 11, 과거 사례 9, 그중 조건 있는 질문 9)로 정답 문서가 몇 위에 오는지 쟀습니다. 문서 단위 채점(조각 상위 20개를 문서로 묶음), ONNX 스레드 1개(서버 설정), Windows PC CPU.

| 방식 | hit@1 | hit@3 | MRR | 질문당 시간 | 최대 메모리 |
|---|---|---|---|---|---|
| 키워드(BM25, 한글 2-gram) | 0.88 | 1.00 | 0.940 | 0.3ms | 54MB |
| e5-small fp32 | 0.84 | 0.98 | 0.908 | 13ms | 1,146MB |
| e5-small int8 | 0.84 | 0.98 | 0.911 | 9ms | 550MB |

- **int8은 fp32와 순위가 거의 같고**(50개 중 3개만 순위가 다름) 메모리는 절반, 속도는 1.5배입니다.
- **키워드 검색이 임베딩보다 조금 높게 나왔습니다.** 질문과 문서를 같은 사람이 써서 문서 단어를 그대로 쓴 질문이 많기 때문으로 봅니다. 이 평가 세트로는 "임베딩이 키워드보다 낫다"를 보여 주지 못합니다. 반대로 임베딩이 놓친 질문(예: "너트 아랫면이 위로 온 채로 카메라 앞에 들어와요" → 뒤집힘 조치 기준이 4~5위)은 키워드가 1위로 찾아서, 두 방식을 섞는 검색(하이브리드)을 다음 개선 후보로 둡니다.
- 1위가 아닌 질문 대부분은 같은 불량의 과거 사례(RCA)가 조치 기준보다 먼저 나온 경우입니다. 정답은 평가 전에 정한 그대로 두었습니다.
- 질문·문서가 모두 가상이고 문서가 28개뿐이라 실제 성능이 아니라 **방식 간 비교용** 수치입니다.


```bash
# 모델 받기 (models/rag/, gitignore) → compose가 api에 마운트
python tools/download_rag_model.py          # --int8 이면 양자화본도 (pip install onnx)
docker compose up -d --build api
# 적재 (docs/rag-corpus/도 compose가 마운트)
docker compose exec api python load_rag_corpus.py
curl -G localhost:8001/rag/search --data-urlencode "q=나사산 꼭대기가 뭉개졌다" -d product_type=screw -d k=3
# 검색 평가 (DB 없이 메모리에서, 방식마다 새 프로세스로 메모리 측정)
.venv-api/Scripts/python.exe evaluate/rag_eval.py
```

## 자연어 질의 (LLM function calling)

`POST /query`에 질문을 보내면 LLM이 **읽기 전용 도구**를 골라 호출하고, 그 결과로 답합니다. LLM은 SQL을 만들지 않습니다.
설계·평가·발견한 문제는 **[자연어 질의 상세 문서](docs/nlq.md)**([GitHub Pages](https://pmhllll12.github.io/mini-mes/nlq/))에 정리했습니다.

![자연어 질의 응답 예시](docs/assets/images/nlq-query.png)

*`POST /query` 응답 예시 (2026-09-30 평가에서 저장한 실제 응답을 질문 → 도구 호출(근거) → 답변 순으로 표시, 도구 결과는 설비 1개만 발췌). LLM은 SQL 없이 `get_daily_reports`만 골라 호출하고, 답변 수치는 도구 결과와 같습니다.*

```bash
curl -X POST http://localhost:8001/query -H 'Content-Type: application/json' \
     -d '{"question": "최근 1시간 EQ-002에서 가장 많이 나온 불량 유형은?"}'
# -> answer + tool_calls: [{"name": "get_defect_summary", "input": {"equipment_ids": ["EQ-002"], "start": "...", "end": "..."}, "ok": true, "result": {...}}]
```

- 도구 8개: `list_equipment`, `get_oee`, `get_defect_summary`, `get_anomalies`, `get_drift_alarms`, `get_daily_reports`(읽기 전용, 없는 날짜는 만들지 않고 알려줌), `get_machining_quality_summary`·`get_machining_quality_records`(정밀가공 KAMP 데이터, 10-13 추가 — 결과에 데이터 보유 기간을 넣어 없는 기간은 없다고 답하게 함, 로컬 `qwen3:8b`와 Gemini `gemini-2.5-flash`로 질문 3~4개씩 확인, 평가 세트에는 아직 없음) — 결과 필드 이름에 단위를 드러냄(`불량수량_개` 등), 기존 조회 API와 같은 계산 코드를 재사용 (`api/nlq_tools.py`)
- 인자 검증: 등록된 설비만, 시간대가 있는 ISO 8601, 최대 30일. 잘못된 인자는 오류 메시지를 LLM에 돌려줘 스스로 고치게 합니다.
- 응답에 **호출한 도구·인자·결과**를 함께 돌려줘 답변의 근거를 확인할 수 있습니다. 도구 호출은 최대 3라운드, 그 뒤에는 도구 없이 답변만 받습니다.
- 제공자 두 가지 (`api/nlq_providers.py`): Claude(`claude-opus-5`, strict 도구, 거절 시 서버측 `fallbacks="default"`) / Gemini(`gemini-flash-latest`, 수동 function calling). 요청의 `provider`, 환경변수 `NLQ_PROVIDER`, 키가 있는 제공자 순으로 고릅니다.
- **API 키는 `.env`에만** 넣습니다: `cp .env.example .env` 후 `ANTHROPIC_API_KEY` / `GEMINI_API_KEY` 입력 (`.env`는 커밋되지 않음). 키가 없으면 `/query`만 503이고 다른 API는 그대로 동작합니다.
- 메트릭: `mes_nlq_requests_total{provider,outcome}`, `mes_nlq_tool_calls_total{provider,tool,ok}` — Grafana "자연어 질의 요청", "자연어 질의 도구 호출" 패널
- **채팅 화면** `/chat` (`/`도 여기로): 질문을 입력하면 `/query`를 호출해 답변과 근거(도구·인자·결과 표)를 보여 주는 정적 페이지 (`api/static/chat.html`, 외부 라이브러리 없음). compose에서는 http://localhost:8001/chat
  - 첫 방문 시 약 4초 "시스템 부팅 로그" 인트로(`api/static/intro.js`·`intro.css`, `/static`으로 서빙): 탭(세션)당 1회, `?intro=1`이면 강제 재생, 클릭·터치·키 입력으로 건너뛰기, `prefers-reduced-motion`이면 생략. 기존 화면 위에 덮는 오버레이라 질의 기능은 그대로이고, 끝나면 입력창에 포커스. 타이밍은 `intro.js` 상단 상수
  - 상단 링크(Grafana·API 문서·설계 기록·GitHub)는 테두리 버튼으로 표시 (2026-10-15)
- **공개 서버용 남용 방지:** 하루(KST) 질문 수 상한 `NLQ_DAILY_LIMIT`(0이면 없음, 넘으면 429, 남은 횟수는 `GET /query/quota`, 제공자 오류로 답을 못 준 질문은 세지 않음 - 503 과부하는 "잠시 뒤 다시 시도" 안내), 허용 제공자 `NLQ_ALLOWED_PROVIDERS`(요청 본문의 `provider`로 다른 제공자를 못 고르게, 403). 서버에서는 Gemini만·하루 8건 + Traefik의 IP당 rateLimit (아래 "Oracle Cloud K3s 배포")

- 제공자: Claude·Gemini 외에 **OpenAI 호환 어댑터**(`openai_compat`, 로컬 Ollama·OpenAI·Groq 등 설정만으로). 로컬 모델 비교(10-01, RTX 3050, 같은 채점 규칙·1회 실행): **`qwen3:8b` 12/13**(실패 1개는 설비 ID 혼동, 생각 과정 때문에 평균 46초), `llama3.1:8b` 7/13(기간 계산 오류), `qwen2.5:7b-instruct` 6/13(중국어 답변·ID 추측), `granite3.3:8b` 1/13(도구 호출을 텍스트로 출력). 로컬 후보는 `qwen3:8b`뿐이지만 느려서 서비스 기본값은 Gemini 유지 (상세는 docs/nlq.md)

**평가** (`evaluate/nlq_eval.py`, 질문 13개 — 변경 없는 11개는 09-28·29, 새 도구 질문 2개는 09-30 평가): 도구 선택, 설비·기간 인자, 도구 결과를 답변에 그대로 전했는지(근거), 없는 설비·조회 불가 항목·범위 밖 질문에 추측 없이 안내하는지를 채점합니다.

| 제공자 · 모델 (2026-09-28~30) | 평가 완료 | 통과 | 도구 선택 | 설비 인자 | 기간 인자 | 근거 | 안내 문구 | 평균 응답 |
|---|---|---|---|---|---|---|---|---|
| Gemini · `gemini-2.5-flash` | 13 / 13 | **13 / 13** | 11/11 | 10/10 | 10/10 | 4/4 | 2/2 | 4.7초 |
| Claude · `claude-opus-5` | 미평가 (API 크레딧 없음) | | | | | | | |

- 무료 한도 때문에 네 번에 나눠 평가(09-28 8개, 09-29 4개, 09-30 2개, 실행마다 데이터 다름).
- **시간대 혼동 → 수정 (09-30):** 열화 경보 이력 질문에 도구가 경보 11건을 돌려줬는데 "없다"고 답함(당시 채점은 통과). 도구 결과 시각이 UTC, 조회 기간이 KST였던 것이 원인으로 추정 → 도구 결과 시각을 KST로 바꾸고 채점에 경보 설비 근거 검사를 추가한 뒤 재실행해 11건을 모두 전함 (1회 확인). 없는 설비는 도구 실패 후 "등록되지 않은 설비"로 안내, 범위 밖 예측 질문은 도구 없이 거절.
- **건수·수량 혼동 → 수정:** "오늘 EQ-002 최다 불량"에 불량 수량(125개)을 "125건"이라고 답하던 오류가 09-28·09-29 두 번 재현됨. 도구 결과 필드 이름을 `품질이벤트_건수`·`불량수량_개`로 바꾼 뒤 새 데이터로 2회 실행해 두 번 모두 "127개"로 맞게 답함 (DB: 121건·127개). 소수 실행이라 개선의 근거 수준. 채점에 단위(`units`)·언어(`language`, 한국어 여부)·설비 언급(`ids`, 틀리거나 지어낸 설비 ID, 09-30부터 비교 질문의 설비 누락 포함)·필드 나열(`no_dump`, 답 대신 결과 필드명 나열) 검사를 추가해 수정 전 답변은 실패, 수정 후 답변은 통과하는 것을 실제 답변 문장으로 단위 테스트
- 답변 수치를 조회 API로 직접 대조: "최근 24시간 이상 최다 설비 EQ-003, 626건"은 일치. "오늘 EQ-002 최다 불량 dimension_out 217건, scratch도 217건으로 동일"은 **217이 불량 수량(개)인데 건수처럼 표현**했고 실제 이벤트 건수는 213 vs 204라 동률이 아님 — 자동 채점(정답 유형 포함 여부)은 통과했지만 수치 표현은 부정확했습니다.
- 실제 API 호출로 발견해 고친 점: Gemini에 함수 결과를 `role="tool"`로 보내면 400(SDK README 예제와 다름) → `role="user"`로 전송, 일시 과부하(503) 대비 재시도. 제공자 한도 초과(429)는 `/query`도 429로 돌려주고, Gemini 응답에서 분당/하루 한도와 재시도 대기 시간을 꺼내 안내합니다 (이전에는 502 "HTTP 429"만 표시). 그 밖의 제공자 오류는 503입니다 (502는 Cloudflare가 자체 오류 페이지로 바꿔 안내 문구가 사라짐).

## 아키텍처

```
[설비 시뮬레이터] → [FastAPI 수집 API] → [PostgreSQL] ←──(급변 판정 기록)── [anomaly-worker]
                                              ↓                                   │ 급변·열화 판정
                                    [FastAPI 조회/집계 API]                       │
                                              │ /metrics                          │ /metrics(:9100, 열화 경보)
                                              └──────────→ [Prometheus] ←─────────┘
                                                                 ↓
                                                             [Grafana]

[시뮬레이터·/inspect] → POST /inspections → [PostgreSQL] ←── 대기 건 판정·품질 이벤트 생성 ── [vision-worker (ONNX CPU)]
                                                                         /metrics(:9101) → [Prometheus]

[학습 GPU 노드: 집 PC WSL2 · RTX 3050] nvidia_gpu_exporter(127.0.0.1:9835)
   └→ cloudflared(Windows 서비스, 나가는 연결만) ⇒ Cloudflare Access(서비스 토큰) ⇐ https ─ [서버 Prometheus, job gpu-node]
                                                                            └→ [Grafana "학습 GPU" row] → Discord 알림
```

자연어 질의(`POST /query`)는 FastAPI 안에서 LLM이 읽기 전용 도구를 호출해 같은 DB를 조회합니다 (위 "자연어 질의" 절).

## 모니터링 (Prometheus + Grafana)

`docker compose up`만으로 Prometheus·Grafana가 함께 뜨고, Grafana 대시보드가 프로비저닝 파일로 자동 구성됩니다.

- API `/metrics` (Prometheus 포맷) 노출 메트릭
  - `mes_equipment_oee`, `mes_equipment_availability`, `mes_equipment_quality_rate` — 설비별, 스크레이프 시점 기준 최근 1시간 집계
  - `mes_defect_qty` — 설비별·불량유형별, 스크레이프 시점 기준 최근 24시간 불량 수량
  - `mes_machining_records{result}`, `mes_machining_fail_rate` — 정밀가공(KAMP) 최근 1시간에 도착한 가공 건수와 불합격률 (재생 적재일 때 의미, 원본 시각 적재면 비어 있음) — Grafana "정밀가공 불합격률", "정밀가공 도착 건수" 패널
  - `mes_http_requests_total`, `mes_http_request_duration_seconds` — API 요청 수·지연시간 (경로·메서드·상태코드별). 경로는 라우트 템플릿으로 기록하고, 없는 주소는 `unmatched`, 정적 파일은 `/static` 하나로 묶는다
- anomaly-worker `:9100/metrics` 노출 메트릭 (Prometheus가 `anomaly-worker:9100`을 스크레이프, 호스트에는 포트를 열지 않음)
  - `mes_anomaly_score` — 설비별, 직전 판정 주기에 판정한 생산실적 중 최대 이상 점수
  - `mes_anomaly_threshold`, `mes_anomaly_model_loaded` — 설비별 모델 threshold, 모델 로드 여부(1/0)
  - `mes_anomaly_scored_total`, `mes_anomaly_detected_total` — 판정 건수, 이상 판정 건수 (Counter라 워커 재시작 시 0부터 다시 셈. 누적 건수는 `/anomalies` API 기준)
  - 열화 경보: `mes_drift_score`(최근 열화 점수), `mes_drift_threshold`, `mes_drift_model_loaded`, `mes_drift_alarm`(1=경보 중), `mes_drift_detected_total`, `mes_drift_alarm_raised_total`(정상→경보 전환 횟수)
- vision-worker `:9101/metrics` 노출 메트릭 (제품 종류별)
  - `mes_vision_inspections_total{result=ok|defect|error}`, `mes_vision_inference_seconds`(디코딩 포함 추론 시간), `mes_vision_score`(점수 분포), `mes_vision_threshold`, `mes_vision_model_loaded`, `mes_vision_pending`(판정 대기 건수)
- Prometheus: http://localhost:9090 (설정: `monitoring/prometheus/prometheus.yml`, 10초 간격으로 API `/metrics` 스크레이프)
- Grafana: http://localhost:3000 (admin/admin, 로컬 전용 기본 계정) — "mini-mes 개요" 대시보드가 자동으로 로드됨
  - 이상탐지 패널: "이상 점수 추이"(설비별 점수 + 점선 threshold), "이상 탐지 횟수 (최근 1시간)", "열화 점수 추이", "열화 경보 상태"(경보 여부 + 최근 1시간 경보 횟수)
  - 비전검사 패널: "비전검사 판정 건수", "비전검사 불량 판정률", "검사 점수 / 판정 기준", "검사 추론 시간 p95", "비전검사 대기 건수·모델 상태" (12-03 브라우저로 렌더링 확인)
  - 자연어 질의 패널: "자연어 질의 요청 (최근 1시간, 제공자·결과별)", "자연어 질의 도구 호출 (최근 1시간)"
  - 상단 링크: "자연어 질의 채팅", "API 문서" (원본은 compose 주소 `http://localhost:8001/`, 차트에서 외부 공개를 켜면 `https://<host>/`로 바꿔 넣음)
  - 프로비저닝 파일: `monitoring/grafana/provisioning/`(datasource·dashboard·alerting 등록), `monitoring/grafana/dashboards/mini-mes.json`(대시보드 정의)

### 알림 (Grafana Alerting → Discord)

`monitoring/grafana/provisioning/alerting/alerting.yml`로 알림 규칙과 수신처가 자동 등록됩니다 (Grafana "Alerting > Alert rules"의 `mini-mes` 폴더).

![Grafana 알림 규칙](docs/assets/images/grafana-alerts.png)

*Grafana 알림 규칙 4개 (프로비저닝, 2026-09-29 화면 — 이후 학습 GPU 규칙 2개 추가). 급변 이상이 섞인 실행분 직후라 EQ-003의 "급변 이상 다발"이 발생 중입니다. 발생·해제 시 Discord로 전송됩니다.*

| 규칙 | 조건 | 심각도 |
|---|---|---|
| 열화 경보 | 설비별 `mes_drift_alarm == 1`이 30초 지속 | warning |
| 급변 이상 다발 | 최근 10분 판정 중 이상 비율 > 20% (판정 5건 이상일 때만). 건수가 아닌 비율이라 시뮬레이터 기본 이상 비율(5%)에서는 울리지 않음 | warning |
| 수집 대상 다운 | api·워커 `up == 0`이 1분 지속 | critical |
| 이상탐지 모델 없음 | `mes_anomaly_model_loaded == 0`이 5분 지속 | warning |
| GPU 온도 위험 | 학습 GPU(`job="gpu-node"`) 온도 > 75°C가 5분 지속 | warning |
| GPU 노드 다운 | `up{job="gpu-node"} == 0`이 2분 지속. "수집 대상 다운"은 api·anomaly-worker job만 보므로 별도 규칙 (집 PC는 꺼질 수 있어 warning) | warning |

- 수신처: Discord 웹훅. URL은 `.env`의 `DISCORD_WEBHOOK_URL`(Helm은 `<release>-alerting` Secret, `infra/k3s/deploy.sh`가 `.env`에서 만듦)으로만 받습니다. 알림은 `알림 이름 + 설비`로 묶고 30초 대기 후 발송, 계속되면 4시간마다 재발송, 해소되면 해소 알림.
- URL이 없으면 Grafana가 시작하지 못하므로(`could not find webhook url`) 연결되지 않는 예약 도메인(`.invalid`)을 기본값으로 둡니다. 규칙은 평가·표시되고 발송만 실패합니다.
- 메시지 형식(알림 템플릿 `mini-mes`): 제목 `🔴 급변 이상 다발 · EQ-003`(긴급이면 `[긴급]`, 해소되면 `✅ 해소 · ...`), 본문은 요약과 조회 경로 두 줄. Grafana 기본 템플릿의 라벨 목록·localhost 링크는 뺌 (휴대폰 알림에서 읽기 쉽게)
- 알림 문구의 템플릿은 `{{ $labels.equipment_id }}`처럼 `$` 하나로 씁니다 (Grafana 11.3은 없는 환경변수 이름은 치환하지 않고, `$$`는 그대로 남김 — 확인함).
- 확인 (2026-09-29, compose): 이상 비율 50%·열화 모드 실행에서 "열화 경보"·"급변 이상 다발"이 설비 3대 모두 firing, 문구에 설비 ID·비율(61~68%) 표시. k3d(차트 0.7.0)에서 Secret 없이 규칙 4개 등록, Secret을 만들면 URL이 교체되는 것 확인. 실제 Discord 채널로 설비별 `[FIRING:1] 열화 경보 EQ-001 (mini-mes warning)` 메시지 수신 확인
- 알림 메시지의 Source·Silence 링크는 Grafana 외부 주소(`GF_SERVER_ROOT_URL`) 기본값인 `http://localhost:3000`을 가리킵니다. 서버에서는 접속 방식(SSH 터널 포트)에 맞춰 지정해야 합니다 (미처리)

## 테스트 / CI

`push`, `pull_request` 시 GitHub Actions(`.github/workflows/ci.yml`)가 다음 작업을 실행합니다.

- `test`: 의존성 설치 → 코드 문법 검사(ruff) → API 테스트(pytest). 테스트는 Postgres 서비스 컨테이너에 `db/schema.sql`을 적용한 뒤 그 위에서 동작합니다.
- `anomaly-worker-test`: ruff(`anomaly-worker`, `evaluate`) → 워커 단위 테스트(특징 추출, 점수·threshold 계산, 모델 저장/로드, 모델 없음 처리) → 평가 지표(precision/recall/F1) 단위 테스트. DB 없이 실행됩니다.
- `vision-worker-test`: ruff → vision-worker 테스트(전처리·후처리, 판정 기록·품질 이벤트 연결·오류 처리·모델 없는 종류 보류, 메트릭). ONNX 모델 없이 가짜 판정기로 돌고, 판정 흐름 테스트를 위해 Postgres 서비스 컨테이너를 씁니다.
- `mcp-test`: `api/requirements-mcp.txt`만 설치(API 요구사항과 uvicorn 버전 충돌) → MCP 서버 테스트(도구 목록·실제 DB 조회·오류·읽기 전용 트랜잭션). Postgres 서비스 컨테이너 사용.
- `chart`: 차트 복사본(`files/schema.sql`, `files/grafana-dashboard.json`, `files/grafana-alerting.yml` 등)이 원본과 같은지 diff로 검사 → `helm lint` → `helm template`(모니터링·워커 켬/끔, 비전 워커 켬, 학습 GPU 수집 인증 방식별).
- `docker-build`: 위 작업들이 통과하면 API·anomaly-worker·vision-worker 이미지를 빌드합니다.

로컬에서 테스트를 돌리려면 Postgres가 필요합니다 (예: `docker compose up -d db`로 이미 띄워둔 DB를 사용해도 됩니다).
각 테스트가 넣은 행(생산실적·품질 이벤트·이상 판정, 워커가 테스트용 생산실적을 판정한 결과 포함)은 `api/tests/conftest.py`의 fixture가 테스트 종료 시 지우고, 바뀐 설비 status도 되돌리므로 개발용 DB에 테스트 데이터가 남지 않습니다. 디버깅용으로 남기려면 `KEEP_TEST_DATA=1 pytest`로 실행합니다.

```bash
cd api
pip install -r requirements.txt -r requirements-dev.txt
ruff check .
pytest -v
```

워커·평가 단위 테스트는 DB 없이 실행됩니다 (Python 3.12 기준, scikit-learn 버전 고정).

```bash
pip install -r anomaly-worker/requirements-dev.txt
ruff check anomaly-worker evaluate
(cd anomaly-worker && pytest -v)
(cd evaluate && pytest -v)
```

vision-worker 테스트는 판정 흐름 테스트만 Postgres가 필요합니다(`DATABASE_URL`이 없으면 건너뜀). 실행 중인 compose DB에 돌리면 떠 있는 vision-worker가 테스트용 검사를 먼저 가져갈 수 있으니, 별도 DB를 씁니다.

```bash
pip install -r vision-worker/requirements-dev.txt
ruff check vision-worker
(cd vision-worker && DATABASE_URL=postgresql://... pytest -v)
```

`oee.py`의 가동률 계산은 `run_time`이 `planned_time`을 넘어도 1.0을 넘지 않도록 상한을 두는데, `api/tests/test_oee_unit.py`에서 이 상한이 실제로 지켜지는지 단위 테스트로 검증합니다.

## K3s/Helm (로컬 검증)

`charts/mini-mes/`에 api·db·이상탐지 워커·비전검사 워커·Prometheus·Grafana를 옮기는 Helm 차트가 있습니다. 이 절은 k3d(또는 minikube) 로컬 검증 절차이고, 서버 배포는 아래 [Oracle Cloud K3s 배포](#oracle-cloud-k3s-배포-terraform-운영-중)를 참고하세요.

- DB 접속 정보(`POSTGRES_USER`/`PASSWORD`/`DB`, `DATABASE_URL`)는 Secret(`templates/secret.yaml`)로 관리
- DB 저장소는 PersistentVolumeClaim(`templates/db-pvc.yaml`, 기본 1Gi) — Pod를 지워도 데이터가 유지되는 것까지 확인함
- api는 `/health` 기반 readiness/liveness probe 설정, DB가 연결을 받을 때까지 기다리는 initContainer(`wait-for-db`, `pg_isready`) — compose의 `depends_on: condition: service_healthy`에 해당
- anomaly-worker(`templates/anomaly-worker-*.yaml`, `values.yaml`의 `anomalyWorker.enabled`로 켜고 끔)
  - 모델은 PVC(`<release>-anomaly-models`, 기본 100Mi)의 `/models`에 저장 — 파드를 지워도 모델이 유지되는 것까지 확인함
  - 판정 중복을 막기 위해 replicas 1, PVC가 ReadWriteOnce라 `Recreate` 전략
  - 워커는 DB 연결 실패·모델 없음에도 죽지 않으므로 probe는 메트릭 포트(9100) TCP 확인. `<release>-anomaly-worker` Service로 `/metrics` 노출
- vision-worker(`templates/vision-worker-*.yaml`, `visionWorker.enabled`, **기본 꺼짐**)
  - 모델(합계 약 550MB)은 이미지에 넣지 않고 PVC(`<release>-vision-models`, 기본 1Gi)에 `kubectl cp`로 올립니다. 워커가 파일 변경을 감지해 재시작 없이 읽습니다.
  - anomaly-worker와 같이 replicas 1·`Recreate`, 메트릭 포트(9101) TCP probe, `<release>-vision-worker` Service. 메모리 제한은 `visionWorker.resources`로 (모델 3개 기준 약 2GiB 사용)
  - 12-03 k3d(k3s v1.36.4) 확인: 설치 → 모델 `kubectl cp` → 재시작 없이 로드·판정, 워커 메모리 약 2.2GiB(`kubectl top`)
- 검사 이미지 공급(차트 0.11.0, 서버 values에서 켬): `simulator.inspection.enabled`면 시뮬레이터가 PVC(`<release>-inspection-pool`)의 이미지 풀에서 설비별 구간마다 `rate`(기본 0.1) 확률로 `POST /inspections`. 풀(공개 데이터셋 test 분할, 약 64MB)은 라이선스상 이미지에 넣지 않고 `kubectl cp`로 올린 뒤 시뮬레이터를 재시작합니다.
  - 원본 이미지를 DB에 저장하므로 `inspectionImageCleanup` CronJob(매시)이 `keepHours`(기본 48)보다 오래된 검사의 `inspection_image`만 지웁니다 (판정 결과는 유지, 12-03 k3d에서 수동 실행으로 이미지 27건만 삭제·검사 27건 유지 확인). 지우지 않으면 1분 간격·rate 0.1에서 하루 약 130MB씩 늘어 DB PVC(1Gi)가 며칠 만에 찹니다.
  - 방문자 업로드(`POST /inspections`)는 그대로 basic-auth입니다. 공개 페이지에는 시뮬레이터가 보낸 공개 데이터셋 이미지만 보이고, `/inspect` 하단에 출처·라이선스를 표기합니다.
- RAG 문서 검색(`templates/rag.yaml`, `rag.enabled`, **기본 꺼짐**, 차트 0.13.0, 서버 values에서 켬)
  - 문서 원문은 `files/rag-corpus/`(`docs/rag-corpus/` 복사본)를 ConfigMap으로 api 파드 `/rag-corpus`에 마운트합니다. ConfigMap 키에는 `/`를 못 쓰므로 키는 `action__screw__thread_top.md`처럼 바꾸고 볼륨 `items`로 폴더 구조를 되살립니다.
  - 임베딩 모델(int8, 약 135MB)은 이미지에 넣지 않고 PVC(`<release>-rag-models`)에 `kubectl cp`로 올립니다.
  - 설치·업그레이드 훅 Job이 `load_rag_corpus.py --if-ready`로 문서를 맞추고 새 조각만 임베딩합니다. 모델이 아직 없으면 문서만, RAG 테이블이 없으면(기존 DB에 `schema.sql` 미적용) 건너뛰고 성공으로 끝납니다.
  - 12-04 k3d 확인: 설치 → 훅이 문서 28·조각 157 적재, 모델 전 `/rag/search` 503 → `kubectl cp` + `kubectl exec … load_rag_corpus.py`로 157개 임베딩(9.6초) → 검색 정상, 업그레이드·파드 재시작 후 다시 적재해도 "그대로 28·새 임베딩 0", 모델 PVC 유지. api 파드 메모리 약 0.5GiB(최대 0.6GiB).
- 모니터링(`templates/prometheus.yaml`, `templates/grafana.yaml`, `values.yaml`의 `monitoring.enabled`로 켜고 끔)
  - Prometheus가 api·워커 Service를 스크레이프 (워커를 끄면 대상에서도 빠짐). 저장소는 PVC(`<release>-prometheus-data`, 기본 1Gi, `Recreate` 전략)라 파드를 다시 만들어도 메트릭·열화 경보 이력이 유지됩니다. `monitoring.prometheus.persistence.enabled=false`면 emptyDir(파드 삭제 시 이력 소실).
  - Grafana는 docker compose와 같은 datasource(uid `mini-mes-prometheus`)·대시보드를 프로비저닝. 관리자 계정은 Secret(`<release>-grafana`)이며 기본값 admin/admin은 로컬 검증용입니다 (`--set monitoring.grafana.adminPassword=...`).
  - 설정·대시보드가 바뀌면 checksum 어노테이션으로 파드가 재시작됩니다.
- `charts/mini-mes/files/schema.sql`, `files/grafana-dashboard.json`은 각각 `db/schema.sql`, `monitoring/grafana/dashboards/mini-mes.json`의 복사본입니다(Helm이 차트 밖 파일을 직접 읽지 못해 ConfigMap용으로 넣어둠). **원본을 바꾸면 복사본도 함께 수정해야 하며, CI(`chart` 작업)가 두 파일이 다르면 실패시킵니다.**

### k3d로 검증하기

```bash
# 1) 클러스터 생성
k3d cluster create mini-mes

# 2) API·워커 이미지 빌드 후 클러스터로 반입 (레지스트리 없이 로컬 이미지를 그대로 사용)
docker build -t mini-mes-api:latest ./api
docker build -t mini-mes-anomaly-worker:latest ./anomaly-worker
k3d image import mini-mes-api:latest mini-mes-anomaly-worker:latest -c mini-mes

# 3) 차트 설치
helm install mini-mes charts/mini-mes

# 4) 파드가 뜰 때까지 대기 후 확인
kubectl get pods -w
kubectl port-forward svc/mini-mes-api 8001:8001   # docker compose가 8001을 쓰고 있으면 18001:8001 등으로 변경
curl http://localhost:8001/health

# 5) 이상탐지 모델 학습 (정상 데이터만 - 위 "학습" 절과 같은 원칙, 모델은 PVC에 저장)
TRAIN_SINCE=$(date -u +%Y-%m-%dT%H:%M:%SZ)
(cd simulator && python3 simulate.py --api-url http://localhost:8001 --interval 0 --anomaly-rate 0 --max-ticks 300)
kubectl exec deploy/mini-mes-anomaly-worker -- python train.py --since "$TRAIN_SINCE"
kubectl exec deploy/mini-mes-anomaly-worker -- python train.py --since "$TRAIN_SINCE" --rolling-window 5 --model-dir /models/drift   # 열화 경보용 (선택)
kubectl logs deploy/mini-mes-anomaly-worker -f   # 모델 로드 → 판정 로그 확인

# 6) 모니터링 확인 (호스트의 9090/3000을 docker compose가 쓰고 있으면 다른 포트로)
kubectl port-forward svc/mini-mes-prometheus 19090:9090   # http://localhost:19090/targets 에서 api·워커 up 확인
kubectl port-forward svc/mini-mes-grafana 13000:3000      # http://localhost:13000 "mini-mes 개요" 대시보드

# 7) 자연어 질의 키 (선택) - 키는 values가 아니라 Secret으로만. 만든 뒤 api 파드를 재시작해야 읽음
kubectl create secret generic mini-mes-llm --from-env-file=.env
kubectl rollout restart deploy/mini-mes-api

# 8) 정리
helm uninstall mini-mes
k3d cluster delete mini-mes
```

비전검사 워커를 함께 확인하려면 (선택):

```bash
docker build -t mini-mes-vision-worker:latest ./vision-worker
k3d image import mini-mes-vision-worker:latest -c mini-mes
helm upgrade mini-mes charts/mini-mes --set visionWorker.enabled=true
POD=$(kubectl get pod -l app.kubernetes.io/component=vision-worker -o name | cut -d/ -f2)
for t in metal_nut screw steel_surface; do kubectl cp vision/export/$t $POD:/models/$t; done
kubectl logs deploy/mini-mes-vision-worker -f   # 모델 로드 로그 확인
```

RAG 문서 검색을 함께 확인하려면 (선택, 모델은 `python tools/download_rag_model.py --int8`로 먼저 받기):

```bash
helm upgrade mini-mes charts/mini-mes --reuse-values --set rag.enabled=true
POD=$(kubectl get pod -l app.kubernetes.io/component=api -o name | cut -d/ -f2)
kubectl cp models/rag/multilingual-e5-small-int8 $POD:/rag-models/multilingual-e5-small-int8 -c api
kubectl exec $POD -c api -- python load_rag_corpus.py   # 처음 한 번 임베딩 (이후 업그레이드 때는 훅 Job이 새 조각만)
```

minikube를 쓴다면 2)의 `k3d image import` 대신 `minikube image load mini-mes-api:latest mini-mes-anomaly-worker:latest`를 사용하면 됩니다.

**확인된 동작:** 차트 0.3.0까지는 api가 시작할 때 DB에 연결하는데 DB 파드가 아직 준비되지 않아 api 파드가 3회 재시작됐습니다. 0.3.1에서 `wait-for-db` initContainer를 추가한 뒤에는 initContainer가 `no response` 동안 기다렸다가 `accepting connections` 이후 api를 시작해 **RESTARTS 0**, api 로그의 DB 연결 오류 0건을 k3d에서 확인했습니다. anomaly-worker는 DB 연결 실패를 로그로 남기고 재시도하므로 원래부터 재시작 없이 정상화됩니다.

**k3d 검증 결과** (2026-09-28, k3d v5.7.4 / k3s v1.30.4 / Helm v3.16.2, 차트 0.3.0)

- 워커: 설치 직후 `모델 없음` 대기 → `kubectl exec`로 정상 데이터 학습 → 이상 섞인 데이터 판정·기록 → 워커 파드를 지워도 새 파드가 PVC에서 모델을 다시 읽고 이미 판정한 건은 다시 기록하지 않음
- 모니터링: 파드 5개(db·api·워커·Prometheus·Grafana) Running, 스크레이프 대상 api·워커 모두 up, Grafana에 대시보드(패널 9개) 로드·조회 성공
- Prometheus 영속성(차트 0.3.2): PVC 모드에서 파드를 지우고 새 파드가 떠도 가장 오래된 샘플 시각이 그대로(06:45:12, 새 파드 시작 06:47:02, WAL 재생 정상). 대조로 emptyDir 모드에서는 새 파드 시작 이후 샘플만 남음
- 예약 리포트(차트 0.6.0, 2026-09-29, k3s v1.36.4): CronJob `mini-mes-daily-report`(`10 0 * * *`, `timeZone: Asia/Seoul`) 등록, `kubectl create job --from=cronjob/...`로 수동 실행 → Job 완료, 전날(9/28) 설비 3대 행이 `daily_report`에 저장 (빈 DB라 수치 0). 정해진 시각의 자동 실행과 API가 실패했을 때 Job 실패 처리는 아직 확인하지 않음
- 정적 검증: `helm lint` 통과, 렌더링된 리소스 20개 kubeconform(strict) 통과 (차트 0.6.0 기준, CronJob 포함. Prometheus PVC 끄면 19개, `monitoring.enabled=false`면 11개)
- 자연어 질의 키(차트 0.4.0): api 컨테이너가 `<release>-llm` Secret(`nlq.existingSecret`로 변경 가능)의 `ANTHROPIC_API_KEY`·`GEMINI_API_KEY`를 `optional` 참조 — Secret이 없으면 api는 정상 동작하고 `/query`만 503. 제공자·모델은 `nlq.provider`, `nlq.claudeModel`, `nlq.geminiModel`. k3d 확인: Secret 없이 파드 5개 재시작 0회·`/health` 200·`/query` 503 → `.env`로 Secret 생성·api 재시작 후 파드에 `GEMINI_API_KEY` 주입(값은 출력하지 않고 길이만 확인), `/query`가 Gemini까지 도달(당일 무료 한도 소진으로 429 응답 — 답변 생성까지는 미확인)

## Oracle Cloud K3s 배포 (Terraform, 운영 중)

K3s 서버는 Oracle Cloud 상시 무료 ARM VM(A1.Flex, 오사카 `ap-osaka-1`)에 올립니다. `infra/terraform/oci/`가 VCN·인터넷 게이트웨이·서브넷·보안 목록·VM을 만들고, cloud-init이 K3s를 설치합니다.
구성도·보안 설계·CI/CD·검증 기록은 **[인프라 상세 문서](docs/infra.md)**([GitHub Pages](https://pmhllll12.github.io/mini-mes/infra/))에 정리했습니다.

- **외부 노출 최소화:** 보안 목록 인바운드는 SSH(22)를 내 IP(`allowed_ssh_cidr`, `0.0.0.0/0`은 validation으로 거부)에만 허용합니다. K3s API·Prometheus는 열지 않고 SSH 터널로 접속합니다.
- **외부 공개 (운영 중):** `https://mes.pmhllll12.cloud` — 클러스터 안의 cloudflared(`infra/k3s/tunnel.sh`)가 Cloudflare Tunnel로 Traefik(IngressRoute)에 연결합니다. 보안 목록은 SSH만 열어 두고 80/443을 열지 않습니다. 공개 TLS는 Cloudflare, 터널 → Traefik 구간은 cert-manager 자체 서명이고, rateLimit은 Cloudflare의 방문자 IP 헤더(`Cf-Connecting-Ip`) 기준입니다. (VM 생성 전에는 같은 터널을 개인 PC k3d에서 임시 운영: `infra/local-demo/`)
  - 공개: 채팅 화면·API 조회(GET, `/docs` 포함), `/grafana`(익명 Viewer)
  - `POST /query`: 공개하되 IP당 rateLimit(분당 약 3회) + 하루 8건 상한 + Gemini만 허용 — 무료 한도(하루 20회)를 방문자가 다 쓰지 않게
  - 잠금(basic-auth): 생산실적·품질 이벤트 등록, 리포트 재생성 등 그 밖의 요청과 `/metrics`
- **Oracle Ubuntu 이미지의 iptables:** 기본 규칙이 22 외 INPUT과 모든 FORWARD를 REJECT해 파드 네트워크가 막히므로, cloud-init에서 REJECT 규칙만 지웁니다 (외부 방화벽은 보안 목록이 담당). 이 이미지는 규칙을 다시 불러올 때 기존 규칙을 비우지 않아(`IPTABLES_RESTORE_NOFLUSH=yes`) 파일 수정 + reload만으로는 남아 있던 것을 실제 서버에서 발견해, 실행 중 규칙도 `iptables -D`로 지우게 고쳤습니다.
- **이미지:** VM이 ARM이라 CI가 main 푸시 때 `ghcr.io/pmhllll12/mini-mes-{api,anomaly-worker,vision-worker}`를 amd64/arm64로 빌드해 올립니다 (`sha-<커밋>`, `latest` 태그). 서버용 values는 `infra/k3s/values-oci.yaml`.
- **비용 안전장치:** 계정은 A1 재고를 잡기 위해 유료(Pay As You Go)로 전환했고(2026-10-02), 상시 무료 한도를 넘는 사양(2 OCPU / 12GB, 부트 볼륨 200GB 초과)은 변수 validation이 plan 단계에서 거부합니다. `budget.tf`가 월 예산과 이메일 알림(실제 지출이 예산의 1% 초과, 월말 예상 초과)을 만듭니다. 상시 무료만 쓰므로 지출은 0이어야 하고, 과금이 생기면 바로 알기 위함입니다 (알림일 뿐 지출을 막지는 않음). 수신 이메일은 `terraform.tfvars`의 `budget_alert_email`. 생성 단계에서 막는 건 `quota.tf`의 할당량 정책입니다: A1만 2 OCPU / 12GB, 블록·부트 볼륨 합계 200GB·백업 5개까지 허용하고 나머지 유료 VM·로드밸런서·DB와 쓰지 않는 유료 서비스(OKE·Functions·스토리지·관리형 DB·AI 등 64개)는 0이라, 콘솔에서 직접 만들어도 한도를 넘으면 거부됩니다 (데이터 전송량처럼 할당량 대상이 아닌 과금은 예산 알림으로만 잡힘).
- **자격 증명:** OCI API 키는 `~/.oci/config`에서 읽고, `terraform.tfvars`·state·kubeconfig는 gitignore.

```bash
cd infra/terraform/oci
cp terraform.tfvars.example terraform.tfvars   # tenancy_ocid, allowed_ssh_cidr(내 IP/32) 입력
terraform init
terraform plan -out=tfplan && terraform apply tfplan
# 무료 ARM 재고 부족("Out of host capacity")이면 5분 간격 재시도 (다른 오류는 즉시 중단)
TF_VAR_ocpus=1 TF_VAR_memory_gb=6 ./retry-apply.sh

# 배포: 터널을 켜 둔 채 (terraform output kube_tunnel)
ssh -N -L 16443:127.0.0.1:6443 ubuntu@$(terraform output -raw public_ip)
SERVER_IP=$(terraform output -raw public_ip) GRAFANA_ADMIN_PASSWORD=... MES_ADMIN_PASSWORD=... ../../k3s/deploy.sh
# 로컬 검증: KUBE_CONTEXT=k3d-<클러스터> GRAFANA_ADMIN_PASSWORD=... MES_ADMIN_PASSWORD=... infra/k3s/deploy.sh <이미지 태그> [helm 추가 인자]
```

**배포 경로 로컬 검증 (2026-09-29, k3d + k3s v1.36.4, 서버와 같은 버전):** `KUBE_CONTEXT=k3d-mini-mes-oci GRAFANA_ADMIN_PASSWORD=... infra/k3s/deploy.sh sha-f33e75c` (`KUBE_CONTEXT`를 주면 SSH로 kubeconfig를 가져오지 않고 그 컨텍스트에 같은 values로 배포)
- GHCR에서 `sha-f33e75c` 이미지를 인증 없이 받아 파드 5개 Running, 재시작 0회
- `.env`로 만든 Secret에서 `GEMINI_API_KEY` 주입(값은 출력하지 않고 길이만 확인), `GEMINI_MODEL=gemini-2.5-flash`
- `/health` 200, 정상 데이터 학습(설비 3개) → 이상 섞인 100건×3 판정(이상 60건), Prometheus 스크레이프 대상 api·워커 up
- Grafana: 기본 비밀번호 `admin/admin`은 401, 넘긴 비밀번호로만 관리자 API 200
- 로컬 PC는 amd64라 arm64 이미지의 실행은 확인하지 못함 (CI에서 arm64 빌드·의존성 설치까지만 확인)

**외부 공개 구성 로컬 검증 (2026-10-01, k3d + k3s v1.36.4 / Traefik 3.7.8, 서버와 같은 버전):** `deploy.sh`에 `--set ingress.host=mes.localtest.me --set ingress.clusterIssuer=selfsigned`(인터넷에서 접근할 수 없어 자체 서명)와 로컬 이미지를 넘겨 배포. LLM은 호출하지 않음
- cert-manager가 인증서 발급(Ready), HTTP → HTTPS 301
- 공개: `/chat`·`/docs`·`/oee`·`/query/quota`·`/grafana/` 200
- 잠금: 인증 없이 `/metrics`·`POST /production-logs`·`POST /reports/daily` 401, 인증하면 200 / 422(빈 본문)
- `POST /query`: `provider=claude`는 403, 연속 요청 6회 중 3번째부터 429(Traefik rateLimit)
- 파드 5개 Running·재시작 0회
- 서버에서 확인할 것: Let's Encrypt 실제 발급, rateLimit이 방문자 IP 단위로 동작하는지(Traefik Service `externalTrafficPolicy: Local`)

**데모 데이터:** 서버에는 실제 설비가 없어 차트의 시뮬레이터 Deployment(`simulator.enabled`, 서버 values에서 켬)가 1분마다 설비 3대의 1분 분량 생산실적을 보냅니다 (급변 이상 3%, 열화 시작 0.5%). 클러스터 안에서 api Service로 직접 보내 Ingress 잠금을 거치지 않습니다. 첫 배포 뒤 이상탐지 모델은 정상 데이터로만 학습합니다:

```bash
kubectl scale deploy/mini-mes-simulator --replicas=0        # 이상이 섞인 데이터가 학습 구간에 들어오지 않게
kubectl port-forward svc/mini-mes-api 18001:8001 &
TRAIN_SINCE=$(date -u +%Y-%m-%dT%H:%M:%SZ)
(cd simulator && python3 simulate.py --api-url http://localhost:18001 --interval 0 --anomaly-rate 0 --max-ticks 300)
kubectl exec deploy/mini-mes-anomaly-worker -- python train.py --since "$TRAIN_SINCE"
kubectl exec deploy/mini-mes-anomaly-worker -- python train.py --since "$TRAIN_SINCE" --rolling-window 5 --model-dir /models/drift
kubectl scale deploy/mini-mes-simulator --replicas=1
```

**현재 상태 (2026-10-02):** 운영 중. VM은 오사카 A1 재고 부족(`500-InternalError, Out of host capacity`)으로 9/29부터 수백 번 실패하다가, 계정을 유료(Pay As You Go)로 전환한 직후 생성됐습니다 (1 OCPU / 6GB, 상시 무료 한도 안이라 비용 0 — 한도 밖 사양은 변수 validation이 거부). `deploy.sh latest` → 정상 데이터로 모델 학습 → `tunnel.sh` 순서로 배포했고, 파드 7개 Running·재시작 0회, 외부에서 공개 경로 200·잠금 경로 401을 확인했습니다. arm64 이미지의 실제 실행도 이 서버에서 처음 확인했습니다. 검증 기록은 [docs/infra.md](docs/infra.md).

## 기술 스택

- 현재: Python, FastAPI, SQLAlchemy, PostgreSQL 16, Docker Compose, Prometheus, Grafana, GitHub Actions(GHCR 멀티아키텍처 이미지), Helm/k3d(로컬 검증), scikit-learn(Isolation Forest), Claude·Gemini API(function calling), Terraform(OCI)
- 비전: PyTorch(CUDA), anomalib(PatchCore), ultralytics(YOLO11), ONNX Runtime(CPU 추론), MLflow(실험 기록), OpenCV
- 운영: Oracle Cloud(A1 ARM) K3s + Cloudflare Tunnel

## 로드맵

| 주차 | 내용 | 상태 |
|---|---|---|
| 1주 | 스키마 설계, FastAPI 수집/조회 API, 시뮬레이터, 다중 설비 조회·CSV export | ✅ |
| 2주 | `quality_event`에 `production_log_id`(nullable FK) 추가, 설비별·불량유형별 불량 집계 API(`/quality/defect-summary`), 시뮬레이터가 불량 발생 시 연결된 품질 이벤트도 함께 전송, 설비 status 자동 갱신 | ✅ |
| 3주 | Prometheus + Grafana 모니터링 스택 추가 (`/metrics`, 대시보드 프로비저닝) | ✅ |
| 4주 | Helm 차트 작성 + k3d 로컬 검증 (Secret/PVC/probe, 서버 배포 대상은 미정). 5주차 이후 anomaly-worker(Deployment·모델 PVC·메트릭 Service), Prometheus·Grafana도 차트에 추가 | ✅ |
| 5주 | 이상탐지(예지보전) 워커: 설비별 Isolation Forest + robust z-score(정상 데이터만 학습), `/anomalies` API, 급변·열화 경보 분리, 워커 메트릭·Grafana 패널, 시뮬레이터 라벨 기반 성능 평가(가상 데이터 기준 급변 F1 v1 0.525 → v2 0.959), 워커 단위 테스트·CI | ✅ |
| 6주 | 자연어 질의 API(`POST /query`, Claude·Gemini function calling, 읽기 전용 도구 4개(09-29에 열화 경보·일일 리포트 추가해 6개), 근거 반환), 평가 스크립트 — Gemini 13/13 통과(건수·수량 혼동은 도구 필드 이름 수정 후 2회 확인, 시간대 혼동은 KST 변환 후 1회 확인), Claude 미평가 | ✅ |
| 추가 (10-13) | 실제 공개 데이터 연동: KAMP 정밀가공 품질보증 데이터셋 테이블·멱등 적재(재생 옵션), 조회 API·CSV, 자연어 질의 도구 2개, 불합격률 메트릭·Grafana 패널, Helm 훅 Job·재생 CronJob, 목록 API 잠금 | 완료 (10-13 서버 배포) |
| 7주 | Terraform(Oracle Cloud: VCN·보안 목록·A1 VM + cloud-init K3s), CI에서 amd64/arm64 이미지를 GHCR에 푸시·Terraform 검사, 문서화·데모 영상 — 10-02 VM 생성·서버 배포(Cloudflare Tunnel 공개), [시연 영상](https://youtu.be/lURO3deVYwU) | ✅ |
| 8~10주 | 비전검사: MVTec AD PatchCore 이상탐지(metal_nut·screw), NEU-DET YOLO11n 불량 유형 탐지, ONNX CPU 워커, `/inspections` API·`/inspect` 화면, 불량 시 품질 이벤트 자동 생성, 시뮬레이터 가상 연결, Grafana 패널, Helm·CI 연결 | 진행 중 (12-08 서버 배포) |
| 11~13주 | RAG(pgvector, 가상 작업표준서) + 원인분석 에이전트 + MLOps — 계획: [docs/vision-rca-plan.md](docs/vision-rca-plan.md) | 진행 중 (12-04 pgvector·가상 문서 28개·검색 API·검색 평가, 12-08 서버 배포) |
| 추가 (12-23) | 정비 추천: 열화 경보 반복 설비를 규칙으로 추천, LLM이 이유 작성, 사람이 승인·거절·완료(`/maintenance`), 매시간 자동 실행 CronJob, 새 추천·만료 임박 Discord 알림 | ✅ (12-23 서버 배포, 알림 12-28) |

## 알려진 한계

- 설비 데이터(EQ-001~003)는 시뮬레이터가 만든 가상 데이터이며 실제 설비 데이터가 아닙니다. 실제 데이터는 정밀가공 품질(KAMP) 3일치뿐이고, 설비 테이블과 연결되지 않은 별도 도메인입니다 (오프라인 평가만: 비지도 이상 점수는 AUC 약 0.59, 지도 학습은 0.99 이상이지만 3일·불합격 99건 기준).
- 정밀가공 데이터: 센서 단위·시간대는 가정(단위 미상, KST)이고, 불합격 99건이 전부 SerialNo 중복 쌍에 속해 라벨 신뢰도를 확인하지 못했습니다. Prometheus 지표는 수집을 시작한 뒤의 재생분만 남아, 원본 기간 전체 추이는 API·자연어 질의로 봅니다.
- `db/schema.sql`은 DB 최초 생성 시 한 번만 적용됩니다. 새 테이블 추가처럼 모든 문장이 `IF NOT EXISTS`인 변경은 `docker compose exec -T db psql -U mes_user -d mini_mes < db/schema.sql`로 기존 DB에 적용할 수 있고, 컬럼 변경 등은 `docker compose down -v` 후 다시 띄워야 합니다 (모델 볼륨도 지워져 재학습 필요). 마이그레이션 도구는 쓰지 않습니다.
- DB 이미지는 pgvector 확장이 들어간 `pgvector/pgvector:0.8.7-pg16-trixie`입니다 (RAG 문서 검색용, 12-04 `postgres:16`에서 교체). 기존 `postgres:16`과 같은 PostgreSQL 16.16·Debian trixie(glibc 2.41)라 데이터 볼륨을 그대로 쓰고, 이미지를 바꿔 다시 띄운 뒤 위 명령으로 `schema.sql`을 다시 적용하면 RAG 테이블(`document`·`document_chunk`·`chunk_embedding`)이 생깁니다.
- 이상탐지 관련 (상세는 [이상탐지 문서](docs/anomaly-detection.md#알려진-한계))
  - 성능 수치는 시뮬레이터가 만든 가상 데이터 기준이며, 시뮬레이터의 이상 패턴은 실제 고장 양상보다 단순합니다. 급변 recall 1.000은 쉬운 이상이라 나온 수치입니다.
  - 특징이 단순합니다(생산실적 1건 단위 3개 + 열화용 이동 구간 2개, 센서 데이터 없음). 점진적 열화 초반(진행도 25% 미만)은 거의 잡지 못합니다.
  - 설비별 모델이라 새 설비를 추가하거나 공정 조건이 바뀌면 재학습이 필요하고(자동 재학습 없음), 학습 데이터가 정상인지는 사람이 학습 구간을 지정해서 보장합니다.
  - 열화 경보는 열화가 끝난 뒤에도 평균 1.5구간 더 켜져 있습니다. 경보 시작/해제 이력은 `drift_alarm`에 남지만 판정 건별 열화 점수는 메트릭으로만 남습니다.
  - `anomaly_result`에 생산실적 ID가 없어 `(equipment_id, ts)`로 같은 로그인지 판단합니다.
- 비전검사 (상세는 [비전검사 문서](docs/vision.md#알려진-한계)): 수치는 공개 데이터셋 평가 분할 기준이고 설비 연결은 가상입니다. NEU-DET에는 정상 이미지가 없어 강판 정상 오탐률은 평가하지 못했고, MVTec test 정상 이미지는 11~21장이라 오탐률 추정이 불안정합니다. 시뮬레이터는 test 분할 이미지를 반복해서 보내므로 서비스에서 쌓이는 판정은 새 평가가 아닙니다. 서버(ARM) 배포와 추론 시간 측정은 아직입니다.
- 자연어 질의: 평가는 질문 13개(Gemini, 여러 날에 나눠 실행)뿐이고 Claude는 미평가입니다. 불량 수량(개)을 건수로 말하던 오류는 도구 필드 이름 수정 후 2회 확인 수준입니다 (단위 검사는 불량 집계 질문에만 적용). Helm 차트에서는 키를 담은 Secret(`<release>-llm`)을 직접 만들어야 `/query`가 동작합니다.
- 서버는 노드 한 대(1 OCPU / 6GB)라 VM이 멈추면 서비스도 멈추고, PVC는 K3s 기본 local-path(노드 디스크)입니다. 백업과 자동 배포(pull 기반)는 아직 없습니다.

## 개발 기간

2026.09 ~ 진행 중