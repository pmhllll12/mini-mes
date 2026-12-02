"""
비전 학습 환경 점검 + 네이티브 모듈 미리 불러오기

Windows Smart App Control(켜짐, 2026-12-02 확인)이 처음 실행되는 .pyd/.dll을 평판 조회하는 동안
"애플리케이션 제어 정책에서 이 파일을 차단했습니다"(DLL load failed)로 한 번 막는 일이 있었다
(pandas, sqlalchemy - 다시 실행하면 통과). 새로 설치·업그레이드한 뒤 학습 전에 이 스크립트를 먼저 돌려
모듈마다 따로 재시도해 두면, 긴 학습이 끝난 뒤 MLflow 기록 단계에서 죽는 일을 막을 수 있다.

사용: .venv-vision/Scripts/python.exe vision/check_env.py
"""
import subprocess
import sys
import time

MODULES = ["numpy", "PIL", "torch", "torchvision", "scipy", "sklearn", "pandas", "cv2", "kornia", "timm",
           "lightning", "anomalib", "anomalib.models.image.patchcore.torch_model", "anomalib.metrics.aupro",
           "ultralytics", "sqlalchemy", "mlflow"]
RETRIES = 3


def _try_import(name: str) -> str:
    """새 프로세스에서 import (한 프로세스에서 실패한 DLL은 같은 프로세스에서 재시도해도 안 됨)"""
    r = subprocess.run([sys.executable, "-c", f"import {name}"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return "" if r.returncode == 0 else (r.stderr.strip().splitlines() or ["?"])[-1]


def main() -> int:
    failed = []
    for name in MODULES:
        err = ""
        for attempt in range(1, RETRIES + 1):
            err = _try_import(name)
            if not err:
                break
            time.sleep(2)
        status = "OK" if not err else f"실패: {err}"
        print(f"{name:<48} {status}" + (f" (재시도 {attempt - 1}회)" if not err and attempt > 1 else ""))
        if err:
            failed.append(name)

    import torch
    if torch.cuda.is_available():
        free, total = torch.cuda.mem_get_info()
        print(f"\nGPU: {torch.cuda.get_device_name(0)}, 사용 가능 {free / 2**30:.2f} / {total / 2**30:.2f} GiB, "
              f"torch {torch.__version__}")
    else:
        print(f"\n[경고] CUDA 사용 불가 (torch {torch.__version__}) - CPU 빌드로 바뀌었는지 확인 (vision/requirements.txt)")
    if failed:
        print(f"\n불러오지 못한 모듈: {failed}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
