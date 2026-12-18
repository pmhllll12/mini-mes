"""
AI 공장장 게임 MCP 서버 - Claude Code·Claude Desktop 같은 외부 AI가 직접 공장을 운영한다

agents.py는 게임이 LLM을 부르지만, 이 서버를 쓰면 반대로 AI(MCP 클라이언트)가 게임 도구를 부른다.
- 게임 진행은 session.GameSession(표준 라이브러리만)에 있고, 이 파일은 MCP 도구로 감싸기만 한다
- 한 프로세스에 한 판. 전송은 stdio라 네트워크 포트를 열지 않는다 (웹 공개는 다음 단계)
- 규칙에 어긋난 결정은 isError로 이유를 돌려주고 게임 상태는 바꾸지 않아, AI가 고쳐서 다시 보낸다
- 끝난 판은 logs/<플레이어>-<시드>.json으로 저장해 replay.py 재생 화면에서 볼 수 있다
- 시드는 연습용(1~30)만 허용한다. 평가용 시드는 접속한 AI가 미리 볼 수 없다

실행 (가상환경: pip install -r factory-game/requirements-mcp.txt):
    python factory-game/mcp_server.py
Claude Code 등록 예시는 factory-game/README.md "MCP로 직접 플레이" 절 참고
"""
import json
import logging
import sys
from pathlib import Path
from typing import Any

import anyio
import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from session import DEV_SEEDS, GameError, GameSession

logger = logging.getLogger("factory-game-mcp")

SERVER_NAME = "factory-game"
SERVER_VERSION = "0.1.0"

INSTRUCTIONS = (
    "AI 공장장 게임입니다. 설비 3대(EQ-001~003)인 가상 공장을 30일 동안 운영해 이익을 최대로 만드세요. "
    "순서: new_game으로 시작 → today(오늘 아침 상황)와 rules(비용·용량)를 읽고 → decide_day로 하루 결정을 보냄 → "
    "결과와 다음 날 상황을 받아 30일째까지 반복. 매일 설비별 생산량, 정비할 설비, 검사 강도, 받을 새 주문, 자재 발주량을 정합니다. "
    "많이 돌릴수록 설비가 마모돼 고장(수리비, 이틀 정지)이 나기 쉽고, 실제 마모도는 보이지 않으니 진동·사이클타임·열화 경보·검사 결과로 추측하세요. "
    "결정이 거부되면 이유를 읽고 고쳐서 다시 보내면 됩니다(게임 상태는 그대로). 금액은 모두 원, 가상 값입니다. "
    "note에 결정 이유를 한두 문장으로 남기면 재생 화면에 보입니다."
)

_ID_LIST = {"type": "array", "items": {"type": "string", "enum": ["EQ-001", "EQ-002", "EQ-003"]}, "uniqueItems": True}

TOOLS = [
    types.Tool(
        name="new_game",
        description="새 게임을 시작합니다 (진행 중인 판은 버림). 규칙(rules)과 1일차 아침 상황(today)을 돌려줍니다.",
        input_schema={"type": "object", "properties": {
            "seed": {"type": "integer", "minimum": DEV_SEEDS.start, "maximum": DEV_SEEDS.stop - 1, "default": 1,
                     "description": "같은 시드면 주문·돌발 상황이 같아 다른 전략과 비교할 수 있습니다"},
            "player": {"type": "string", "pattern": "^[a-z0-9_]{1,20}$",
                       "description": "기록에 남길 이름 (예: claude). 기록 파일은 mcp_<이름>-<시드>.json"},
        }, "additionalProperties": False},
    ),
    types.Tool(
        name="get_status",
        description="오늘 아침 상황(today)과 어제 결과(yesterday)를 다시 봅니다. 게임이 끝났으면 최종 점수(summary)를 돌려줍니다.",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        annotations=types.ToolAnnotations(read_only_hint=True),
    ),
    types.Tool(
        name="get_rules",
        description="비용·용량 같은 공개 규칙을 봅니다 (고장·마모 공식은 비공개).",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        annotations=types.ToolAnnotations(read_only_hint=True),
    ),
    types.Tool(
        name="get_history",
        description="지난 며칠의 결정과 결과를 봅니다.",
        input_schema={"type": "object", "properties": {
            "last_days": {"type": "integer", "minimum": 1, "maximum": 30, "default": 7}}, "additionalProperties": False},
        annotations=types.ToolAnnotations(read_only_hint=True),
    ),
    types.Tool(
        name="decide_day",
        description="오늘의 결정을 보내 하루를 진행합니다. 결과(result)와 다음 날 아침 상황(today)을 돌려주고, 마지막 날이면 최종 점수(summary)를 돌려줍니다.",
        input_schema={"type": "object", "properties": {
            "production": {"type": "object", "description": "설비별 생산량 (0~100개). 빠진 설비는 0",
                           "additionalProperties": {"type": "integer", "minimum": 0, "maximum": 100}},
            "maintenance": {**_ID_LIST, "description": "오늘 정비할 설비. 정비하는 설비는 그날 생산하지 않습니다"},
            "inspection": {"type": "string", "enum": ["none", "sample", "full"], "description": "검사 없음 / 20% / 전부"},
            "accept_orders": {"type": "array", "items": {"type": "string"}, "uniqueItems": True,
                              "description": "today.new_orders 중 받을 주문 ID. 나머지는 거절"},
            "buy_material": {"type": "integer", "minimum": 0, "description": "자재 발주량"},
            "note": {"type": "string", "maxLength": 500, "description": "결정 이유 (기록용)"},
        }, "additionalProperties": False},
        annotations=types.ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False),
    ),
]


def run_tool(session: GameSession, name: str, args: dict[str, Any]) -> types.CallToolResult:
    try:
        if name == "new_game":
            result = session.new_game(**args)
        elif name == "get_status":
            result = session.get_status()
        elif name == "get_rules":
            result = session.get_rules()
        elif name == "get_history":
            result = session.get_history(**args)
        elif name == "decide_day":
            result = session.decide_day(args)
        else:
            return _error(f"없는 도구입니다: {name}")
    except GameError as e:
        return _error(str(e))
    except TypeError:
        return _error(f"{name}에 알 수 없는 인자가 있습니다: {', '.join(sorted(args))}")
    except Exception:
        logger.exception("도구 실행 실패: %s", name)
        return _error(f"도구 {name} 실행 중 서버 오류가 발생했습니다.")
    return types.CallToolResult(
        content=[types.TextContent(text=json.dumps(result, ensure_ascii=False))],
        structured_content=result,
    )


def _error(message: str) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(text=message)], is_error=True)


def create_server(log_dir: Path | None = Path(__file__).parent / "logs") -> Server:
    session = GameSession(log_dir)

    async def on_list_tools(ctx, params) -> types.ListToolsResult:
        return types.ListToolsResult(tools=TOOLS)

    async def on_call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
        return run_tool(session, params.name, params.arguments or {})

    return Server(SERVER_NAME, version=SERVER_VERSION, instructions=INSTRUCTIONS,
                  on_list_tools=on_list_tools, on_call_tool=on_call_tool)


async def _serve_stdio() -> None:
    server = create_server()
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main() -> None:
    # stdout은 MCP 메시지 전용이라 로그는 stderr로
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    anyio.run(_serve_stdio)


if __name__ == "__main__":
    main()
