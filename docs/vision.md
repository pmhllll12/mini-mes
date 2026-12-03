---
layout: page
title: 비전검사
permalink: /vision/
---

> **이 결과는 공개 데이터셋(MVTec AD, NEU-DET)의 평가 분할 기준이며 실제 생산 라인 성능이 아니다.**
> 검사 이미지와 설비(EQ-001~003)·생산실적의 연결은 시뮬레이터가 이미지를 설비에 배정한 **가상 연결**이다.

## 구조

학습은 로컬 GPU(RTX 3050 6GB)에서 PyTorch로 하고, 서비스는 ONNX로 변환한 모델을 **CPU에서 PyTorch 없이** 돌립니다 (서버가 ARM CPU라서).

```
[vision/ 학습 (로컬 GPU)] ── export_onnx.py ──→ model.onnx + model.json
                                                      │ (compose: 볼륨 마운트 / Helm: PVC에 kubectl cp)
[시뮬레이터·/inspect 화면] → POST /inspections → [PostgreSQL] ←── 대기 건 판정 ── [vision-worker (ONNX Runtime CPU)]
                               (pending 등록)    inspection           │ 불량이면 quality_event 생성·연결
                                                                      └─ /metrics(:9101) → Prometheus → Grafana
```

- API는 이미지를 받아 `pending`으로 저장만 하고(202) 판정하지 않습니다. 판정은 별도 컨테이너인 `vision-worker`가 합니다. 추론 시간(0.05~0.5초)이 API 응답을 붙잡지 않게 하고, 워커만 따로 늘리거나 끌 수 있게 하려고 나눴습니다.
- 워커는 `FOR UPDATE SKIP LOCKED`로 대기 건을 하나씩 가져가고, 결과 기록과 `quality_event` 생성을 **한 트랜잭션**으로 처리합니다. 그래서 판정은 됐는데 품질 이벤트가 빠지는 경우가 없습니다.
- 모델이 없는 제품 종류의 검사는 `pending`으로 남겨 두고, 모델 파일이 들어오면 재시작 없이 읽어 처리합니다. 이미지가 깨진 건은 `error`로 남기고 다음 건으로 넘어갑니다.

| 제품 종류 (`product_type`) | 데이터 | 모델 | 판정 |
|---|---|---|---|
| `metal_nut` | MVTec AD metal_nut | PatchCore (wide_resnet50_2) | 이상 점수 ≥ threshold면 불량, 이상 지도에서 threshold를 넘는 픽셀을 감싼 박스 1개 |
| `screw` | MVTec AD screw | PatchCore (wide_resnet50_2) | 위와 같음 |
| `steel_surface` | NEU-DET (강판 표면 불량 6종) | YOLO11n | 신뢰도 ≥ 0.25인 검출이 있으면 불량, 클래스는 신뢰도가 가장 높은 검출 |

## 데이터와 분할

원본 이미지와 학습 가중치는 저장소에 넣지 않습니다(`data/raw/`, `vision/data/`, `vision/models/`, `vision/export/`는 gitignore). 어떤 이미지가 어느 분할에 들어갔는지는 매니페스트 `vision/splits/*.csv`로 커밋해 다시 만들 수 있게 했습니다. 분할 시드는 모두 42입니다.

| 데이터 | train | val (threshold·모델 선택) | test (최종 평가) |
|---|---|---|---|
| MVTec metal_nut | 220 (정상만) | 58 (불량 47) | 57 (불량 46) |
| MVTec screw | 320 (정상만) | 80 (불량 60) | 80 (불량 59) |
| NEU-DET (1,800장, 6종 × 300) | 1,260 | 271 | 269 |

- **MVTec AD:** 원본 train(정상)을 전부 학습에 쓰고, 원본 test를 불량 유형별(정상 포함) 층화로 val/test 50:50으로 나눴습니다. 원본에는 threshold를 정할 분할이 따로 없어서, test로 threshold를 정하지 않으려고 나눈 것입니다. 라이선스는 CC BY-NC-SA 4.0(비상업)입니다.
- **NEU-DET:** 배포본의 train/validation 구분은 쓰지 않고, 이미지의 대표 클래스 기준 층화 70/15/15로 다시 나눴습니다. test를 따로 두기 위해서입니다. 출처는 중국 동북대학교(Northeastern University) 표면 결함 데이터베이스입니다.

## 학습과 평가 규칙

기존 이상탐지와 같은 원칙을 따릅니다.

- 이상탐지(PatchCore)는 **정상 이미지만으로** 학습합니다.
- threshold는 **val**에서 정합니다(이미지 점수 F1 최대). test는 정해진 threshold로 한 번만 평가합니다.
- YOLO는 epoch마다 val로 평가해 best를 고르고, test는 best로 한 번만 평가합니다. 설정 비교는 val 지표로 합니다.
- 실험·지표는 MLflow(로컬 sqlite `mlruns/mlflow.db`)에 기록합니다. 실험 이름은 `anomaly-<카테고리>`, `yolo-neu_det`입니다.

## 결과

**PatchCore (MVTec AD, test 분할)**

| 카테고리 | image AUROC | pixel AUROC | AUPRO (FPR 0.3) | Precision | Recall | F1 | TP / FP / FN / TN |
|---|---|---|---|---|---|---|---|
| metal_nut | 0.998 | 0.987 | 0.946 | 0.939 | 1.000 | 0.968 | 46 / 3 / 0 / 8 |
| screw | 0.954 | 0.986 | 0.915 | 0.903 | 0.949 | 0.926 | 56 / 6 / 3 / 15 |

- 설정: wide_resnet50_2 layer2+3, 입력 256, coreset 10%, 이웃 9. threshold는 metal_nut 37.35, screw 30.32 (val에서 결정).
- test의 정상 이미지가 metal_nut 11장, screw 21장뿐이라 오탐률(metal_nut 3/11, screw 6/21)은 표본이 작아 불확실합니다.
- 학습 시간(RTX 3050): metal_nut 153초, screw 306초. 대부분 coreset 선택 시간입니다.

**YOLO11n (NEU-DET, test 분할)**

| | Precision | Recall | mAP50 | mAP50-95 |
|---|---|---|---|---|
| 전체 | 0.683 | 0.725 | 0.747 | 0.439 |
| crazing | 0.416 | 0.446 | 0.385 | 0.168 |
| inclusion | 0.691 | 0.745 | 0.811 | 0.441 |
| patches | 0.800 | 0.819 | 0.853 | 0.562 |
| pitted_surface | 0.768 | 0.742 | 0.790 | 0.483 |
| rolled-in_scale | 0.628 | 0.640 | 0.684 | 0.337 |
| scratches | 0.797 | 0.957 | 0.961 | 0.645 |

- 설정: COCO 사전학습 yolo11n에서 미세조정, 입력 640, 100 epoch(best는 82 epoch), 시드 42. 학습 약 74분(RTX 3050).
- crazing(미세 균열)이 가장 약합니다. 경계가 흐린 질감 불량이라 박스로 잡기 어렵습니다.

## 학습 → 서비스 일관성

학습 때 숫자와 서비스 판정이 어긋나지 않게 확인한 것들입니다.

- **ONNX 변환 검사:** `export_onnx.py`는 변환 뒤 같은 입력을 PyTorch와 ONNX Runtime에 넣어 출력을 비교하고, 상대 오차가 1e-3을 넘으면 실패합니다. 실제 PatchCore 모델의 최대 상대 오차는 metal_nut 9.5e-7, screw 8.5e-7입니다.
- **TF32 끔:** GPU 학습에서 TF32를 켜면 점수가 CPU 배포와 약 2.5% 달라져 판정이 50건 중 1건 뒤집혔습니다. 그래서 학습 스크립트에서 끕니다.
- **threshold 위치:** val 점수 하나를 그대로 threshold로 쓰면 경계 이미지가 1e-6 수준 오차로 뒤집힐 수 있어서, 선택한 점수와 바로 아래 점수의 중간값을 씁니다.
- **전처리 일치:** YOLO letterbox를 PIL로 구현했을 때 ultralytics와 검출이 18건 중 3건 달랐고, cv2로 바꾼 뒤 18/18 일치했습니다. PatchCore 워커 점수는 학습 점수와 50/50 일치했습니다 (12-02, 가짜 데이터로 확인).

## 서비스 (API·워커·모니터링)

- `POST /inspections` (multipart): 이미지(최대 5MB, 형식은 매직 바이트로 판별), `equipment_id`, `product_type`, 선택 `production_log_id`를 받아 `pending`으로 등록합니다.
- `GET /inspections?equipment_ids=&hours=&status=&is_defect=&product_type=&format=json|csv`, `GET /inspections/{id}`, `GET /inspections/{id}/image`
- `/inspect` 화면: 이미지를 올리면 판정이 끝날 때까지 조회하고, 원본 위에 검출 박스를 그립니다. 최근 24시간 검사를 썸네일로 보여 줍니다.
- 시뮬레이터 `--inspection-images DIR`: 구간마다 설비별 확률(`--inspection-rate`, 기본 0.5)로 이미지를 보내고, 방금 보낸 생산실적에 연결합니다. 설비↔제품 배정(EQ-001=metal_nut, EQ-002=screw, EQ-003=steel_surface)은 가상입니다. 이미지 풀은 `vision/make_inspection_pool.py`가 **test 분할 이미지만** 복사해 만듭니다.
- 메트릭(`:9101`): `mes_vision_inspections_total{result=ok|defect|error}`, `mes_vision_inference_seconds`, `mes_vision_score`, `mes_vision_threshold`, `mes_vision_model_loaded`, `mes_vision_pending`. Grafana에 비전검사 패널 5개(판정 건수·불량 판정률·점수/threshold 비율·추론 p95·대기와 모델 상태)를 추가했습니다.

**CPU 추론 시간** (2026-12-03, 로컬 compose, Intel i7-8700, 워커 1개, 제품별 약 700건, 디코딩 포함)

| 제품 | 평균 | p50 | p95 |
|---|---|---|---|
| metal_nut (PatchCore) | 0.31초 | 0.34초 | 0.49초 |
| screw (PatchCore) | 0.43초 | 0.38초 | 0.49초 |
| steel_surface (YOLO11n) | 0.05초 | 0.04초 | 0.09초 |

p50·p95는 Prometheus 히스토그램 구간에서 추정한 값입니다. 모델 3개를 올린 워커의 메모리는 약 2GiB입니다. 서버(ARM 1 OCPU / 6GB)에서는 아직 측정하지 않았습니다.

## 배포

- **compose:** `vision-worker` 서비스가 `./vision/export`를 `/models`로 읽기 전용 마운트합니다.
- **Helm:** `visionWorker.enabled`(기본 꺼짐)를 켜면 Deployment, 모델 PVC(`<release>-vision-models`, 1Gi), 메트릭 Service, Prometheus 수집 대상이 생깁니다. 모델(합계 약 550MB, metal_nut 238MB · screw 301MB · steel_surface 11MB)은 이미지와 저장소에 넣지 않고 `kubectl cp`로 PVC에 올립니다.
- **CI:** `vision-worker-test`(Postgres 서비스 위 ruff·pytest)를 돌리고, `docker-build`에서 vision-worker 이미지를 amd64·arm64로 빌드합니다. main에 푸시되면 GHCR에 올립니다.

## 알려진 한계

- 검사 이미지는 공개 데이터셋이고 설비와의 연결은 가상입니다. 수치는 데이터셋 평가 분할 기준이며 실제 라인 성능을 뜻하지 않습니다.
- NEU-DET에는 정상 이미지가 없습니다. 그래서 `steel_surface`의 정상 오탐률은 평가하지 못했고, 시뮬레이터로 보내는 강판 이미지는 모두 불량입니다.
- MVTec test의 정상 이미지가 적어(11~21장) 오탐률 추정이 불안정합니다.
- 시뮬레이터 이미지 풀은 test 분할을 반복해서 보내므로, 서비스에서 쌓이는 판정 결과는 새로운 평가가 아니라 test 결과의 반복입니다.
- PatchCore 모델이 커서(카테고리당 약 240~300MB) 메모리를 많이 씁니다. backbone을 줄이거나(resnet18) coreset 비율을 낮추는 비교는 아직 하지 않았습니다.
- 서버 배포와 ARM CPU 추론 시간 측정은 아직 하지 않았습니다. Grafana 비전 패널(14~18)과 `/inspect` 화면은 2026-12-03 로컬 compose에서 브라우저로 렌더링을 확인했습니다.
