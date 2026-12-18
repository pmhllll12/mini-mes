"""MCP 프로토콜로 도구를 부른다 (Client를 서버에 프로세스 안에서 연결). mcp가 없으면 건너뛴다."""
import pytest

pytest.importorskip("mcp")

from mcp import Client  # noqa: E402

import mcp_server  # noqa: E402


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client(tmp_path):
    async with Client(mcp_server.create_server(tmp_path)) as c:
        yield c


@pytest.mark.anyio
async def test_lists_game_tools(client):
    tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == {"new_game", "get_status", "get_rules", "get_history", "decide_day"}
    assert tools["get_status"].annotations.read_only_hint is True


@pytest.mark.anyio
async def test_play_a_day(client):
    start = await client.call_tool("new_game", {"seed": 1, "player": "claude"})
    assert not start.is_error and start.structured_content["today"]["day"] == 1
    order = start.structured_content["today"]["new_orders"][0]["order_id"]
    day = await client.call_tool("decide_day", {"production": {"EQ-001": 80, "EQ-002": 80, "EQ-003": 80},
                                                "inspection": "sample", "accept_orders": [order], "note": "첫날"})
    assert not day.is_error
    assert day.structured_content["result"]["produced"]["EQ-001"] > 0
    assert day.structured_content["today"]["day"] == 2


@pytest.mark.anyio
async def test_errors_come_back_as_messages(client):
    no_game = await client.call_tool("get_status", {})
    assert no_game.is_error and "new_game" in no_game.content[0].text
    await client.call_tool("new_game", {})
    bad = await client.call_tool("decide_day", {"maintenance": ["EQ-001"], "production": {"EQ-001": 50}})
    assert bad.is_error and "같은 날" in bad.content[0].text
    unknown = await client.call_tool("sell_factory", {})
    assert unknown.is_error
