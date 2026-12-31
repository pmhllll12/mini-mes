"""
AI 공장장 게임 실시간 서버 - 웹 화면 + MCP(Streamable HTTP) + 서버 시계

- GET  /            사람이 직접 하는 3D 게임 (web/play.html)
- POST /api/play            스테이지(시드) → 새 판, GET /api/play/{id} 이어하기, POST /api/play/{id} 하루 결정
- GET  /api/play/{id}/field 현장 모드 상태 (?inspect=설비ID면 센서값도), POST는 조치 {incident_id, action}
- POST /api/play/{id}/rush  3분 출동 시작. 그 뒤로는 위의 field에 ?rush=1을 붙인다
- GET  /api/play/{id}/rush/board 순위 (?period=week|all), POST는 끝난 출동을 이름으로 등록 {name}하고 순위를 돌려준다
- GET  /api/play/{id}/field/history 최근 조치 이력과 평균 조치 시간(MTTR)
- GET  /build 공장 짓기 화면, POST /api/build 새 공장 {layout, progress}, GET·POST /api/build/{id} 상태와 놓기·철거 {ops}, 고장 조치 {fix}, 정비 {care} (build.py)
- GET  /league      AI 리그 실시간 화면 (순위표, 공장 그림, 참가 신청)
- GET  /api/live    화면이 몇 초마다 읽는 현황 JSON (토큰 없음)
- POST /api/join    이름 → 토큰 발급 (IP당 10분에 3번)
- POST /mcp         AI가 접속하는 MCP. 토큰은 Authorization: Bearer <토큰> 또는 주소의 ?token=<토큰>
- 서버 시계가 DAY_SECONDS마다 모든 공장을 하루씩 넘긴다 (live.League)

환경 변수: FACTORY_SEED(1), DAY_SECONDS(120), STATE_FILE(logs/live/state.json), LOG_DIR(logs/live, 끝난 판 기록), PUBLIC_URL(화면의 접속 안내용), MES_PUBLIC_URL(첫 화면의 mini-mes 링크, 비우면 숨김),
          MES_API_URL(현장 모드 조치 이력과 3분 출동 순위를 저장할 mini-mes API 주소, 비우면 저장하지 않음),
          ALLOWED_HOSTS(쉼표, 비우면 localhost만 — DNS 리바인딩 방지), MAX_PLAYERS(50), HOST(127.0.0.1), PORT(8090)
실행: python factory-game/live_server.py   (pip install -r factory-game/requirements-mcp.txt)
"""
import contextlib
import hashlib
import html
import json
import logging
import os
import sys
import time
from collections import defaultdict, deque
from functools import lru_cache
from pathlib import Path
from typing import Optional

import anyio
import mcp.types as types
import uvicorn
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPASGIApp, StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.routing import Route

import mcp_server
from build import BuildGames
from field import describe
from field_store import FieldStore, StoreError
from live import League
from rush import RULES_VERSION
from session import GameError
from solo import SoloGames

HERE = Path(__file__).parent
WEB = HERE / "web"
STATIC = {                                 # /static/으로 내보내는 파일은 여기 적은 것뿐이다
    "scene.js": "text/javascript", "play.js": "text/javascript", "world.js": "text/javascript",
    "player.js": "text/javascript", "field.js": "text/javascript", "sound.js": "text/javascript", "play.css": "text/css", "vendor/three.module.min.js": "text/javascript",
    "build.js": "text/javascript", "build3d.js": "text/javascript", "build.css": "text/css",
    "vendor/jua-korean.woff2": "font/woff2", "vendor/jua-latin.woff2": "font/woff2",
}
HISTORY_ITEMS = BOARD_ITEMS = 10
RESEND_SECONDS = 5
MAX_BODY = 10_000                          # 결정 JSON 한 건의 최대 바이트
logger = logging.getLogger("factory-game-live")

INSTRUCTIONS = (
    "AI 공장장 게임 실시간 리그입니다. 설비 3대인 가상 공장을 맡아 30일 동안 이익을 최대로 만드세요. "
    "서버 시계가 정해진 간격(seconds_to_next_day)마다 모든 공장을 하루씩 넘기고, 그때까지 결정을 보내지 않으면 그날은 쉽니다. "
    "루프: get_status로 오늘 상황을 보고 → decide_day로 결정을 보내고 → wait_for_next_day로 다음 날을 기다림 → 30일째까지 반복. "
    "결정이 거부되면 이유를 읽고 고쳐 다시 보내세요(시계가 넘어가기 전까지는 몇 번이든 바꿀 수 있음). "
    "다른 참가자와 같은 주문·돌발 상황을 만나며, 순위는 끝낸 판의 이익입니다(get_leaderboard). 금액은 원, 가상 값입니다. "
    "note에 결정 이유를 한두 문장으로 남기면 웹 화면에 보입니다."
)

_EMPTY = {"type": "object", "properties": {}, "additionalProperties": False}
_RO = types.ToolAnnotations(read_only_hint=True)
_BY_NAME = {t.name: t for t in mcp_server.TOOLS}

TOOLS = [
    types.Tool(name="get_status", description="내 공장의 오늘 상황(today), 어제 결과, 다음 날까지 남은 초, 결정을 냈는지를 봅니다.",
               input_schema=_EMPTY, annotations=_RO),
    types.Tool(name="decide_day", description="오늘의 결정을 냅니다. 바로 진행되지 않고, 서버 시계가 넘어갈 때 적용됩니다. 그 전에 다시 내면 마지막 것으로 바뀝니다.",
               input_schema=_BY_NAME["decide_day"].input_schema, annotations=_BY_NAME["decide_day"].annotations),
    types.Tool(name="wait_for_next_day", description="서버 시계가 다음 날로 넘어갈 때까지 기다렸다가, 어제 결과와 새 오늘 상황을 돌려줍니다.",
               input_schema=_EMPTY, annotations=_RO),
    types.Tool(name="get_rules", description="비용·용량 같은 공개 규칙 (고장·마모 공식은 비공개).", input_schema=_EMPTY, annotations=_RO),
    types.Tool(name="get_history", description="내 공장의 지난 며칠 결정과 결과.",
               input_schema=_BY_NAME["get_history"].input_schema, annotations=_RO),
    types.Tool(name="get_leaderboard", description="순위표 (끝낸 판의 최고 이익, 규칙 전략 점수 포함).", input_schema=_EMPTY, annotations=_RO),
    types.Tool(name="new_game", description="내 공장을 1일차부터 다시 시작합니다 (진행 중인 판은 버림, 최고 기록은 남음).",
               input_schema=_EMPTY, annotations=types.ToolAnnotations(destructive_hint=True)),
]


class Live:
    """리그 + 시계 + 다음 날 알림"""

    def __init__(self, league: League):
        self.league = league
        self.day_event = anyio.Event()

    async def clock(self) -> None:
        while True:
            await anyio.sleep(self.league.seconds_left())
            if self.league.seconds_left() > 0:
                continue
            self.league.tick()
            self.day_event.set()
            self.day_event = anyio.Event()

    async def wait_next_day(self) -> None:
        with anyio.move_on_after(self.league.day_seconds + 5):
            await self.day_event.wait()


def token_from(request: Optional[Request]) -> Optional[str]:
    if request is None:
        return None
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.query_params.get("token")


def create_mcp(live: Live) -> Server:
    lg = live.league

    async def on_list_tools(ctx, params) -> types.ListToolsResult:
        return types.ListToolsResult(tools=TOOLS)

    async def on_call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
        name, args = params.name, params.arguments or {}
        try:
            p = lg.player(token_from(getattr(ctx, "request", None)))
            if name == "get_status":
                result = lg.status(p)
            elif name == "decide_day":
                result = lg.submit(p, args)
            elif name == "wait_for_next_day":
                await live.wait_next_day()
                result = lg.status(p)
            elif name == "get_rules":
                result = p.game.rules()
            elif name == "get_history":
                result = lg.history(p, **args)
            elif name == "get_leaderboard":
                result = {"leaderboard": lg.leaderboard()}
            elif name == "new_game":
                result = lg.restart(p)
            else:
                return mcp_server._error(f"없는 도구입니다: {name}")
        except GameError as e:
            return mcp_server._error(str(e))
        except TypeError:
            return mcp_server._error(f"{name}에 알 수 없는 인자가 있습니다: {', '.join(sorted(args))}")
        except Exception:
            logger.exception("도구 실행 실패: %s", name)
            return mcp_server._error(f"도구 {name} 실행 중 서버 오류가 발생했습니다.")
        return types.CallToolResult(content=[types.TextContent(text=json.dumps(result, ensure_ascii=False))],
                                    structured_content=result)

    return Server("factory-game-live", version="0.1.0", instructions=INSTRUCTIONS,
                  on_list_tools=on_list_tools, on_call_tool=on_call_tool)


class JoinLimit:
    """IP당 window초에 n번까지만 토큰 발급"""

    def __init__(self, n: int = 3, window: float = 600, clock=time.monotonic):
        self.n, self.window, self.clock, self.seen = n, window, clock, defaultdict(deque)

    def allow(self, ip: str) -> bool:
        now, q = self.clock(), self.seen[ip]
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.n:
            return False
        q.append(now)
        return True


def client_ip(request: Request) -> str:
    # Cloudflare Tunnel 뒤에서는 원래 접속 IP가 이 헤더로 온다
    return request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "?")


@lru_cache(maxsize=1)
def _static_hash(stats: tuple) -> str:
    digest = hashlib.sha256()
    for name in sorted(STATIC):
        digest.update(name.encode() + (WEB / name).read_bytes())
    return "v-" + digest.hexdigest()[:12]


def static_version() -> str:
    """화면 파일 내용으로 만든 버전. 켜 둔 채 파일을 고쳐도 바뀐다.
    Cloudflare가 no-cache를 4시간 보관으로 바꿔 배포 뒤에도 옛 화면이 남으므로, 내용이 바뀌면 주소도 바뀌게 한다"""
    return _static_hash(tuple((n, (WEB / n).stat().st_mtime_ns, (WEB / n).stat().st_size) for n in STATIC))


def with_version(page: str) -> str:
    """/static/play.js → /static/v-<해시>/play.js. JS끼리는 상대 경로로 부르므로 같은 버전을 따라간다.
    글꼴은 CSS가 버전 없는 주소로 부르고 바뀌지 않으므로 그대로 둔다"""
    return page.replace('"/static/', f'"/static/{static_version()}/').replace(f'/static/{static_version()}/vendor/', "/static/vendor/")


def mes_link(url: str) -> str:
    """mini-mes로 가는 링크. 주소가 없으면(혼자 실행할 때) 빈 문자열이라 보이지 않는다"""
    url = url.strip()
    return f'<a href="{html.escape(url)}">공장 관리 시스템(MES) 보기</a>' if url.startswith(("https://", "http://")) else ""


def create_app(league: League, public_url: str = "", allowed_hosts: Optional[list] = None,
               run_clock: bool = True, mes_url: str = "", store: Optional[FieldStore] = None) -> Starlette:
    live, limit = Live(league), JoinLimit()
    store = store or FieldStore()
    solo, solo_limit, score_limit = SoloGames(store=store), JoinLimit(n=30), JoinLimit(n=20)
    build, build_limit = BuildGames(), JoinLimit(n=30)
    if allowed_hosts:
        security = TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=allowed_hosts,
                                             allowed_origins=[f"https://{h}" for h in allowed_hosts])
    else:
        security = TransportSecuritySettings(enable_dns_rebinding_protection=True,
                                             allowed_hosts=["127.0.0.1:*", "localhost:*", "testserver"],
                                             allowed_origins=["http://127.0.0.1:*", "http://localhost:*"])
    manager = StreamableHTTPSessionManager(app=create_mcp(live), security_settings=security, max_sessions=200)

    async def page(request: Request) -> Response:
        name = {"/league": "live.html", "/build": "build.html"}.get(request.url.path, "play.html")
        text = (WEB / name).read_text(encoding="utf-8").replace("__MES_LINK__", mes_link(mes_url))
        return HTMLResponse(with_version(text), headers={"Cache-Control": "no-cache"})

    async def static(request: Request) -> Response:
        name, version = request.path_params["name"], None
        if name.startswith("v-"):
            version, _, name = name.partition("/")
        if name not in STATIC:
            return Response(status_code=404)
        if version is not None:                 # 배포 전에 열어 둔 화면이 옛 주소로 부르면 새 파일을 주되 보관하지 않게 한다
            cache = "public, max-age=604800" if version == static_version() else "no-store"
        else:
            cache = "public, max-age=604800" if name.startswith("vendor/") else "no-cache"
        return FileResponse(WEB / name, media_type=STATIC[name], headers={"Cache-Control": cache})

    async def read_json(request: Request) -> dict:
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY:
                raise GameError("보낸 내용이 너무 큽니다")
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            data = None
        if not isinstance(data, dict):
            raise GameError("JSON 객체로 보내 주세요")
        return data

    async def play_new(request: Request) -> Response:
        if not solo_limit.allow(client_ip(request)):
            return JSONResponse({"error": "새 판을 너무 자주 시작했습니다. 잠시 뒤 다시 해 주세요."}, status_code=429)
        try:
            return JSONResponse(solo.new((await read_json(request)).get("stage")))
        except GameError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    async def play_game(request: Request) -> Response:
        game_id = request.path_params["game_id"]
        try:
            if request.method == "POST":
                return JSONResponse(solo.decide(game_id, await read_json(request)))
            return JSONResponse(solo.state(game_id))
        except KeyError:
            return JSONResponse({"error": "저장된 판이 없습니다. 새로 시작해 주세요."}, status_code=404)
        except GameError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    async def build_new(request: Request) -> Response:
        if not build_limit.allow(client_ip(request)):
            return JSONResponse({"error": "새 공장을 너무 자주 열었습니다. 잠시 뒤 다시 해 주세요."}, status_code=429)
        try:
            body = await read_json(request)
            return JSONResponse(build.new(body.get("layout"), body.get("progress")))
        except GameError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    async def build_game(request: Request) -> Response:
        game_id = request.path_params["game_id"]
        try:
            if request.method == "POST":
                body = await read_json(request)
                what = next((k for k in ("fix", "care") if k in body), None)
                return JSONResponse(build.upkeep(game_id, what, body[what]) if what else build.apply(game_id, body.get("ops")))
            return JSONResponse(build.state(game_id), headers={"Cache-Control": "no-store"})
        except KeyError:
            return JSONResponse({"error": "공장을 다시 여는 중입니다."}, status_code=404)
        except GameError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    async def play_field(request: Request) -> Response:
        game_id, rush = request.path_params["game_id"], request.query_params.get("rush") == "1"
        try:
            if request.url.path.endswith("/rush"):
                return JSONResponse(solo.rush_start(game_id))
            if request.method == "POST":
                body = await read_json(request)
                return JSONResponse(solo.field_act(game_id, body.get("incident_id"), body.get("action"), rush))
            return JSONResponse(solo.field(game_id, request.query_params.get("inspect"), rush), headers={"Cache-Control": "no-store"})
        except KeyError:
            return JSONResponse({"error": "저장된 판이 없습니다. 새로 시작해 주세요."}, status_code=404)
        except GameError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    async def play_field_history(request: Request) -> Response:
        try:
            play_id, local = solo.field_records(request.path_params["game_id"])
        except KeyError:
            return JSONResponse({"error": "저장된 판이 없습니다. 새로 시작해 주세요."}, status_code=404)
        out = await anyio.to_thread.run_sync(store.history, play_id, HISTORY_ITEMS, local)
        return JSONResponse({**out, "items": [describe(i) for i in out["items"]]}, headers={"Cache-Control": "no-store"})

    async def rush_board(request: Request) -> Response:
        game_id, period = request.path_params["game_id"], request.query_params.get("period", "week")
        if period not in ("week", "all"):
            return JSONResponse({"error": "기간은 week나 all입니다"}, status_code=400)
        try:
            if request.method == "POST":
                record = solo.rush_record(game_id, (await read_json(request)).get("name"))
                if not score_limit.allow(client_ip(request)):
                    return JSONResponse({"error": "너무 자주 등록했습니다. 잠시 뒤 다시 해 주세요."}, status_code=429)
                await anyio.to_thread.run_sync(store.save_rush, record)
                rush_id = record["rush_id"]
            else:
                rush_id = solo.rush_id(game_id)
            out = await anyio.to_thread.run_sync(store.rush_board, RULES_VERSION, period, rush_id, BOARD_ITEMS)
            return JSONResponse(out, headers={"Cache-Control": "no-store"})
        except KeyError:
            return JSONResponse({"error": "저장된 판이 없습니다. 새로 시작해 주세요."}, status_code=404)
        except GameError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        except StoreError:
            return JSONResponse({"error": "순위표에 연결하지 못했습니다. 잠시 뒤 다시 해 주세요."}, status_code=503)

    async def resend() -> None:
        """조치 이력 저장. 화면을 기다리게 하지 않으려고 따로 보내고, 실패하면 간격을 두고 다시 보낸다"""
        while True:
            await anyio.sleep(RESEND_SECONDS)
            if store.pending:
                await anyio.to_thread.run_sync(store.flush)

    async def api_live(request: Request) -> Response:
        return JSONResponse({**league.snapshot(), "mcp_url": (public_url or str(request.base_url).rstrip("/")) + "/mcp"})

    async def api_join(request: Request) -> Response:
        if not limit.allow(client_ip(request)):
            return JSONResponse({"error": "잠시 뒤 다시 시도해 주세요 (10분에 3번까지)"}, status_code=429)
        try:
            body = await request.json()
            token = league.join(body.get("name", "") if isinstance(body, dict) else "")
        except GameError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        except ValueError:
            return JSONResponse({"error": "JSON으로 보내 주세요"}, status_code=400)
        return JSONResponse({"token": token})

    @contextlib.asynccontextmanager
    async def lifespan(app):
        async with manager.run(), anyio.create_task_group() as tg:
            if run_clock:
                tg.start_soon(live.clock)
            tg.start_soon(resend)
            yield
            tg.cancel_scope.cancel()

    app = Starlette(routes=[
        Route("/", page), Route("/league", page), Route("/build", page), Route("/static/{name:path}", static),
        Route("/api/play", play_new, methods=["POST"]),
        Route("/api/play/{game_id}", play_game, methods=["GET", "POST"]),
        Route("/api/play/{game_id}/field", play_field, methods=["GET", "POST"]),
        Route("/api/play/{game_id}/rush", play_field, methods=["POST"]),
        Route("/api/play/{game_id}/rush/board", rush_board, methods=["GET", "POST"]),
        Route("/api/play/{game_id}/field/history", play_field_history),
        Route("/api/build", build_new, methods=["POST"]), Route("/api/build/{game_id}", build_game, methods=["GET", "POST"]),
        Route("/api/live", api_live), Route("/api/join", api_join, methods=["POST"]),
        Route("/mcp", StreamableHTTPASGIApp(manager)),
    ], lifespan=lifespan)
    app.state.live = live
    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    env = os.environ.get
    league = League(seed=int(env("FACTORY_SEED", "1")), day_seconds=float(env("DAY_SECONDS", "120")),
                    state_file=Path(env("STATE_FILE", str(HERE / "logs" / "live" / "state.json"))),
                    log_dir=Path(env("LOG_DIR", str(HERE / "logs" / "live"))), max_players=int(env("MAX_PLAYERS", "50")))
    hosts = [h.strip() for h in env("ALLOWED_HOSTS", "").split(",") if h.strip()]
    app = create_app(league, env("PUBLIC_URL", ""), hosts, mes_url=env("MES_PUBLIC_URL", ""),
                     store=FieldStore(env("MES_API_URL", "")))
    uvicorn.run(app, host=env("HOST", "127.0.0.1"), port=int(env("PORT", "8090")), log_level="info")


if __name__ == "__main__":
    main()
