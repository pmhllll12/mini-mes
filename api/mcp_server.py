"""
mini-mes MCP 서버 - 자연어 질의(/query)의 읽기 전용 도구를 MCP(Model Context Protocol)로 노출

/query는 mini-mes 안의 LLM 어댑터(Gemini·Claude·OpenAI 호환)가 도구를 고르지만, 이 서버를 쓰면
Claude Desktop·Claude Code 같은 외부 MCP 클라이언트(에이전트)가 같은 도구를 직접 호출한다.

- 도구 정의·인자 검증·실행은 nlq_tools.py를 그대로 쓴다 (TOOL_SPECS, execute_tool). 도구를 따로 만들지 않으므로
  /query와 MCP의 결과가 항상 같다
- 도구마다 읽기 전용 트랜잭션(SET TRANSACTION READ ONLY)에서 실행하고 끝나면 롤백한다.
  도구 코드에 실수로 쓰기가 들어가도 DB가 거부한다 (도구 설명만이 아니라 DB 수준에서 읽기 전용 보장)
- 잘못된 인자(ToolError)는 isError 결과로 메시지를 그대로 돌려줘 에이전트가 스스로 고치게 한다.
  그 밖의 예외는 내부 정보(SQL·경로)를 숨기고 일반 메시지만 돌려준다
- 전송은 stdio (클라이언트가 이 스크립트를 하위 프로세스로 실행). 네트워크 포트를 열지 않는다

실행 (가상환경: pip install -r api/requirements-mcp.txt):
    DATABASE_URL=postgresql://mes_user:mes_password@localhost:5432/mini_mes python api/mcp_server.py
클라이언트 설정 예시는 docs/nlq.md "MCP 서버" 절 참고
"""
import json
import logging
import sys
from typing import Any

import anyio
import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from sqlalchemy import text

from database import SessionLocal
from nlq_tools import TOOL_SPECS, ToolError, execute_tool

logger = logging.getLogger("mini-mes-mcp")

SERVER_NAME = "mini-mes"
SERVER_VERSION = "0.1.0"

INSTRUCTIONS = (
    "mini-mes(제조 설비 MES)의 읽기 전용 조회 도구입니다. 설비 생산실적·OEE·불량·급변 이상탐지·점진적 열화 경보·일일 리포트와 "
    "정밀가공 품질(KAMP 공개 데이터셋)을 조회할 수 있습니다. "
    "기간 인자는 시간대를 포함한 ISO 8601(예: 2026-12-09T00:00:00+09:00)로 주고, 결과의 시각은 모두 KST입니다. "
    "필드 이름에 단위가 붙어 있으니(예: 불량수량_개, 품질이벤트_건수) 답할 때 단위를 섞지 마세요. "
    "설비 이름이나 라인만 알면 list_equipment로 설비 ID를 먼저 확인하세요. 데이터를 바꾸는 도구는 없습니다."
)

_READ_ONLY = types.ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


def list_tool_definitions() -> list[types.Tool]:
    """nlq_tools.TOOL_SPECS → MCP Tool 목록 (스키마는 /query와 같은 JSON Schema)"""
    return [
        types.Tool(name=spec["name"], description=spec["description"], input_schema=spec["parameters"], annotations=_READ_ONLY)
        for spec in TOOL_SPECS
    ]


def run_tool(name: str, args: dict[str, Any]) -> types.CallToolResult:
    """도구 1회 실행 (동기, DB 세션은 호출마다 새로). 결과는 JSON 텍스트 + structured_content"""
    db = SessionLocal()
    try:
        db.execute(text("SET TRANSACTION READ ONLY"))
        result = execute_tool(db, name, args)
    except ToolError as e:
        return _error(str(e))
    except Exception:
        logger.exception("도구 실행 실패: %s", name)
        return _error(f"도구 {name} 실행 중 서버 오류가 발생했습니다. 인자를 확인하거나 잠시 뒤 다시 시도하세요.")
    finally:
        db.rollback()
        db.close()
    return types.CallToolResult(
        content=[types.TextContent(text=json.dumps(result, ensure_ascii=False))],
        structured_content=result,
    )


def _error(message: str) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(text=message)], is_error=True)


async def _on_list_tools(ctx, params) -> types.ListToolsResult:
    return types.ListToolsResult(tools=list_tool_definitions())


async def _on_call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
    # SQLAlchemy는 동기라 이벤트 루프를 막지 않게 작업 스레드에서 실행
    return await anyio.to_thread.run_sync(run_tool, params.name, params.arguments or {})


def create_server() -> Server:
    return Server(
        SERVER_NAME,
        version=SERVER_VERSION,
        instructions=INSTRUCTIONS,
        on_list_tools=_on_list_tools,
        on_call_tool=_on_call_tool,
    )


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
