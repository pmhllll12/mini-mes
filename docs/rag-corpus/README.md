# RAG 문서 코퍼스 (가상)

원인분석 에이전트가 검색하는 문서 원문입니다. **모두 이 프로젝트를 위해 직접 작성한 가상 문서**이며 실제 회사·공정의 작업표준서나 보고서가 아닙니다.
설비(EQ-001~003)와 제품의 연결도 시뮬레이터의 가상 배정을 따릅니다. 따라서 이 문서로 하는 평가는 "근거를 제대로 찾아 인용하는가"를 보는 것이고, "실제 원인을 맞히는가"가 아닙니다.

## 가정한 공정

| 설비 | 제품 (`product_type`) | 가정 | 검사 모델 |
|---|---|---|---|
| EQ-001 CNC 가공기 1호 | `metal_nut` | 육각 플랜지 너트 CNC 선삭·탭 가공 후 세척, 출하 전 외관 검사 | PatchCore 이상탐지 (불량 유형은 안 나옴 → 검사원이 유형 확정) |
| EQ-002 CNC 가공기 2호 | `screw` | 소형 나사 CNC 자동선반 가공(머리·목·나사부), 출하 전 외관 검사 | PatchCore 이상탐지 (같음) |
| EQ-003 포장 설비 1호 | `steel_surface` | 포장재용 열연 강판 코일 입고 시 표면 수입검사 (강판은 공급사가 압연) | YOLO 불량 유형 탐지 (6종) |

## 구성

| 폴더 | `doc_type` | 내용 |
|---|---|---|
| `common/` | `sop` | 제품 공통 불량 처리 절차 |
| `sop/` | `sop` | 제품별 작업표준서 (공정·검사 기준·설비 점검) |
| `action/<product_type>/` | `action` | 불량 유형별 조치 기준 (정의·판정·추정 원인·확인 항목·조치) |
| `rca/` | `rca_report` | 과거 원인분석 보고서 (가상 사례) |

`README.md`는 적재하지 않습니다.

## 파일 형식

맨 위 YAML 머리말 + Markdown 본문. 적재기는 `##` 절 단위로 조각을 나눕니다.

```yaml
---
doc_id: ACT-MN-SCR        # 인용에 쓰는 문서 번호
title: 금속 너트 긁힘(scratch) 조치 기준
doc_type: action          # sop | action | rca_report
product_type: metal_nut   # inspection.product_type과 같은 값, 공통 문서는 생략
defect_class: scratch     # 데이터셋 불량 유형 이름과 같은 값, 해당 없으면 생략
---
```

`defect_class`는 MVTec AD(`metal_nut`, `screw`)와 NEU-DET(`steel_surface`)의 불량 유형 이름을 그대로 씁니다.
