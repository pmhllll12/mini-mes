---
layout: page
title: 인프라
permalink: /infra/
---

같은 애플리케이션을 **Docker Compose → k3d(로컬 K3s) → Oracle Cloud K3s 서버** 순서로 옮기며 인프라를 단계적으로 쌓고 있습니다.
이 페이지는 배포 구성, 보안 설계, CI/CD, 검증 기록을 정리합니다.

> **현재 상태 (2026-10-01):** Terraform으로 Oracle Cloud 오사카 리전에 네트워크를 만들었고, 서버 VM은 무료 ARM 재고 부족("Out of host capacity")으로 생성을 기다리는 중입니다. 서버 배포 경로는 같은 K3s 버전의 k3d 클러스터에서 먼저 검증했습니다.

## 실행 환경

| | Docker Compose | k3d (로컬 K3s) | Oracle Cloud K3s |
|---|---|---|---|
| 용도 | 개발·평가 | Helm 차트 검증 | 서버 배포 (데모) |
| 이미지 | 로컬 빌드 | 로컬 빌드를 `k3d image import` | GHCR (CI가 amd64/arm64로 빌드) |
| 설정 | `docker-compose.yml` | 차트 기본값 | 차트 + `infra/k3s/values-oci.yaml` |
| 예약 리포트 | 직접 `POST /reports/daily` | CronJob | CronJob |
| 정비 추천 실행 | 화면의 "지금 확인" 또는 직접 `POST /maintenance-recommendations/generate` | CronJob | CronJob |
| 상태 | 사용 중 | 검증 완료 | **운영 중** (2026-10-02~, 1 OCPU / 6GB) |

## 서버 구성

```
GitHub push(main) ─→ GitHub Actions ─ build amd64+arm64 ─→ GHCR
                                                             │ pull
PC ─ ssh :22 (my IP/32 only) ─→ OCI ap-osaka-1               │
 │                               └ VCN 10.0.0.0/16           │
 │                                  └ VM A1.Flex (ARM) ←─────┘
 │                                     └ K3s
 │  visitor ─ https ─→ Cloudflare ⇐ tunnel ─ ├ cloudflared (outbound only)
 │    mes.pmhllll12.cloud   (TLS)         │   └→ Traefik ─ cert-manager (self-signed)
 │                                      │       ├ /chat, GET, POST /query → api
 │                                      │       └ /grafana → Grafana
 │                                      ├ api, db (PVC)
 └─ ssh -L 16443:127.0.0.1:6443 ──────→ ├ anomaly-worker (PVC)
    (kubectl, helm)                     ├ Prometheus (PVC), Grafana
                                        └ CronJob daily-report, maintenance
```

- 관리 경로는 내 IP의 SSH 하나뿐입니다. `kubectl`·`helm`은 SSH 터널로 K3s API에 붙습니다.
- 방문자 경로도 포트를 열지 않습니다. 클러스터 안의 cloudflared(`infra/k3s/tunnel.sh`)가 Cloudflare로 나가는 연결만 만들고 Traefik:443으로 전달합니다. 보안 목록 인바운드는 SSH 하나뿐입니다.
- 서버는 이미지를 GHCR에서 받아 옵니다 (빌드는 CI만).

### 임시 공개 데모 (개인 PC k3d + Cloudflare Tunnel, 2026-10-02 서버로 이전)

VM이 재고 부족으로 생성되지 않는 동안, 같은 차트·`values-oci.yaml`·GHCR 이미지를 개인 PC의 k3d 클러스터에 올리고 Cloudflare Tunnel로 같은 주소(`mes.pmhllll12.cloud`)에 공개합니다 (2026-10-02~).

```
visitor ─ https ─→ Cloudflare edge (TLS) ═══ tunnel (outbound only) ═══ cloudflared container
                                                                          │ k3d Docker network
PC (WSL2 · Docker)                                                        ↓
 └ k3d mini-mes-demo ─ serverlb :443 (host 127.0.0.1:28443 only) ─→ Traefik ─→ api · Grafana …
```

- **인바운드 포트를 열지 않습니다.** cloudflared가 Cloudflare로 나가는 연결만 만들고, k3d 네트워크 안에서 serverlb:443으로 전달합니다. 호스트에는 127.0.0.1로만 바인딩합니다.
- **TLS:** 공개 인증서는 Cloudflare 엣지가 맡습니다. 터널 뒤에서는 Let's Encrypt HTTP-01을 쓸 수 없어, Traefik은 자체 서명 인증서(`infra/local-demo/values-demo.yaml`의 `clusterIssuer: selfsigned`)를 쓰고 cloudflared가 검증을 끄되 SNI는 실제 호스트로 보내 IngressRoute와 맞춥니다.
- **rateLimit:** 터널을 거치면 출발지가 모두 cloudflared라, Cloudflare가 넣는 방문자 IP 헤더(`Cf-Connecting-Ip`)로 제한합니다. origin은 터널로만 닿고 Cloudflare가 이 헤더를 덮어쓰므로 위조할 수 없습니다.
- **상시 실행:** cloudflared는 WSL 서비스 대신 Docker 컨테이너(`restart unless-stopped`)로 돌립니다. WSL은 터미널이 닫히면 종료될 수 있기 때문입니다. k3d 노드 컨테이너도 Docker와 함께 다시 켜집니다.
- **재현:** `infra/local-demo/tunnel.sh` — 터널 생성(있으면 재사용), 설정 파일 생성, DNS CNAME, 컨테이너 실행까지. 터널 인증 정보와 설정 파일은 레포 밖(`~/.cloudflared/`)에 둡니다.
- **이전:** 같은 날 VM이 생성되어, 같은 터널을 서버 클러스터의 cloudflared Deployment(`infra/k3s/tunnel.sh`)로 옮기고 PC 쪽 컨테이너는 멈췄습니다. 주소·DNS·TLS·rateLimit 방식은 그대로이고, 이 경험으로 서버도 80/443을 열지 않는 터널 방식으로 정했습니다.

### Terraform (`infra/terraform/oci/`)

| 자원 | 내용 |
|---|---|
| VCN · 인터넷 게이트웨이 · 라우트 테이블 | 10.0.0.0/16, 기본 경로를 인터넷 게이트웨이로 |
| 보안 목록 | 인바운드는 **SSH(22)를 `allowed_ssh_cidr`에만**, 그리고 Path MTU용 ICMP 3/4. 아웃바운드 전체 허용 |
| 서브넷 | 10.0.1.0/24, 공인 IP 할당 |
| VM | `VM.Standard.A1.Flex`, 기본 2 OCPU / 12GB(서버는 재고 때문에 1 OCPU / 6GB로 생성, `terraform.tfvars`에 고정), 부트 볼륨 50GB, 최신 Ubuntu 24.04(aarch64) 이미지 |
| cloud-init | iptables REJECT 규칙 제거 → K3s(v1.36.4) 설치 → kubeconfig를 ubuntu 사용자에게 복사 |
| 예산 (`budget.tf`) | 월 예산 1(청구 통화), 실제 지출이 1%를 넘으면 / 월말 예상이 예산을 넘으면 이메일. 상시 무료만 쓰므로 지출은 0이어야 하고, 과금이 생기면 바로 알기 위한 안전장치 (지출을 막지는 않음) |
| 할당량 (`quota.tf`) | 생성 단계에서 거부하는 안전장치. A1만 2 OCPU / 12GB, 블록·부트 볼륨 합계 200GB·백업 5개 허용, 나머지 유료 VM shape·로드밸런서·DB와 쓰지 않는 유료 서비스 64개(OKE·Functions·파일/오브젝트 스토리지·PostgreSQL·Redis·Data Science·AI·DNS·Email·KMS·VPN·WAF 등, 10-06 추가)는 0. VCN·공인 IP·계정 관리·무료 관리 기능(Monitoring·Logging·Notifications 등)은 그대로. Terraform뿐 아니라 콘솔·API로 만들어도 적용되고, 기존 자원에는 영향 없음. 데이터 전송량처럼 할당량 대상이 아닌 과금은 예산 알림으로만 잡힘 |

- **상시 무료 범위 안에서만** 만듭니다 (A1 합계 2 OCPU / 12GB — 2026-06-15에 4 OCPU / 24GB에서 줄어듦, 블록 볼륨 합계 200GB). 무료 체험 기간이 끝나도 사라지거나 과금되는 자원이 없게 하기 위함입니다. 계정은 A1 재고를 잡기 위해 유료(Pay As You Go)로 전환했으므로(2026-10-02), 한도를 넘는 사양은 `ocpus`(1~2)·`memory_gb`(12 이하)·`boot_volume_gb`(50~200) 변수 validation이 plan 단계에서 거부합니다.
- 이미지가 새로 나와도 VM을 다시 만들지 않도록 이미지 ID와 metadata는 `ignore_changes`로 둡니다.
- 무료 ARM 재고가 없으면 `retry-apply.sh`가 5분 간격으로 다시 시도합니다. 재고 부족이 아닌 오류는 즉시 멈춰, 설정 오류를 반복 호출하지 않습니다.
- `apply`는 `plan -out=tfplan`으로 저장한 plan만 적용합니다 (확인한 plan과 다른 변경이 들어가지 않게).

## 보안 설계

| 항목 | 방식 | 이유 |
|---|---|---|
| 외부 노출 | SSH 22만, 내 IP/32만. `0.0.0.0/0`은 변수 validation에서 거부 | 공격 표면 최소화 |
| K3s API | 6443을 열지 않고 SSH 터널(`ssh -L 16443:127.0.0.1:6443`)로 접속 | API 서버를 인터넷에 노출하지 않음. 공인 IP를 인증서(tls-san)에 넣을 필요도 없음 |
| 방문자 공개 범위 | Traefik IngressRoute 규칙: GET·HEAD(`/metrics`, `/machining-quality` 제외)와 `/grafana`는 공개, `POST /query`는 rateLimit, 그 밖은 basic-auth | API에 인증이 없어 쓰기 요청(가짜 생산실적 등록 등)을 그대로 열면 데이터가 오염됨. 조회·채팅은 방문자가 직접 써 볼 수 있게 |
| 공개 데이터셋 원본 | KAMP CSV는 저장소·이미지에 넣지 않고 `deploy.sh`가 로컬 파일로 ConfigMap 생성, 전체를 CSV로 내려받는 `GET /machining-quality`는 basic-auth (집계 `/summary`는 공개) | 원본 재배포 방지 (KAMP 이용약관) |
| `POST /query` 남용 | IP당 rateLimit(분당 약 3회, Traefik) + 하루 8건 상한(api, `NLQ_DAILY_LIMIT`, 넘으면 429) + 제공자 Gemini 고정(`NLQ_ALLOWED_PROVIDERS`) | Gemini 무료 등급은 하루 20회이고 질문 1건에 보통 2회 호출. 요청 본문의 `provider`로 다른(유료) 제공자를 고르지 못하게 |
| 클라이언트 IP | Traefik Service `externalTrafficPolicy: Local` (`infra/k3s/traefik-config.yaml`) | ServiceLB를 거치며 출발지 IP가 바뀌면 rateLimit이 모든 방문자를 한 IP로 묶음 |
| TLS | 공개 인증서는 Cloudflare 엣지, 터널 → Traefik 구간은 cert-manager 자체 서명 (cloudflared는 SNI를 실제 호스트로) | 80을 열지 않으면 Let's Encrypt HTTP-01을 쓸 수 없음. 80/443 직접 공개로 바꿀 때를 위해 `letsencrypt-prod` ClusterIssuer는 남겨 둠 |
| basic-auth 비밀번호 | `deploy.sh`가 `MES_ADMIN_PASSWORD`로 htpasswd(apr1) Secret 생성, 비밀번호는 stdin으로 전달 | values·저장소·프로세스 목록에 비밀번호가 남지 않게 |
| Prometheus | 공개하지 않고 SSH 터널 / `kubectl port-forward` | 인증이 없고 방문자에게 필요한 화면은 Grafana로 충분 |
| OCI 자격 증명 | API 키는 `~/.oci/config`와 개인키 파일에만 | 코드·tfvars에 키를 두지 않음 |
| Terraform 파일 | `terraform.tfvars`, state, plan, kubeconfig는 gitignore | 테넌시 ID·IP·state의 자원 정보가 저장소에 올라가지 않게 |
| LLM 키 | `.env` → `kubectl create secret`, 차트는 `optional` 참조 | values(커밋됨)에 키를 넣지 않음. Secret이 없어도 `/query`만 503 |
| Grafana 관리자 비밀번호 | 배포 스크립트가 `GRAFANA_ADMIN_PASSWORD`로 전달 | 차트 기본값(admin)은 로컬 검증용 |
| 학습 GPU exporter (집 PC) | 127.0.0.1 바인딩 + Cloudflare Tunnel + Access 서비스 토큰, 토큰은 `<release>-gpu-node` Secret 파일 | 집 PC에 인바운드 포트를 열지 않고, 토큰 없는 요청은 Cloudflare 엣지에서 차단 (아래 "학습 GPU 원격 모니터링") |
| Discord 웹훅 URL | `.env` → `<release>-alerting` Secret(optional), 없으면 `.invalid` 기본값 | URL만 알면 누구나 채널에 글을 쓸 수 있는 비밀값. 없어도 Grafana는 떠야 함 |

- Oracle의 Ubuntu 이미지는 기본 iptables가 22번 외 INPUT과 **모든 FORWARD를 REJECT**해 파드 네트워크가 막힙니다. cloud-init에서 REJECT 규칙만 지우고, 외부 방화벽 역할은 VCN 보안 목록에 맡깁니다.
- Grafana는 익명 Viewer 접근을 켠 채 `/grafana`로 공개합니다 (대시보드 조회만, 편집·관리는 관리자 비밀번호). 데이터소스는 MES 메트릭뿐인 Prometheus입니다.

## CI/CD

`.github/workflows/ci.yml`이 push·PR마다 실행됩니다.

```
 test (ruff, API pytest + Postgres)          ─┐
 anomaly-worker-test (ruff, 워커·평가 단위)    ├─→ docker-build (api, anomaly-worker)
 chart (복사본 diff, helm lint/template)      ─┘     amd64 + arm64 (QEMU, GHA 캐시)
 terraform (fmt -check, init -backend=false, validate)     main push일 때만 GHCR push
                                                             태그: sha-<커밋>, latest
```

- 서버 VM이 ARM(A1)이라 이미지를 **amd64/arm64 멀티아키텍처**로 빌드합니다. PR에서는 빌드만 확인하고, main에 push할 때만 GHCR에 올립니다.
- Terraform은 CI에서 자격 증명 없이 문법·구성만 검사하고, `plan`/`apply`는 로컬에서 합니다.
- **자동 배포(CD)는 아직 없습니다.** 서버 SSH가 내 IP에만 열려 있어 GitHub Actions 러너가 접속할 수 없기 때문입니다. 배포는 `infra/k3s/deploy.sh <이미지 태그>`로 커밋 단위 태그를 지정해 합니다. 서버 안에서 이미지를 끌어오는 방식(pull 기반 GitOps)이 다음 후보입니다.

## Helm 차트 (`charts/mini-mes/`, 0.14.2)

| 구성 요소 | 리소스 | 비고 |
|---|---|---|
| api | Deployment · Service | readiness/liveness probe, DB 준비를 기다리는 initContainer(`pg_isready`), LLM 키 Secret optional 참조 |
| db | Deployment · Service · PVC · Secret · ConfigMap | `db/schema.sql` 복사본을 최초 초기화 때 실행 |
| anomaly-worker | Deployment · Service(메트릭) · PVC(모델) | 모델은 PVC에 저장, 파드를 다시 만들어도 유지 |
| Prometheus · Grafana | Deployment · Service · PVC(Prometheus) · ConfigMap | compose의 `monitoring/` 구성과 같음, 대시보드 프로비저닝 |
| 일일 리포트 | CronJob | 매일 00:10 `Asia/Seoul`에 `POST /reports/daily` (전날 리포트 저장) |
| 정비 추천 (`maintenance.enabled`) | CronJob | 매시 5분에 `POST /maintenance-recommendations/generate` (추천 생성, 48시간 지난 승인 대기 추천 만료, 새 추천·만료 12시간 전 Discord 알림 — 웹훅 Secret은 Grafana와 공유). 화면·조회는 공개, 승인·거절·완료는 basic-auth |
| 알림 | Grafana 알림 규칙 ConfigMap, 웹훅 Secret(optional) | 열화 경보·급변 이상 다발·수집 대상 다운·모델 없음, 학습 GPU 온도 위험·노드 다운 → Discord |
| 학습 GPU 수집 (`monitoring.gpuNode.enabled`, 기본 꺼짐) | Prometheus job `gpu-node` · Secret 볼륨(optional) | 집 PC exporter를 Cloudflare Tunnel로 수집, Access 서비스 토큰 헤더는 Secret 파일에서 (아래 "학습 GPU 원격 모니터링") |
| 데모 데이터 (`simulator.enabled`, 기본 꺼짐) | Deployment · ConfigMap(`files/simulate.py`) | api 이미지에 시뮬레이터 스크립트를 마운트해 실행 (별도 이미지 없음), 클러스터 안에서 api Service로 직접 전송 |
| 정밀가공 데이터 (`machiningData.enabled`, 기본 꺼짐) | 훅 Job(post-install/upgrade) · CronJob · ConfigMap(optional) | api 이미지의 `load_machining_quality.py` 사용. 훅 Job은 테이블이 비었을 때만(`--if-empty`) 재생 적재해 배포할 때마다 재생이 처음으로 돌아가지 않게, CronJob은 3일마다 03:00 KST 재생 재시작. CSV ConfigMap이 없으면 건너뜀 |
| RAG 문서 검색 (`rag.enabled`, 기본 꺼짐) | ConfigMap(문서 원문) · PVC(임베딩 모델) · 훅 Job(post-install/upgrade) | 문서는 `files/rag-corpus/` 복사본(키의 `/`를 `__`로 바꾸고 볼륨 `items`로 폴더 복원), int8 모델은 `kubectl cp`. 훅 Job은 `load_rag_corpus.py --if-ready`: 멱등, 모델 없으면 문서만, RAG 테이블 없으면 건너뜀 |
| 외부 공개 (`ingress.enabled`, 기본 꺼짐) | Certificate · Traefik IngressRoute · Middleware(redirect, basic-auth, rateLimit) | 켜면 Grafana를 `/grafana` 하위 경로로 제공(`GF_SERVER_ROOT_URL`), cert-manager·ClusterIssuer는 `deploy.sh`가 설치 |

- `files/schema.sql`, `files/grafana-dashboard.json`, `files/grafana-alerting.yml`, `files/simulate.py`, `files/rag-corpus/`는 원본의 복사본입니다 (Helm은 차트 밖 파일을 못 읽음). CI의 chart 작업이 원본과 diff로 비교해 어긋나면 실패합니다.
- 차트가 쓰는 외부 이미지(postgres, Prometheus, Grafana, curl)는 모두 arm64를 지원합니다.

## 학습 GPU 원격 모니터링

비전검사 모델(PatchCore·YOLO)은 집 PC(Windows 11 + WSL2 Ubuntu, RTX 3050 6GB)에서 학습합니다. 이 GPU의 온도·사용률·VRAM·전력을
서버의 mini-mes Prometheus/Grafana에서 함께 보고, 과열·노드 다운을 Discord로 받습니다.
이전에는 별도 레포(`gpu-fleet-ops`)에서 로컬 Prometheus/Grafana로만 보던 것을 이 레포 하나로 합쳤습니다 (2026-12-08).

### 아키텍처

```
집 PC (Windows 11 + WSL2, RTX 3050)
 ├ WSL Docker: nvidia_gpu_exporter 1.2.1 ── 127.0.0.1:9835 (LAN 비공개)
 └ cloudflared (Windows 서비스) ── localhost:9835 ── 나가는 연결만 (인바운드 포트 없음)
        ║ Cloudflare Tunnel
        ▼
Cloudflare 엣지: gpu-exporter.pmhllll12.cloud
 └ Access (Service Auth 정책) ── 서비스 토큰 헤더가 없으면 여기서 차단
        ▲ https + CF-Access-Client-Id / CF-Access-Client-Secret
        │
OCI K3s (mini-mes 차트, values-oci)
 ├ Prometheus ── job "gpu-node", 15초 간격 (토큰은 Secret 파일)
 ├ Grafana ── "mini-mes 개요" 대시보드의 "학습 GPU" row
 └ Grafana Alerting ── GPU 온도 위험 / GPU 노드 다운 ──→ Discord
```

| 구성 요소 | 위치 | 비고 |
|---|---|---|
| exporter | `infra/gpu-node/docker-compose.yaml` (집 PC WSL) | 127.0.0.1에만 바인딩 — LAN에 열지 않음 |
| 터널·Access | Cloudflare Zero Trust (집 PC의 기존 cloudflared 서비스에 호스트명 추가) | 설정 절차: `infra/gpu-node/README.md` |
| 수집 | 차트 `monitoring.gpuNode` (기본 꺼짐) → `infra/k3s/values-oci.yaml`에서만 켬 | job `gpu-node`, instance `home-pc-rtx3050`, 15초 간격. 로컬 compose `prometheus.yml`은 주석 예시만 |
| 대시보드 | "mini-mes 개요" 아래 "학습 GPU" row: 온도·사용률·VRAM(총량 점선)·전력 | 전력은 `nvidia_smi_power_draw_watts`. `gpu-fleet-ops`는 `power_limit_watts`(고정 설정값)를 사용량으로 표시하고 있었음 → 한도는 점선 기준선으로만 |
| 알림 | `grafana-alerting.yml`의 `gpu-node` 그룹: GPU 온도 위험(> 75°C 5분), GPU 노드 다운(`up == 0` 2분) | 기존 Discord 수신처. 둘 다 warning, 데이터 없음 = OK |

### 보안 선택: Cloudflare Access 서비스 토큰

GPU 메트릭이 민감하진 않지만, 공개 호스트명이면 누구나 집 PC까지 요청을 보낼 수 있고 GPU 모델·드라이버·학습 시간대가 드러납니다.

| 선택지 | 판단 |
|---|---|
| **Access 서비스 토큰 (선택)** | 토큰 없는 요청을 **Cloudflare 엣지에서** 막아 집 PC 트래픽이 생기지 않음. exporter를 바꾸지 않음. Zero Trust 대시보드에서 토큰 만료·폐기·재발급, 허용·거부 로그 |
| exporter basic auth | 모든 요청이 터널을 타고 집 PC까지 와서 거부됨. exporter에 웹 설정·bcrypt 해시 파일을 붙여야 함. 차트는 지원(`auth.type: basicAuth`)하지만 Cloudflare를 쓰지 않을 때용 |
| 인증 없이 공개 | 제외 |

- Prometheus v2.55.1의 `http_headers.<이름>.files`로 `CF-Access-Client-Id`·`CF-Access-Client-Secret` 헤더를 보냅니다. 값은 values·저장소에 넣지 않고 `<release>-gpu-node` Secret을 `/etc/prometheus-secrets/gpu-node`에 파일로 마운트합니다(`/etc/prometheus`는 읽기 전용 ConfigMap이라 그 아래에 겹쳐 마운트하지 않음).
- Secret은 `optional`이라, 없거나 키가 틀려도 Prometheus는 정상으로 뜨고 `gpu-node` job만 실패합니다(→ "GPU 노드 다운" 알림). Secret 값은 요청마다 파일에서 읽으므로 교체 후 재시작이 필요 없습니다.
- 헤더는 엣지까지 HTTPS로만 갑니다. Access 정책을 잘못 만들면(Bypass·Everyone) 그대로 공개되므로, 설정 직후 토큰 없는 `curl`이 302/403인지 확인합니다.

### 알림 규칙을 따로 둔 이유

기존 "수집 대상 다운"(`mes-target-down`)은 `up{job=~".*(api|anomaly-worker)"}`만 보므로 `gpu-node`를 잡지 않습니다.
정규식에 넣지 않고 별도 규칙으로 둔 이유는, 집 PC는 학습하지 않을 때 **계획적으로 꺼지는 노드**라 서비스 장애(critical)와 같은 급으로 울리면 안 되고,
그 규칙은 데이터가 없으면 알림(`noDataState: Alerting`)이라 GPU 수집을 켜지 않은 compose·차트 기본 환경에서도 울리게 되기 때문입니다.
GPU 규칙은 둘 다 warning, 데이터 없음 = OK입니다. 알림 제목에는 `instance`(예: `🔴 GPU 노드 다운 · home-pc-rtx3050`)가 붙습니다.

### 노드 다운 알림 시연

1. 서버 Grafana "학습 GPU" row에 값이 나오고, Prometheus Targets에서 `gpu-node`가 UP인지 확인 (`kubectl port-forward svc/mini-mes-prometheus 19090:9090`)
2. 집 PC를 끕니다 (빠르게 하려면 WSL에서 `docker compose -f infra/gpu-node/docker-compose.yaml stop`)
3. 다음 수집(15초 이내)부터 `up{job="gpu-node"} = 0` → 규칙 평가(30초 간격)에서 Pending → 2분 지속 후 Firing → 그룹 대기 30초 뒤 Discord에 `🔴 GPU 노드 다운 · home-pc-rtx3050` (끈 뒤 약 3~3.5분)
4. 다시 켜면 (Windows 부팅 후 WSL을 한 번 시작해야 exporter 컨테이너가 뜸) 수집이 돌아오고 `✅ 해소 · GPU 노드 다운` 알림
5. 꺼 둔 상태가 길어지면 4시간마다 재발송됩니다. 계획된 종료라면 Grafana Alerting → Silences에서 `alertname="GPU 노드 다운"`을 기간 지정으로 묶습니다.

**사전 검증 (2026-12-08, WSL Docker 일회용 스택):** 실제 집 PC·Cloudflare 없이 Grafana 11.3.0 + Prometheus v2.55.1 + 가짜 exporter(헤더 검사, 값·다운 조절) + 가짜 Discord 웹훅으로 차트가 렌더링한 설정 그대로 확인했습니다.
- 서비스 토큰 헤더 2개가 Secret 파일에서 읽혀 전달되고, `{job="gpu-node", instance="home-pc-rtx3050"}`으로 저장됨. Secret이 없으면 Prometheus는 정상 기동하고 `gpu-node`만 down
- 규칙 6개 프로비저닝, "학습 GPU" row 4개 패널이 Grafana 데이터소스로 값 반환·렌더링 (전력은 소비 전력 실선 + 한도 점선)
- 온도 80°C 유지 → `🔴 GPU 온도 위험 · home-pc-rtx3050` / "GPU 온도 80°C (75°C 초과 5분 지속)" 발송
- exporter 503 → 3분 30초 안에 `🔴 GPU 노드 다운 · home-pc-rtx3050` 발송. 같은 스택에서 api·워커가 없어 기존 "수집 대상 다운"도 울렸지만 `gpu-node`는 그 규칙에 들어가지 않음(별도 규칙만)
- 복구하면 `✅ 해소 · GPU 노드 다운 · home-pc-rtx3050` (복구 후 4분 30초 안에 — 그룹 간격 5분 때문에 발생 알림보다 늦음)
- 실제 서버·Cloudflare Access·Discord 채널로의 시연은 서버 배포 후 (아래 검증 기록에 추가 예정)


### 트러블슈팅 (`gpu-fleet-ops`에서 옮김)

| 문제 | 원인 | 조치 |
|---|---|---|
| Docker 컨테이너가 GPU를 인식하지 못함 | WSL에 **NVIDIA Container Toolkit**이 없음 (Windows 드라이버만으로는 WSL 안 `nvidia-smi`만 되고, 컨테이너에는 GPU가 전달되지 않음) | WSL Ubuntu에 `nvidia-container-toolkit` 설치 → `sudo nvidia-ctk runtime configure --runtime=docker` → `sudo systemctl restart docker`. `docker run --rm --gpus all ubuntu nvidia-smi`로 확인 |
| **WSL 디스크 용량 부족** | Docker build cache가 14GB 이상 쌓임. WSL 가상 디스크(`ext4.vhdx`)는 안에서 지워도 자동으로 줄지 않음 | `docker system prune -a --volumes`로 정리(볼륨까지 지우므로 compose DB·모델 볼륨이 있으면 `--volumes` 빼고 실행) → `wsl --shutdown` 후 diskpart로 vhdx 압축(`select vdisk file=<경로>\ext4.vhdx` → `attach vdisk readonly` → `compact vdisk` → `detach vdisk`)해 Windows 디스크 공간까지 회수 |
| **3000번 포트 충돌** | `gpu-fleet-ops`의 로컬 Grafana와 다른 로컬 프로젝트(Next.js)가 둘 다 3000번 사용. 당시엔 컨테이너를 번갈아 `docker start/stop`으로 임시 해결 | 통합 후 집 PC에서 GPU용 Grafana는 없어지고(서버 Grafana 사용) exporter는 9835만 씁니다. 다만 mini-mes 로컬 compose Grafana도 `3000:3000`이라 같은 충돌이 날 수 있습니다 → compose를 고치지 않고 `docker-compose.override.yml`에 `services: grafana: ports: !override ["3001:3000"]`로 호스트 포트만 바꿈 (`!override`가 없으면 포트 목록이 합쳐져 3000도 그대로 열림). k3d 검증 port-forward는 13000 |

### 한계

- 집 PC가 꺼져 있는 동안은 GPU 메트릭이 없고, 노드 다운 알림은 Silence로 묶지 않으면 4시간마다 반복됩니다.
- Windows 재부팅 후 WSL이 시작되기 전까지는 exporter가 뜨지 않습니다 (`.wslconfig` 유휴 종료는 꺼 둠). 노드 다운 알림이 이 상황을 알려 줍니다.
- 노드가 꺼지면 온도 데이터도 사라져 "GPU 온도 위험"이 발생 중이었다면 해소(`✅ 해소 · GPU 온도 위험`)로 바뀝니다 (데이터 없음 = OK). 실제로 식은 것과 구분하려면 같은 시각의 "GPU 노드 다운"을 함께 봅니다 (사전 검증에서 확인).
- 수집 경로가 Cloudflare에 의존합니다. Cloudflare 장애도 "GPU 노드 다운"으로 보입니다 (원인 구분은 Prometheus Targets의 오류 메시지로).
- exporter는 nvidia-smi를 실행하는 1.x를 고정했습니다. 2.x는 기본 수집 방식이 NVML로 바뀌어, 올릴 때 메트릭을 다시 확인해야 합니다.

## 검증 기록

| 날짜 | 환경 | 내용 | 결과 |
|---|---|---|---|
| 2026-09-28 | k3d (k3s v1.30.4), 차트 0.3.x | 파드 5개, 워커 학습·판정, 모델 PVC 유지, Prometheus PVC 이력 유지, DB 대기 initContainer | 재시작 0회 (initContainer 추가 전 api 3회 재시작) |
| 2026-09-29 | k3d (k3s v1.36.4, 서버와 같은 버전) | `deploy.sh`로 **GHCR `sha-f33e75c` 이미지** 배포 (서버와 같은 values) | 파드 5개 Running·재시작 0회, LLM Secret 주입, 학습·판정, 스크레이프 대상 up, Grafana 기본 비밀번호 거부 |
| 2026-09-29 | k3d (k3s v1.36.4), 차트 0.6.0 | 일일 리포트 CronJob을 수동 Job으로 실행 | 전날 리포트 3행 저장, 렌더링 리소스 20개 kubeconform(strict) 통과 |
| 2026-09-29 | k3d (k3s v1.36.4), 차트 0.7.0 | Grafana 알림 프로비저닝 | 웹훅 Secret 없이 파드 5개 Running·규칙 4개 등록, Secret 생성 후 URL 교체 |
| 2026-09-29 | Oracle Cloud ap-osaka-1 | 예산·알림 규칙 (`plan -target`으로 예산 3개만, 재시도 스크립트 멈춘 뒤 적용) | 3개 생성 |
| 2026-09-29 | Oracle Cloud ap-osaka-1 | `terraform apply` (plan 6개) | 네트워크 5개 생성, VM은 `Out of host capacity` → 재시도 중 |
| 2026-10-01 | Oracle Cloud ap-osaka-1 | `retry-apply.sh` (1 OCPU / 6GB, 2분 간격), plan은 VM 1개 추가만 남음 | 계속 `Out of host capacity` → 재시도 중 |
| 2026-10-01 | k3d (k3s v1.36.4), 차트 0.8.0 | 시뮬레이터 Deployment (5초 간격으로 단축) | 파드 Running·재시작 0회, api Service로 전송 201, 렌더링된 ConfigMap 스크립트가 원본과 동일 |
| 2026-10-01 | k3d (k3s v1.36.4 / Traefik 3.7.8), 차트 0.8.0 | 외부 공개 구성을 `deploy.sh`로 배포 (자체 서명 ClusterIssuer, `mes.localtest.me`, LLM 호출 없음) | 인증서 Ready, HTTP→HTTPS 301, 공개 경로 200, 쓰기·`/metrics`는 인증 없이 401·인증 시 통과, `/query` 다른 제공자 403·연속 6회 중 3번째부터 429, 파드 5개 재시작 0회 (k3s v1.30 / Traefik 2.11에서도 같은 결과) |
| 2026-10-02 | 개인 PC k3d `mini-mes-demo` (k3s v1.36.4) + Cloudflare Tunnel | GHCR `latest`를 `values-oci.yaml` + `values-demo.yaml`로 배포, `tunnel.sh`로 터널·DNS·cloudflared 컨테이너 | 엣지 연결 4개(icn), 외부에서 `/chat`·`/grafana`·`/docs`·GET API 200, 인증 없는 `POST /equipment` 401, 스크립트 재실행 시 터널·DNS 재사용 (`/query`는 체험 한도 때문에 미호출) |
| 2026-10-02 | **Oracle Cloud ap-osaka-1** A1 1 OCPU / 6GB, k3s v1.36.4 (arm64) | 유료(PAYG) 전환 직후 VM 생성(재시도 8회째) → `deploy.sh latest`(GHCR arm64 이미지) → 정상 데이터 300건×3으로 두 모델 학습 → `tunnel.sh`로 cloudflared Deployment, PC 터널 중지 | cloud-init 완료·K3s Ready, 파드 7개 Running·재시작 0회, 인증서 Ready(자체 서명), 외부에서 공개 경로 200·잠금 경로 인증 없이 401·인증 시 200, Grafana 기본 비밀번호 403, 응답이 서버 데이터임을 확인(판정 수) |
| 2026-10-02 | Oracle Cloud ap-osaka-1 | 계정 전체 자원 읽기 전용 점검 → 할당량 정책(`quota.tf`) 적용 (plan에 VM 사양 변경이 끼어 tfvars를 실제 1/6으로 고정한 뒤 1개 추가만 적용) | 할당량 대상 자원 VM 1대·부트 볼륨 50GB·VCN 1개 (그 외 볼륨·백업·고정 IP·LB 없음), 이번 달 실제·예상 지출 0. 유효 한도 A1 2 OCPU(사용 1)·12GB(사용 6)·E4 0·스토리지 200GB(사용 50) |
| 2026-10-13 | k3d (k3s v1.36.4 / Traefik 3.7.8), 차트 0.9.0 | 정밀가공 데이터 적재를 `deploy.sh`로 서버 values와 같이 배포 (로컬 이미지, 시뮬레이터 끔) | ConfigMap(512KB) server-side apply, 훅 Job 재생 적재 1,085행, `helm upgrade` 때 `--if-empty`로 건너뜀(loaded_at 그대로), CronJob 수동 실행 시 재생 재시작, `/machining-quality`·CSV·`/metrics` 인증 없이 401·인증 시 200, `/summary`·`/chat`·`/oee`·`/grafana/` 200. 같은 과정을 k3d 기본 이미지(Traefik 2.10)로 만든 클러스터에서는 모든 경로 404 (원인 미확인, 10-01 Traefik 2.11에서는 정상) |
| 2026-10-13 | **Oracle Cloud** 서버, 차트 0.8.0 → 0.9.0 | `deploy.sh latest` → 적재 훅 Job 실패(아래 발견한 문제) → `deploy.sh sha-2635410`으로 재배포 | revision 3 deployed, api·워커·시뮬레이터 새 파드, 훅 Job이 재생 적재 1,085행(SerialNo 중복 표시 198행, 16:11 KST부터 약 3일에 걸쳐 도착), CronJob 등록, 외부에서 `/machining-quality`·CSV·`/metrics` 401, `/machining-quality/summary`·`/chat`·`/oee`·`/grafana/`·`/docs` 200, 메트릭 `mes_machining_*` 노출. 서버 `/query`는 방문자 한도 때문에 미호출(같은 모델로 로컬 확인) |
| 2026-10-14 | **Oracle Cloud** 서버, 차트 0.9.0 → 0.9.1 | `deploy.sh sha-f171e09` → 워커 파드에서 `kubectl exec deploy/mini-mes-anomaly-worker -- python machining_predict.py` 1회 | revision 5 deployed, `machining_prediction` 410행(로컬과 같은 TP 32·FP 0·FN 2), 외부 `/machining-quality/summary`에 `prediction` 노출(재생 중이라 예측 대상 08-25 행이 10-15 12:57~23:11 KST에 도착하기 전까지 `evaluated` 0), `/chat`·`/oee`·`/grafana/`·`/docs` 200 |
| 2026-10-15 | **Oracle Cloud** 서버 | `deploy.sh sha-27da7c3` (채팅 화면 인트로) | revision 6 deployed, 외부에서 `/chat`·`/static/intro.js`·`/static/intro.css`·`/health`·`/machining-quality/summary`·`/query/quota`·`/grafana/` 200, Playwright로 인트로 재생 후 오버레이 제거·입력창 포커스 확인 |
| 2026-10-15 | **Oracle Cloud** 서버 | `deploy.sh sha-fc32ba4` (채팅 화면 상단 링크 버튼) | revision 7 deployed, api 새 파드 Running, 외부 `/chat`에 새 스타일 반영, `/health`·`/static/intro.js` 200 |
| 2026-10-13 | Oracle Cloud 서버 | `deploy.sh sha-6aa0eb5` (적재 스크립트 테이블 생성 수정 반영) | revision 4 deployed, api·워커·시뮬레이터 새 이미지, 훅 Job은 `--if-empty`로 건너뛰어 재생 유지(1,085행 중 57행 도착), 공개 경로 200·잠금 경로 401 |
| 2026-10-06 | Oracle Cloud ap-osaka-1 | 카드 청구 문의로 Usage·Budget·Invoice API 읽기 전용 조회 → 할당량 정책에 쓰지 않는 유료 서비스 64개 0 추가 | 10-02~10-05 사용량은 A1 1 OCPU·6GB 상시, 무료 블록 볼륨, 아웃바운드 하루 0.02~0.04로 비용 전부 0 (청구 통화 SGD), 예산 실제·예상 지출 0, 인보이스 0건. 정책 ACTIVE(문장 73개), 적용 후 plan 변경 없음, 서버 /chat 200 |
| 2026-12-04 | k3d (k3s v1.36.4), 차트 0.13.0 | `rag.enabled=true`로 설치(로컬 api 이미지, 모니터링·이상탐지 워커 끔) → int8 모델 `kubectl cp` → 적재 → 이미지 교체 `helm upgrade` → api 재시작 | 훅이 문서 28·조각 157 적재, 모델 전 `/rag/search` 503, 임베딩 157개 9.6초 후 검색 정상(`ACT-SC-TTP` 1위), 업그레이드·재시작 후 적재 "그대로 28·새 임베딩 0", 모델 PVC 유지, api 파드 메모리 494MiB(최대 599MiB, 적재 포함) |
| 2026-12-08 | WSL Docker 일회용 스택 (Grafana 11.3.0, Prometheus v2.55.1), 차트 0.14.2 렌더링 결과 | 학습 GPU 수집·대시보드·알림 (가짜 exporter·웹훅) | 헤더 인증 수집 up, Secret 없을 때 해당 job만 down, 패널 4개 값·렌더링, GPU 온도 위험·GPU 노드 다운 Discord 형식 발송, 복구 후 해소 알림(`✅ 해소 · GPU 노드 다운 · home-pc-rtx3050`, 복구 후 4분 30초 안에) |
| 2026-12-08 | Oracle Cloud ap-osaka-1 | 작업 PC를 바꿔 서버 SSH 접근을 다시 만듦(예전 PC 사용 불가). 시리얼 콘솔로 GRUB 진입은 실패(펌웨어·GRUB 출력이 안 보임) → 임시 A1 VM에 부트 볼륨을 붙여 `authorized_keys`에 새 키 추가 후 예전 키 삭제, 보안 목록 SSH 허용 IP 교체. 임시 VM 생성이 할당량으로 거부돼 원인 확인 → `quota.tf`에 A1 리전 단위 할당량 두 줄 추가(콘솔에 먼저 적용) | 서비스 중단 약 6분(12:37~12:43), 파드 전부 복구·/chat 200, 임시 VM은 부트 볼륨까지 삭제. 콘솔 변경(보안 목록 IP·할당량)은 Terraform state가 예전 PC에만 있어 코드와 state가 어긋난 상태 |
| 2026-12-08 | **Oracle Cloud** 서버, 차트 0.9.1 → 0.14.2 | 이 PC에서 처음 배포: `pg_dump` 백업(8.3MB) → `deploy.sh sha-9c21619 --set monitoring.gpuNode.enabled=false`(관리자 비밀번호 2개 새로 생성) → `schema.sql` → 비전 모델·검사 이미지 풀·RAG int8 모델 `kubectl cp` → `load_rag_corpus.py` | revision 8 deployed(helm 2분), DB 16.15 → pgvector 16.16(같은 trixie, 기존 행 그대로), 문서 28·임베딩 157개 16.3초, 모델 3종 로드(screw는 복사 도중 1회 읽기 실패 후 자동 재로드), 시뮬레이터 검사 → 판정 저장, `/chat` 비전검사 링크·`/inspect`·`/grafana/`·`/rag/search` 200, 인증 없는 `POST /inspections` 401, 알림 규칙 6개, 노드 메모리 3.0GiB(51%), 비정상 파드 0. 서버 LLM 키·웹훅 Secret은 그대로(이 PC에 `.env` 없음) |
| 2026-12-16 | **Oracle Cloud** 서버, 차트 0.14.2 (그대로) | HTTP 메트릭 라벨 제한(PR #19) 배포: `pg_dump` 백업(319MB, 대부분 검사 이미지) → `deploy.sh sha-d0b8c1a --set monitoring.gpuNode.enabled=false` | revision 9 deployed(1분 48초), 없는 주소 5개 호출 → `path="unmatched"` 한 줄에 5건, 정적 파일은 `/static`, `/health`·`/equipment`·`/oee`·`/chat`·`/inspect`·`/docs`·`/grafana/`·`/rag/search` 200, 인증 없는 `/metrics`·`POST /inspections` 401, 비정상 파드 0. 비전 워커 메모리는 7일 19시간 가동 후 1,951MiB, 재시작 직후 989MiB (한도 3GiB, 원인 미확인) |
| 2026-12-22 | **Oracle Cloud** 서버, 차트 0.14.2 → 0.15.0 | AI 공장장 게임(PR #28~#30) 첫 배포: `pg_dump` 백업(304MB) → `deploy.sh sha-dcb58d0 --set monitoring.gpuNode.enabled=false` → Cloudflare 콘솔에서 `factory` CNAME 추가(이 PC에 cloudflared 로그인이 없어 `tunnel.sh` 대신 수동) → ConfigMap `cloudflared`에 `factory.pmhllll12.cloud` 규칙 추가 후 재시작 | revision 10 deployed, 외부에서 게임 `/`·`/league`·`/api/live`와 MES `/chat`·`/inspect`·`/health`·`/grafana/` 200, MCP `initialize` 응답, Chrome으로 공개 주소에서 하루 플레이, MES↔게임 링크 확인. 게임 파드 65MiB(한도 256MiB), 노드 메모리 3.3GiB(57%) |
| 2026-12-23 | **Oracle Cloud** 서버, 차트 0.15.0 → 0.16.0 | 정비 추천(PR #32~#34) 첫 배포: `pg_dump` 백업(302MB) → `deploy.sh sha-6c4a87a --set monitoring.gpuNode.enabled=false` → CronJob을 수동 Job으로 1회 실행 | revision 11 deployed(1분 48초), 테이블·제약·인덱스는 api 시작 때 생성, EQ-002 추천 1건(6시간 경보 6건) 생성, 외부 `/maintenance`·`/chat`·`/inspect`·`/grafana/`·게임 200, 인증 없는 승인·거절·완료·생성 401, 비정상 파드 0. Gemini(gemini-2.5-flash)가 쓴 이유에서 경보 중 값 17.76초를 "차이"로 잘못 표현 → AI는 숫자를 쓰지 않도록 변경 |
| 2026-12-23 | **Oracle Cloud** 서버, 차트 0.16.0 (그대로) | 정비 추천 이유에 숫자를 쓰지 않는 버전(PR #35) 배포: `pg_dump` 백업(309MB) → `deploy.sh sha-5270180 --set monitoring.gpuNode.enabled=false` → EQ-002 추천의 틀린 문장을 고정 문장으로 교체 | revision 12 deployed(1분 56초), 외부 `/maintenance`·`/chat`·`/inspect`·`/grafana/`·게임 200, 인증 없는 승인·거절·완료·생성 401, 비정상 파드 0. 정비 추천 CronJob의 첫 예약 실행 완료 확인. 새 프롬프트로 Gemini를 3회 호출(저장 안 함): 3회 모두 숫자 없이 방향이 맞는 문장. 표본이 3건이라 틀린 문장이 다시 나오지 않는다는 뜻은 아님 |
| 2026-12-28 | **Oracle Cloud** 서버, 차트 0.16.0 → 0.17.0 | 정비 추천 Discord 알림(PR #37) 배포: 일회용 k3d에서 새 이미지·차트 확인 → `pg_dump` 백업(300MB, 끝까지 읽히는지 확인) → `deploy.sh sha-19c6ea1 --set monitoring.gpuNode.enabled=false` → CronJob을 수동 Job으로 1회 실행 → 시험 메시지 1건 발송 | revision 13 deployed, `maintenance_notification` 테이블은 api 시작 때 생성, 외부 `/maintenance`·`/chat`·`/inspect`·`/grafana/`·게임 200, 인증 없는 승인·거절·완료·생성 401, 비정상 파드 0. `[시험]` 메시지가 Discord 채널에 표시됨. 배포 때 승인 대기 추천이 없어 실제 추천의 알림과 만료 12시간 전 알림은 서버에서 아직 확인하지 못함. 배포 전 점검: 12-23부터 추천 4건(경보 원본과 횟수 일치, 빠진 추천 없음) 중 3건이 처리되지 않고 만료, 1건은 화면에서 승인·정비 완료까지 처리 |
| 2026-12-28 | **Oracle Cloud** 서버, 차트 0.17.0 (그대로) | 정비 추천 이유의 정도 표현을 코드가 정하는 버전(PR #39) 배포: `pg_dump` 백업(302MB, 끝까지 읽히는지 확인) → 일회용 k3d에서 새 이미지 확인 → `deploy.sh sha-904d14b --set monitoring.gpuNode.enabled=false` | revision 14 deployed, 외부 `/maintenance`·`/chat`·`/inspect`·`/grafana/`·게임 200, 인증 없는 승인·거절·완료·생성 401, 비정상 파드 0. 배포 전 새 프롬프트로 Gemini를 4회 호출(저장 안 함): 4회 모두 규칙 통과. 배포 중이던 12:05 예약 실행에서 첫 실제 추천(EQ-003, 6시간 경보 5건)이 생겼고 Discord 알림 발송 성공이 기록됨. 이 추천의 이유는 이전 버전이 써서 사이클타임 +21%, 불량률 +42%를 "차이는 크지 않지만"이라고 표현. 새 방식으로 쓴 실제 추천과 만료 12시간 전 알림은 아직 확인하지 못함 |
| 2026-12-30 | **Oracle Cloud** 서버, 차트 0.17.0 → 0.18.0 | 게임 현장 모드·3분 출동·공장 짓기(PR #42~#44)와 만료 알림 시각 수정(PR #41) 배포: `pg_dump` 백업(330MB, 끝까지 읽히는지 확인) → `deploy.sh sha-4c1ee27 --set monitoring.gpuNode.enabled=false` (일회용 k3d 확인은 하지 않음) | revision 15 deployed, `field_incident` 테이블 생성, 기존 테이블 14개의 행 수는 배포 전보다 줄지 않음(시뮬레이터가 쓰는 테이블만 늘어남), 외부 `/maintenance`·`/chat`·`/inspect`·`/grafana/`·게임 `/`·`/build`·`/league` 200, 인증 없는 `POST /field-incidents` 401, 비정상 파드 0. 게임에서 이력 조회가 DB까지 닿는 것(`saved: true`)은 확인했고, 실제 저장(12-31 12:12)과 만료 12시간 전 알림(12-31 11:05)은 다음 날 확인 |
| 2026-12-31 | **Oracle Cloud** 서버, 차트 0.18.0 → 0.19.0 | 3분 출동 순위표(PR #46) 배포: `pg_dump` 백업(321MB, 끝까지 읽히는지 확인) → `deploy.sh sha-c87f918 --set monitoring.gpuNode.enabled=false` | revision 16 deployed, `rush_score` 테이블 생성, 행 수가 줄어든 테이블 없음, 외부 `/maintenance`·`/chat`·`/inspect`·`/grafana/`·게임 `/`·`/build`·`/league` 200, 인증 없는 `POST /rush-scores` 401, 비정상 파드 0. **배포 뒤 옛 화면이 남음**: Cloudflare가 게임 화면 파일의 `no-cache`를 `max-age=14400`으로 바꿔 브라우저가 최대 4시간 옛 JS를 쓸 수 있었음 → revision 17에서 수정 |
| 2026-12-31 | **Oracle Cloud** 서버, 차트 0.19.0 그대로 | 화면 파일 주소에 내용 해시 버전(PR #47) 배포: `pg_dump` 백업(320MB) → `deploy.sh sha-adbbddd --set monitoring.gpuNode.enabled=false` | revision 17 deployed, Cloudflare를 거친 `/static/v-<해시>/` 파일 200이고 대표 파일 4개의 내용이 저장소와 같음, 옛 버전 주소는 `no-store`, 외부 주소 7곳 200, 행 수가 줄어든 테이블 없음, 비정상 파드 0. 서버에서 실제 순위 등록은 아직 확인하지 못함(`rush_score` 0건) |

**아직 확인하지 못한 것**

- CronJob이 정해진 시각에 자동 실행되는지, API가 실패할 때 Job이 실패로 처리되는지
- 서버에서 `POST /query` rateLimit이 방문자 IP(`Cf-Connecting-Ip`) 단위로 동작하는지 (확인하려면 하루 질문 한도를 소모해 미확인)
- 서버에서 제공자 오류 503이 Cloudflare를 거쳐 그대로 전달되는지 (일부러 일으킬 방법이 없어 미확인)

## 발견한 문제

| 문제 | 원인 | 조치 |
|---|---|---|
| 차트 0.3.0에서 api 파드 3회 재시작 | api가 시작할 때 DB 파드가 아직 준비 전 | DB 대기 initContainer 추가 → 재시작 0회 |
| 서버가 이미지를 받을 곳이 없음 | 차트 기본값이 로컬 이미지(`mini-mes-api:latest`) | CI가 GHCR에 올리고, 서버용 values에서 GHCR 이미지 지정 |
| 서버(ARM)에서 amd64 이미지 실행 불가 | Oracle 상시 무료 VM은 ARM(A1) | buildx + QEMU로 amd64/arm64 멀티아키텍처 빌드 |
| VM 생성 후에도 INPUT·FORWARD REJECT 규칙이 남아 있음 (10-02) | cloud-init이 rules.v4에서 REJECT를 지우고 `netfilter-persistent reload`를 했지만, 이 이미지는 `IPTABLES_RESTORE_NOFLUSH=yes`라 이미 적용된 규칙이 지워지지 않음 (파일만 수정 → 재부팅 후에야 반영) | 실행 중 규칙은 `iptables -D`로 직접 삭제(파드 DNS·외부 연결 확인), cloud-init 템플릿도 `iptables -D`로 수정 (기존 VM은 metadata `ignore_changes`라 plan 변경 없음) |
| VM 생성 실패 `500-InternalError, Out of host capacity` | 오사카 리전 무료 ARM 재고 부족 (오사카는 가용 영역 1개) | 5분 간격 재시도 스크립트, 사양을 1 OCPU / 6GB로 낮춰 시도 |
| 웹훅 URL이 없으면 Grafana가 시작하지 못함 | Discord 수신처는 URL 필수 (`could not find webhook url property`) | 연결되지 않는 예약 도메인(`.invalid`)을 기본값으로, 실제 URL은 뒤에 붙는 Secret이 덮어씀 (`envFrom`은 뒤의 값 우선) |
| 서버에 데이터 공급원이 없음 (배포 전 발견) | 로컬에서는 시뮬레이터를 직접 실행. 서버에 그대로 배포하면 방문자의 질문에 "데이터 없음"만 나옴 | 차트에 시뮬레이터 Deployment 추가, 서버 values에서 켬 |
| 운영 DB에 새 테이블을 추가하면 적재 upsert가 실패할 뻔함 (10-13, 배포 전 발견) | 서버 DB는 `schema.sql`이 다시 실행되지 않아 새 api 파드의 `create_all`이 ORM 모델대로 테이블을 만드는데, 모델에 UNIQUE(upsert 기준)와 `is_serial_conflict` 기본값이 없었음 | 모델에 schema.sql과 같은 제약·인덱스·기본값을 넣고, 빈 DB에서 `create_all` → 적재 → `--if-empty` → 재적재 순서로 재현해 확인 |
| 서버 배포 때 적재 훅 Job 실패 `relation "machining_quality_record" does not exist` (10-13, 서버) | 태그가 `latest` 그대로라 Deployment 스펙이 바뀌지 않아 `helm upgrade`가 api 파드를 바꾸지 않음 → 테이블을 만드는 `create_all`이 돌지 않은 채 훅이 실행 (k3d는 새로 설치라 드러나지 않음) | 고정 태그(`sha-2635410`)로 재배포해 api 파드가 먼저 바뀌게 함. 적재 스크립트가 같은 ORM 정의로 테이블이 없으면 직접 만들도록 수정 (테이블을 지운 DB에서 `--if-empty` 적재·재실행 확인) |
| 새 api 이미지 없이 배포하면 적재 Job 실패 (10-13, k3d) | 서버 values는 GHCR `latest`를 쓰므로, 스크립트가 들어간 이미지가 올라가기 전에 배포하면 `load_machining_quality.py` 없음 | main 푸시 → CI의 GHCR 푸시 완료 뒤 배포 |
| 파드가 바뀔 때마다 RAG 문서를 전부 지우고 다시 적재 (12-04, k3d) | ConfigMap 볼륨은 실제 파일을 `..<타임스탬프>/` 숨은 폴더에 두고 `action/` 등을 심볼릭 링크로 거는데, Python 3.12 `rglob`은 링크 폴더를 따라가지 않아 숨은 폴더 경로(파드마다 다름)가 문서 경로로 저장됨 | `os.walk(followlinks=True)`로 숨은 폴더를 건너뛰고 링크 이름 기준 경로 사용 (같은 구조를 만든 테스트 추가, k3d에서 재시작 후 "그대로 28" 확인) |
| Grafana 기본 비밀번호로 로그인되는 것처럼 보임 | 익명 Viewer 접근이 켜져 있어 비밀번호가 틀려도 조회 API가 200 | 관리자 API(`/api/admin/settings`)로 다시 확인 → 기본 비밀번호는 401, 설정한 비밀번호만 200 |

## 한계와 다음 단계

- **스키마 마이그레이션 도구가 없습니다.** DB 초기화 스크립트는 최초 1회만 실행되므로, 서버에 한 번 배포한 뒤 테이블이 추가되면 `schema.sql`을 직접 적용해야 합니다 (현재 스키마는 모두 `IF NOT EXISTS`라 다시 적용해도 안전).
- **DB 이미지 교체 (12-04, 12-08 서버 적용 — 아래 순서 그대로).** 차트 0.12.0부터 DB 이미지가 `pgvector/pgvector:0.8.7-pg16-trixie`입니다. 같은 PVC로 파드가 다시 만들어지므로(Recreate) 데이터는 그대로지만, 서버 순서는 ① 현재 DB의 버전·OS 확인(`kubectl exec deploy/<release>-db -- sh -c 'postgres --version; cat /etc/debian_version'` — 16.x·trixie(13.x)면 그대로 교체 가능. OS가 bookworm(12.x)이면 glibc가 바뀌어 문자열 인덱스를 `REINDEX`해야 함) ② `pg_dump` 백업 ③ 배포 ④ `kubectl exec -i deploy/<release>-db -- psql -U mes_user -d mini_mes < db/schema.sql`로 RAG 테이블 생성 ⑤ (차트 0.13.0, 서버 values `rag.enabled`) 로컬에서 `python tools/download_rag_model.py --int8` 후 `kubectl cp models/rag/multilingual-e5-small-int8 <api 파드>:/rag-models/multilingual-e5-small-int8 -c api` → `kubectl exec deploy/<release>-api -- python load_rag_corpus.py`. ③의 훅 Job은 테이블이 없어 건너뛰므로 ⑤에서 처음 적재됩니다. 로컬 compose(3.2GB 볼륨)는 12-04 같은 방식으로 교체해 행 수·판정 흐름이 그대로인 것을 확인했습니다.
- 알림 메시지의 Grafana 링크는 외부 공개를 켜면 `https://<host>/grafana/`, 끄면 `http://localhost:3000`(기본값)을 가리킵니다.
- 자연어 질의 하루 상한은 api 프로세스 메모리에서 셉니다 (replica 1 기준, 재시작하면 0부터). 그 이상은 Gemini 무료 한도 자체가 막습니다.
- 노드 1대라 VM이 멈추면 서비스도 멈춥니다. PVC는 K3s 기본 local-path(노드 디스크)입니다.
- VM은 1 OCPU / 6GB(무료 한도의 절반)로 만들었습니다. 파드 7개 기준 메모리 약 1.6GB, CPU는 시작 직후 외에는 10% 안팎입니다 (10-02).
- 다음: 위 미확인 항목 검증 → 자동 배포(pull 기반) 검토.
