"""HTTP 메트릭 라벨이 정해진 값으로만 남는지 확인한다 (봇이 없는 주소를 두드려도 시계열이 늘지 않아야 한다)"""
import pytest
from prometheus_client import REGISTRY


def _count(method, path, status):
    return REGISTRY.get_sample_value(
        "mes_http_requests_total", {"method": method, "path": path, "status_code": str(status)}
    ) or 0


@pytest.mark.parametrize("method, url, label_method, label_path, status", [
    ("GET", "/health", "GET", "/health", 200),
    ("GET", "/equipment/NO-SUCH", "GET", "/equipment/{equipment_id}", 404),
    ("GET", "/docs", "GET", "/docs", 200),
    ("GET", "/static/chat.html", "GET", "/static", 200),
    ("GET", "/static/no-such.js", "GET", "/static", 404),
    ("GET", "/public/build/4239.js", "GET", "unmatched", 404),
    ("GET", "/health/", "GET", "unmatched", 307),
    ("FOO", "/wp-login.php", "OTHER", "unmatched", 404),
    ("FOO", "/health", "OTHER", "/health", 405),
])
def test_http_labels(client, method, url, label_method, label_path, status):
    before = _count(label_method, label_path, status)
    res = client.request(method, url, follow_redirects=False)
    assert res.status_code == status
    assert _count(label_method, label_path, status) == before + 1


def test_unknown_urls_do_not_add_series(client):
    def series():
        return {
            tuple(sorted(s.labels.items()))
            for m in REGISTRY.collect() if m.name.startswith("mes_http_")
            for s in m.samples
        }

    client.get("/scan-first.php")
    before = series()
    for i in range(20):
        client.get(f"/scan-{i}.php")
    assert series() == before
