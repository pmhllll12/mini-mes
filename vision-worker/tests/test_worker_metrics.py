"""워커 메트릭 갱신 (DB·ONNX 없이 실행)"""
import worker
from inspectors import Registry


def _pending(pt):
    return worker.PENDING.labels(pt)._value.get()


def test_pending_gauge_drops_to_zero_when_queue_drains(tmp_path):
    reg = Registry(tmp_path)
    worker.update_pending({"pt_a": 3, "pt_b": 1}, reg)
    assert _pending("pt_a") == 3 and _pending("pt_b") == 1
    worker.update_pending({"pt_b": 2}, reg)  # pt_a 대기 0건 → 쿼리 결과에서 빠짐
    assert _pending("pt_a") == 0 and _pending("pt_b") == 2
    worker.update_pending({}, reg)
    assert _pending("pt_a") == 0 and _pending("pt_b") == 0
