"""
MCP 서버(mcp_server.py) 테스트 - 실제 DB, 실제 MCP 프로토콜(Client를 서버에 프로세스 안에서 연결)

API 의존성(uvicorn 0.30.6 고정)과 mcp(uvicorn>=0.31.1)가 충돌해 mcp는 api/requirements-mcp.txt로 따로 설치한다.
그래서 mcp가 없는 환경(일반 API 테스트)에서는 이 파일 전체를 건너뛴다. CI는 mcp-test 작업에서
`pytest --noconftest tests/test_mcp_server.py`로 실행한다 (conftest는 main.py 전체를 불러오므로 끔).
도구는 읽기 전용이라 테스트가 DB에 행을 남기지 않는다.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("mcp")

from mcp import Client  # noqa: E402

import mcp_server  # noqa: E402
from nlq_tools import TOOL_NAMES  # noqa: E402

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 9, 28, 15, 0, tzinfo=KST)
RANGE = {"start": (NOW - timedelta(days=1)).isoformat(), "end": NOW.isoformat()}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client():
    async with Client(mcp_server.create_server()) as c:
        yield c


@pytest.mark.anyio
async def test_lists_same_tools_as_nlq(client):
    tools = (await client.list_tools()).tools
    assert {t.name for t in tools} == TOOL_NAMES
    for t in tools:
        assert t.annotations.read_only_hint is True
        assert t.input_schema["type"] == "object"


@pytest.mark.anyio
async def test_call_list_equipment(client):
    result = await client.call_tool("list_equipment", {})
    assert not result.is_error
    ids = {e["equipment_id"] for e in result.structured_content["equipment"]}
    assert {"EQ-001", "EQ-002", "EQ-003"} <= ids
    # 텍스트 결과도 같은 JSON (한글 그대로)
    assert json.loads(result.content[0].text) == result.structured_content


@pytest.mark.anyio
async def test_call_oee_all_equipment(client):
    result = await client.call_tool("get_oee", {"equipment_ids": [], **RANGE})
    assert not result.is_error
    assert {"EQ-001", "EQ-002", "EQ-003"} <= {r["equipment_id"] for r in result.structured_content["results"]}


@pytest.mark.anyio
async def test_invalid_args_return_tool_error_message(client):
    result = await client.call_tool("get_oee", {"equipment_ids": ["EQ-999"], **RANGE})
    assert result.is_error
    assert "EQ-999" in result.content[0].text


@pytest.mark.anyio
async def test_unknown_tool_is_error(client):
    result = await client.call_tool("drop_table", {})
    assert result.is_error


def test_runs_in_read_only_transaction(monkeypatch):
    """도구가 쓰기를 시도하면 DB가 거부하고, 내부 오류 내용은 숨긴다"""
    def write_attempt(db, name, args):
        db.execute(mcp_server.text("UPDATE equipment SET status = status"))
        return {}

    monkeypatch.setattr(mcp_server, "execute_tool", write_attempt)
    result = mcp_server.run_tool("list_equipment", {})
    assert result.is_error
    assert "UPDATE" not in result.content[0].text
