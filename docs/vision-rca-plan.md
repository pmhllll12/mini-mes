---
title: 비전검사 + 원인분석 에이전트 계획
---

# 비전검사 + 원인분석 에이전트 (8주차~ 계획)

제조 불량 비전검사(이상탐지 + YOLO) 결과를 MES 데이터(설비·불량 이력·이상/열화 경보)와 작업표준서 RAG에 연결해,
LLM 에이전트가 근거를 인용한 원인분석 리포트를 만드는 기능. 기존 mini-mes 저장소 안에 추가한다.

## 결정 사항 (2026-12-02)

| 항목 | 결정 |
|---|---|
| 이상탐지 데이터 | **MVTec AD** (CC BY-NC-SA 4.0, 비상업). 정상 이미지로만 학습, 픽셀 마스크로 평가. CNC 가공 도메인과 가까운 카테고리 우선: `metal_nut`, `screw` |
| 불량 유형 탐지(YOLO) 데이터 | **NEU-DET** (강판 표면 불량 6종 × 300장, VOC 박스 라벨) |
| 위치 | mini-mes 안 `vision/`(학습·평가) + `vision-worker/`(추론 컨테이너) |
| 학습 | 로컬 Windows + RTX 3050 6GB (PyTorch CUDA, WSL 없이). 서버(Oracle A1 ARM CPU)는 추론만 |
| 원본 데이터 | `data/raw/`(gitignore). 이미지·가중치는 커밋하지 않음 |

## 정직하게 밝혀 둘 한계 (README·docs에도 그대로 적는다)

- MVTec·NEU 이미지는 시뮬레이터 설비(EQ-001~003)에서 나온 것이 아니다. 검사 이미지와 설비·생산실적의 연결은 **가상 연결**(시뮬레이터가 이미지를 설비에 배정)이다.
- 작업표준서·과거 원인분석 보고서는 실제 문서를 쓸 수 없어 **직접 작성한 가상 문서**다. 따라서 에이전트 평가는 "근거를 제대로 찾아 인용하는가"를 보는 것이지 "실제 원인을 맞히는가"가 아니다.
- 기존 규칙을 그대로 따른다: 이상탐지는 정상만 학습, threshold는 평가 데이터로 튜닝하지 않음(검증 분할에서 결정), 수치를 좋게 하려고 데이터 생성 방식을 바꾸지 않음.

## 단계

### 8주: 데이터 준비 + 이상탐지 (PatchCore)
- `vision/prepare_mvtec.py`: 카테고리별 train(good) / val / test 분할. MVTec test를 시드 고정 층화 분할해 val(threshold 결정용)과 test(최종 평가)로 나눔
- `vision/train_anomaly.py`: anomalib PatchCore (backbone은 서버 CPU 추론을 고려해 resnet18 / wide_resnet50 비교)
- 평가: image AUROC, pixel AUROC, PRO, val에서 정한 threshold 기준 test의 precision/recall/F1
- 산출물: 모델 파일 + 지표 JSON (MLflow에 기록, 아래 13주)

### 9주: 불량 유형 탐지 (YOLO)
- `vision/prepare_neu.py`: VOC XML → YOLO 형식, 시드 고정 70/15/15 분할
- `vision/train_yolo.py`: ultralytics yolo11n/s (6GB VRAM 고려 batch·imgsz 조정)
- 평가: mAP50, mAP50-95, 클래스별 AP, 혼동 행렬

### 10주: 서빙 + MES 연결
- DB: `inspection_result` (equipment_id, production_log_id nullable, ts, image_ref, anomaly_score, is_defect, defect_class, boxes JSONB, model_version)
- `vision-worker/`: ONNX(또는 OpenVINO) 내보내기 후 CPU 추론 (arm64·amd64 이미지, CI 빌드 추가)
- API: `POST /inspections`(이미지 업로드 → 판정 → 불량이면 quality_event 자동 생성), `GET /inspections?equipment_ids=&hours=&format=json|csv`
- 시뮬레이터: `--inspection-images DIR`로 테스트 이미지를 설비에 배정해 전송 (가상 연결)
- Grafana: 검사 건수·불량률·점수 분포 패널

### 11주: RAG (작업표준서 + 불량 이력)
- Postgres에 pgvector 확장 추가 (`document_chunk` 테이블). 별도 벡터 DB 없음
- 문서: 불량 유형별 작업표준서·조치 기준·과거 원인분석 보고서 (가상, `docs/rag-corpus/`에 원문 커밋 — 직접 작성이라 라이선스 문제 없음)
- 임베딩: 다국어 소형 모델(로컬) vs Gemini 임베딩 API 비교
- 검색 평가: 질문-정답 문서 쌍 세트로 recall@k, MRR (`evaluate/rag_eval.py`)

### 12주: 원인분석 에이전트
- 기존 `nlq_tools` 방식 유지: LLM은 읽기 전용 도구만 호출하고, 응답에 근거(도구·인자·결과·문서 인용)를 함께 반환
- 새 도구: `get_inspection`, `search_documents`(RAG), `find_similar_defects`(같은 유형·설비의 과거 불량), `get_equipment_context`(검사 시각 전후의 이상 판정·열화 경보·OEE)
- `POST /inspections/{id}/rca` → 원인 후보(근거 인용 필수)·확인할 항목·조치 권고. 근거가 부족하면 "판단 불가"라고 답하게 함
- 평가 `evaluate/rca_eval.py`: 시나리오별 기대 도구 호출·인용 문서·금지 사항(근거 없는 단정) 규칙 채점. LLM 호출 평가는 실행 전 사용자 확인

### 13주: MLOps
- MLflow(로컬 파일 저장소)로 실험·지표·모델 버전 기록, `inspection_result.model_version`으로 추적
- CI: 데이터 없이 도는 단위 테스트 + 작은 고정 샘플로 추론 스모크 테스트
- 운영 모니터링: 추론 지연·점수 분포 메트릭, 기준 분포 대비 PSI 드리프트 경보 (Grafana 알림 규칙 추가)
- 재학습·교체 절차 문서화 (새 모델이 고정 평가 세트에서 기존 모델 이상일 때만 교체)

## 이 PC에서 먼저 할 일
1. 데이터 내려받기 → `data/raw/mvtec_ad/`, `data/raw/neu_det/`
   - MVTec AD: https://www.mvtec.com/company/research/datasets/mvtec-ad (약관 동의 후 다운로드. 전체 약 5GB, 카테고리별로 받을 수 있음)
   - NEU-DET: 원 배포처(동북대 Song Kechen 교수 페이지) 또는 공개 미러 — 출처·라이선스를 README에 표기
2. Python 3.12 가상환경 + PyTorch CUDA 설치 (`vision/requirements.txt`)
