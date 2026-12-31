"""실시간 서버를 실제 포트로 띄워 웹 API와 MCP(Streamable HTTP)를 확인한다. mcp가 없으면 건너뛴다."""
import re
import socket
import threading
import time

import pytest

pytest.importorskip("mcp")

import httpx2  # noqa: E402
import uvicorn  # noqa: E402
from mcp import ClientSession  # noqa: E402
from mcp.client.streamable_http import streamable_http_client  # noqa: E402

from live import League  # noqa: E402
import live_server  # noqa: E402
from live_server import JoinLimit, create_app, mes_link  # noqa: E402


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def server():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    league = League(seed=1, day_seconds=1.5)
    srv = uvicorn.Server(uvicorn.Config(create_app(league), host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", league
    srv.should_exit = True
    th.join(5)


def test_page_join_and_live(server):
    url, _ = server
    assert "AI 공장장 리그" in httpx2.get(url + "/league").text
    assert "function scene" in httpx2.get(url + "/static/scene.js").text
    bad = httpx2.post(url + "/api/join", json={"name": "x"})
    assert bad.status_code == 400 and "2~16자" in bad.json()["error"]
    token = httpx2.post(url + "/api/join", json={"name": "테스트 AI"}).json()["token"]
    live = httpx2.get(url + "/api/live").json()
    assert live["mcp_url"] == url + "/mcp"
    assert [f["name"] for f in live["factories"]] == ["테스트 AI"] and token not in str(live)


def test_mes_link_only_with_address():
    assert mes_link("") == "" and mes_link("javascript:alert(1)") == ""
    assert 'href="https://mes.example.com/"' in mes_link("https://mes.example.com/")


def test_solo_play_over_http(server):
    url, _ = server
    assert "__MES_LINK__" not in httpx2.get(url + "/").text
    assert "play.js" in httpx2.get(url + "/").text
    assert httpx2.get(url + "/static/vendor/three.module.min.js").status_code == 200
    page = httpx2.get(url + "/").text
    assert 'id="b-field"' in page
    # play.js가 import하는 파일은 모두 공개 목록(STATIC)에 있어야 한다. 하나라도 빠지면 게임 전체가 켜지지 않는다
    for name in ("play.js", "world.js", "player.js", "field.js"):
        source = httpx2.get(f"{url}/static/{name}")
        assert source.status_code == 200
        for other in re.findall(r"from '\./([^']+)'", source.text):
            assert httpx2.get(f"{url}/static/{other}").status_code == 200, other
    assert httpx2.get(url + "/static/live.html").status_code == 404
    assert httpx2.get(url + "/static/..%2Fengine.py").status_code == 404
    assert httpx2.post(url + "/api/play", json={"stage": 1001}).status_code == 400
    assert httpx2.post(url + "/api/play", content=b"[1]").status_code == 400
    game = httpx2.post(url + "/api/play", json={"stage": 3}).json()
    where = f"{url}/api/play/{game['id']}"
    bad = httpx2.post(where, json={"production": {"EQ-001": 999}})
    assert bad.status_code == 400 and "EQ-001" in bad.json()["error"]
    assert httpx2.post(where, content=b"x" * 20_000).status_code == 400
    ok = httpx2.post(where, json={"production": {"EQ-001": 50}}).json()
    assert ok["today"]["day"] == 2 and len(ok["rival_cash"]) == 1
    assert len(httpx2.get(where).json()["history"]) == 1
    seen = httpx2.get(where + "/field?inspect=EQ-001").json()
    assert set(seen["equipment"]) == {"EQ-001", "EQ-002", "EQ-003"} and len(seen["inspection"]["sensors"]) == 3
    assert httpx2.get(where + "/field?inspect=EQ-9").status_code == 400
    assert httpx2.post(where + "/field", json={"incident_id": 1, "action": "jam"}).status_code == 400
    assert httpx2.get(url + "/api/play/none/field").status_code == 404
    # 3분 출동: 시작하기 전에는 거절하고, 시작하면 현장 모드와 따로 움직인다
    assert httpx2.get(where + "/field?rush=1").status_code == 400
    assert httpx2.post(where + "/rush", json={}).json()["rush"]["score"] == 0
    assert httpx2.get(where + "/field?rush=1&inspect=EQ-001").json()["rush"]["left_sec"] > 170
    assert "rush" not in httpx2.get(where + "/field").json() and httpx2.post(url + "/api/play/none/rush", json={}).status_code == 404
    # 조치 이력: 저장소 주소가 없으면 이번 판의 이력만 보여 준다
    assert httpx2.get(where + "/field/history").json() == {"saved": False, "items": [], "all": None, "play": {"count": 0, "mttr_sec": None}}
    assert httpx2.get(url + "/api/play/none/field/history").status_code == 404
    assert httpx2.get(url + "/api/play/none").status_code == 404


@pytest.mark.anyio
async def test_mcp_plays_with_token(server):
    url, league = server
    token = league.join("MCP 플레이어")
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=30) as http, \
            streamable_http_client(url + "/mcp", http_client=http) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        names = {t.name for t in (await s.list_tools()).tools}
        assert {"get_status", "decide_day", "wait_for_next_day", "get_leaderboard"} <= names
        status = (await s.call_tool("get_status", {})).structured_content
        assert status["player"] == "MCP 플레이어" and status["today"]["day"] == 1
        ok = await s.call_tool("decide_day", {"production": {"EQ-001": 70}, "note": "테스트"})
        assert not ok.is_error and ok.structured_content["accepted"]
        after = (await s.call_tool("wait_for_next_day", {})).structured_content
        assert after["today"]["day"] == 2 and after["yesterday"]["produced"]["EQ-001"] > 0


@pytest.mark.anyio
async def test_mcp_without_token_is_refused(server):
    url, _ = server
    async with streamable_http_client(url + "/mcp") as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        res = await s.call_tool("get_status", {})
        assert res.is_error and "토큰" in res.content[0].text


def test_join_limit():
    t = [0.0]
    lim = JoinLimit(n=2, window=10, clock=lambda: t[0])
    assert lim.allow("a") and lim.allow("a") and not lim.allow("a") and lim.allow("b")
    t[0] = 11
    assert lim.allow("a")


@pytest.mark.anyio
async def test_token_in_url_works(server):
    url, league = server
    token = league.join("주소 토큰")
    async with streamable_http_client(f"{url}/mcp?token={token}") as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        res = await s.call_tool("get_status", {})
        assert not res.is_error and res.structured_content["player"] == "주소 토큰"


def test_build_mode(server):
    url, _ = server
    assert "공장 짓기" in httpx2.get(url + "/build").text
    assert all(httpx2.get(url + "/static/" + f).status_code == 200 for f in ("build.js", "build3d.js", "build.css"))
    belt = {"op": "place", "kind": "belt", "x": 1, "y": 1, "dir": 0}
    assert httpx2.post(url + "/api/build", json={"progress": {"level": 3}}).json()["level"] == 3
    assert httpx2.post(url + "/api/build", json={"progress": {"level": 99}}).status_code == 400
    worn = httpx2.post(url + "/api/build", json={"layout": [{"kind": "press", "x": 2, "y": 1, "dir": 0, "wear": 200}], "progress": {"level": 5}}).json()
    cared = httpx2.post(url + "/api/build/" + worn["id"], json={"care": {"x": 2, "y": 1}}).json()
    assert cared["result"]["message"] and any(u["kind"] == "press" and u["status"] == "care" and u["wear"] == 0 for u in cared["units"])
    full = [{"kind": "press", "x": x, "y": y, "dir": 0, "wear": 200} for x in range(1, 11) for y in range(8)]      # 가득 채운 공장도 다시 열린다
    assert httpx2.post(url + "/api/build", json={"layout": full, "progress": {"level": 5}}).status_code == 200
    assert httpx2.post(url + "/api/build/" + worn["id"], json={"fix": {"x": 2, "y": 1, "id": 1, "action": "jam"}}).status_code == 400
    made = httpx2.post(url + "/api/build", json={"layout": [belt]}).json()
    where = url + "/api/build/" + made["id"]
    assert made["rules"]["width"] == 12 and any(u["kind"] == "belt" for u in made["units"])
    assert httpx2.post(where, json={"ops": [{**belt, "x": 2}]}).status_code == 200
    assert len([u for u in httpx2.get(where).json()["units"] if u["kind"] == "belt"]) == 2
    assert httpx2.post(where, json={"ops": [{**belt, "x": 99}]}).status_code == 400
    assert httpx2.post(url + "/api/build", json={"layout": "x"}).status_code == 400
    assert httpx2.get(url + "/api/build/none").status_code == 404


def test_rush_board_errors(server):
    url, _ = server
    game = httpx2.post(url + "/api/play", json={"stage": 1}).json()["id"]
    path = f"{url}/api/play/{game}/rush/board"
    assert httpx2.get(path).status_code == 503                                      # 저장소 주소 없이 켠 서버
    assert httpx2.get(path + "?period=day").status_code == 400
    assert httpx2.get(url + "/api/play/none/rush/board").status_code == 404
    sent = httpx2.post(path, json={"name": "공장장", "score": 99999})
    assert sent.status_code == 400 and "기록이 없습니다" in sent.json()["error"]


def test_static_urls_change_with_the_files(server, monkeypatch, tmp_path):
    """앞단(Cloudflare)이 화면 파일을 오래 보관하므로, 내용이 바뀌면 주소가 바뀌어야 새 화면이 나온다"""
    url, _ = server
    version = live_server.static_version()
    for page in ("/", "/build", "/league"):
        links = re.findall(r'"(/static/[^"]+)"', httpx2.get(url + page).text)
        assert links and all(link.startswith((f"/static/{version}/", "/static/vendor/")) for link in links)
        for link in links:
            got = httpx2.get(url + link)
            assert got.status_code == 200 and got.headers["cache-control"] == "public, max-age=604800"
    for name in ("world.js", "vendor/three.module.min.js"):                          # JS가 상대 경로로 부르는 파일
        assert httpx2.get(f"{url}/static/{version}/{name}").status_code == 200
    old = httpx2.get(url + "/static/v-000000000000/play.js")
    assert old.status_code == 200 and old.headers["cache-control"] == "no-store"
    assert httpx2.get(url + "/static/play.js").headers["cache-control"] == "no-cache"
    assert httpx2.get(f"{url}/static/{version}/../live_server.py").status_code == 404
    assert httpx2.get(f"{url}/static/{version}/play.html").status_code == 404
    for name in live_server.STATIC:
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_bytes((live_server.WEB / name).read_bytes())
    monkeypatch.setattr(live_server, "WEB", tmp_path)
    assert live_server.static_version() == version                                   # 시각이 달라도 내용이 같으면 같은 버전
    (tmp_path / "field.js").write_text("// changed", encoding="utf-8")
    assert live_server.static_version() != version
