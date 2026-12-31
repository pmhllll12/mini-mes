"""조치 이력 저장: api가 꺼져 있어도 게임은 계속되고, 켜지면 밀린 것을 한 번씩 보낸다."""
import json
import random
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from field import CAUSES, FieldShift, describe
from field_store import FieldStore, StoreError
from solo import SoloGames


@pytest.fixture
def api():
    """받은 것을 모으는 가짜 mini-mes API. status를 바꿔 실패를 흉내 낸다"""
    class Handler(BaseHTTPRequestHandler):
        def _reply(self, body):
            self.send_response(server.status)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def do_POST(self):
            record = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if server.status < 300:
                server.saved.append(record)
            self._reply(record)

        def do_GET(self):
            server.asked = self.path
            self._reply({"items": server.saved[::-1], "play": {"count": len(server.saved), "mttr_sec": 7.0}, "all": {"count": 50, "mttr_sec": 20.0}})

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.saved, server.status, server.asked = [], 201, ""
    server.url = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def record(no=1, seconds=10.0):
    return {"play_id": "a" * 32, "incident_no": no, "equipment_id": "EQ-001", "started_at": "2026-12-30T00:00:00+00:00",
            "cause": "jam", "actions": ["cooling", "jam"], "duration_sec": seconds, "result": "retried"}


def test_saves_in_order_and_reads_back(api):
    store = FieldStore(api.url + "/")
    store.add(record(1))
    store.add(record(2))
    out = store.history("a" * 32, 10, [])
    assert [r["incident_no"] for r in api.saved] == [1, 2] and not store.pending
    assert out["saved"] and out["all"]["mttr_sec"] == 20.0 and "play_id=" + "a" * 32 in api.asked


@pytest.mark.parametrize("status", [500, 503, 429])
def test_keeps_records_while_api_is_failing(api, status):
    store, api.status = FieldStore(api.url), status
    store.add(record())
    assert not store.flush() and len(store.pending) == 1
    api.status = 201
    assert store.flush() and len(api.saved) == 1 and store.flush() and len(api.saved) == 1


def test_rejected_record_does_not_block_the_rest(api):
    store, api.status = FieldStore(api.url), 422
    store.add(record(1))
    assert store.flush() and not store.pending


def test_api_down_falls_back_to_this_play():
    store = FieldStore("http://127.0.0.1:9")
    store.add(record())
    out = store.history("a" * 32, 1, [record(1, 10), record(2, 21)])
    assert not out["saved"] and out["all"] is None and out["play"] == {"count": 2, "mttr_sec": 15.5}
    assert [i["incident_no"] for i in out["items"]] == [2] and len(store.pending) == 1


def test_without_address_nothing_is_queued():
    store = FieldStore("")
    store.add(record())
    assert not store.pending and store.history("a" * 32, 10, [])["play"] == {"count": 0, "mttr_sec": None}


def test_only_solved_incidents_are_saved():
    class Clock:
        t = 0.0

        def __call__(self):
            return self.t
    clock, store = Clock(), FieldStore("http://127.0.0.1:9")
    games = SoloGames(clock=clock, store=store)
    game = games.new(1)["id"]
    games.shifts[game] = shift = FieldShift(random.Random(3), clock)
    while not shift.incidents:
        clock.t += 1
        games.field(game)
    [inc] = shift.incidents.values()
    games.field(game, inc.equipment_id)
    games.field_act(game, inc.incident_id, next(c for c in inc.choices if c != inc.cause))
    assert not store.pending
    games.field_act(game, inc.incident_id, inc.cause)
    [saved] = store.pending
    assert saved["result"] == "retried" and saved["play_id"] == games.field_records(game)[0] != game
    assert set(saved) == {"play_id", "incident_no", "equipment_id", "started_at", "cause", "actions", "duration_sec", "result", "availability", "quality"}


def test_describe_uses_words_and_survives_unknown_keys():
    out = describe(record())
    assert out["cause"] == CAUSES["jam"].name and out["actions"][0] == CAUSES["cooling"].action
    assert describe({**record(), "cause": "gone", "actions": ["gone"]})["cause"] == "gone"


def test_rush_board_is_sent_at_once_and_reports_failure(api):
    store = FieldStore(api.url)
    store.save_rush({"rush_id": "a"})
    store.rush_board(1, "week", "a", 10)
    assert api.saved == [{"rush_id": "a"}] and api.asked == "/rush-scores?rules_version=1&period=week&rush_id=a&limit=10"
    api.status = 500
    for broken in (store, FieldStore(""), FieldStore("http://127.0.0.1:9")):
        with pytest.raises(StoreError):
            broken.save_rush({"rush_id": "b"})
        with pytest.raises(StoreError):
            broken.rush_board(1, "all", "b", 10)
    assert len(api.saved) == 1 and not store.pending
