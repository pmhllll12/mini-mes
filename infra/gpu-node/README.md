# 학습 GPU 노드 (집 PC) — GPU exporter

비전검사 모델을 학습하는 집 PC(Windows 11 + WSL2 Ubuntu, RTX 3050 6GB)의 GPU 상태를
OCI K3s 서버의 mini-mes Prometheus/Grafana에서 원격으로 보기 위한 구성입니다.
(이전 개인 레포 `gpu-fleet-ops`의 GPU 대시보드·알림을 이 레포로 합침)

```
집 PC (WSL2 Docker)                          Cloudflare                     OCI K3s (mini-mes)
 nvidia_gpu_exporter ─ 127.0.0.1:9835 ←── cloudflared ⇐ tunnel ═ edge ← https + 서비스 토큰 ── Prometheus (job gpu-node)
 (nvidia-smi)                         (Windows 서비스,  (Access: 토큰 없으면 차단)              └→ Grafana "학습 GPU" row → Discord 알림
                                       나가는 연결만)
```

- 집 PC는 인바운드 포트를 열지 않습니다. 이미 Windows 서비스로 돌고 있는 cloudflared가 Cloudflare로 나가는 연결만 만듭니다.
- exporter는 WSL 안에서 `127.0.0.1:9835`에만 바인딩합니다. WSL2 localhost 전달로 Windows의 `localhost:9835`가 이 포트에 닿고, 공유기 LAN의 다른 기기는 닿지 않습니다.
- 서버 쪽 설정(수집 대상·인증 Secret)은 `charts/mini-mes/values.yaml`의 `monitoring.gpuNode`, 켜는 곳은 `infra/k3s/values-oci.yaml`입니다.

## 보안: Cloudflare Access 서비스 토큰을 쓰는 이유

GPU 메트릭 자체는 민감하지 않지만, 공개 호스트명으로 열면 누구나 집 PC까지 요청을 보낼 수 있고
GPU 이름·드라이버 버전·사용 패턴(언제 학습하는지)이 드러납니다. 그래서 공개하지 않고, Prometheus만 읽을 수 있게 합니다.

| | Cloudflare Access 서비스 토큰 (선택) | exporter basic auth |
|---|---|---|
| 차단 위치 | **Cloudflare 엣지** — 토큰 없는 요청은 터널에 들어오지도 않음 | 집 PC의 exporter — 모든 요청이 터널을 타고 집 PC까지 옴 |
| exporter 변경 | 없음 | `--web.config.file` + bcrypt 해시 파일 마운트 |
| 비밀값 교체·폐기 | Zero Trust 대시보드에서 토큰 재발급·폐기, 만료일 지정 | 해시 파일 수정 후 컨테이너 재시작 + 서버 Secret 교체 |
| 접근 기록 | Access 로그에 허용·거부 기록 | 없음 |
| Prometheus 설정 | `http_headers`로 `CF-Access-Client-Id`·`CF-Access-Client-Secret` 두 헤더 (Prometheus v2.55.1에서 promtool로 확인) | `basic_auth` |

- 헤더는 Cloudflare 엣지까지 HTTPS로만 전달되므로 중간에 노출되지 않습니다.
- 토큰 값은 저장소·values에 넣지 않고 서버의 Kubernetes Secret에만 둡니다. Prometheus는 파일로 마운트된 Secret을 읽습니다(`http_headers.<헤더>.files`).
- Cloudflare를 쓰지 않는 환경(직접 공개 등)을 위해 차트는 `basic_auth`도 지원합니다 (`monitoring.gpuNode.auth.type: basicAuth`). 이 경우 exporter에 웹 설정 파일을 따로 붙여야 합니다.
- 한계: Access 애플리케이션 정책을 잘못 만들면(예: Bypass/Everyone) 그대로 공개됩니다. 아래 "확인"의 토큰 없는 요청 차단 확인을 설정 직후 꼭 합니다.

## 준비 (한 번만)

1. **NVIDIA Container Toolkit** (WSL Ubuntu 안). 없으면 컨테이너가 GPU를 보지 못합니다 (트러블슈팅 1).
   ```bash
   # https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html 의 apt 저장소 등록 후
   sudo apt-get install -y nvidia-container-toolkit
   sudo nvidia-ctk runtime configure --runtime=docker
   sudo systemctl restart docker
   docker run --rm --gpus all ubuntu nvidia-smi     # GPU가 보이면 성공
   ```
2. WSL이 유휴 시 꺼지지 않게 `%USERPROFILE%\.wslconfig`에 `instanceIdleTimeout=-1`, `vmIdleTimeout=-1` (이 PC는 설정됨). Windows 재부팅 후에는 WSL을 한 번 시작해야 컨테이너가 다시 뜹니다.

## 실행

```bash
# WSL Ubuntu, 레포 루트에서
docker compose -f infra/gpu-node/docker-compose.yaml up -d
curl -s localhost:9835/metrics | grep -E '^nvidia_smi_(temperature_gpu|power_draw_watts)'
```

Windows PowerShell에서 `curl.exe -s http://localhost:9835/metrics`가 같은 값을 돌려주면 cloudflared가 닿을 수 있는 상태입니다.

## Cloudflare 설정

### 1) 터널에 호스트명 추가

이미 돌고 있는 터널(Windows 서비스)에 `gpu-exporter.pmhllll12.cloud → http://localhost:9835`를 추가합니다.

- **대시보드에서 관리하는 터널**(서비스를 `cloudflared service install <토큰>`으로 설치한 경우): Zero Trust → Networks → Tunnels → 해당 터널 → Public Hostname 추가
  (Subdomain `gpu-exporter`, Domain `pmhllll12.cloud`, Service `HTTP` / `localhost:9835`). DNS CNAME은 자동으로 생깁니다.
- **설정 파일로 관리하는 터널**: 서비스가 읽는 `config.yml`의 `ingress:`에서 마지막 `http_status:404` 규칙 **앞에** 추가하고 서비스 재시작
  ```yaml
    - hostname: gpu-exporter.pmhllll12.cloud
      service: http://localhost:9835
  ```
  ```powershell
  cloudflared tunnel route dns <터널 이름> gpu-exporter.pmhllll12.cloud
  Restart-Service cloudflared
  ```

### 2) Access로 보호

1. Zero Trust → Access → Service Auth → **Service Tokens** → 토큰 생성 (이름 예: `mini-mes-prometheus`, 만료 1년).
   Client ID·Secret은 이때 한 번만 보이므로 바로 서버 Secret으로 옮깁니다 (파일·채팅에 남기지 않기).
2. Access → Applications → **Self-hosted** 추가: 도메인 `gpu-exporter.pmhllll12.cloud`.
3. 정책: Action **Service Auth**, Include → Service Token → 위 토큰. (Allow/Bypass 정책은 만들지 않음)

### 3) 서버 Secret

```bash
kubectl create secret generic mini-mes-gpu-node \
  --from-literal=client-id='<Client ID>' --from-literal=client-secret='<Client Secret>'
```
(키 이름·Secret 이름은 `charts/mini-mes/values.yaml`의 `monitoring.gpuNode.auth` 참고)

## 확인

```bash
# 토큰 없이 → 차단 (Access 로그인 페이지로 302 또는 403). 200이 나오면 Access 설정을 다시 확인
curl -s -o /dev/null -w '%{http_code}\n' https://gpu-exporter.pmhllll12.cloud/metrics

# 토큰과 함께 → 200 + nvidia_smi_* 메트릭
curl -s -H "CF-Access-Client-Id: $ID" -H "CF-Access-Client-Secret: $SECRET" \
  https://gpu-exporter.pmhllll12.cloud/metrics | grep nvidia_smi_temperature_gpu
```

서버 Prometheus에서는 `up{job="gpu-node"}`가 1이면 수집 중입니다 (`kubectl port-forward svc/mini-mes-prometheus 19090:9090` → Status → Targets).

## 트러블슈팅

`docs/infra.md` "학습 GPU 원격 모니터링" 절에 정리했습니다 (NVIDIA Container Toolkit, WSL 디스크 용량, 3000번 포트 충돌).
