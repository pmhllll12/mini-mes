"""공장 짓기: 놓기·철거 규칙, 물건 흐름, 병목, 결정성."""
import json
import time

import pytest

from build import CELL, FIXED, HEIGHT, MAX_GAP, MAX_OPS, SPACE, TICK, WIDTH, BuildGames, Plant
from session import GameError


def belt(x, y, d):
    return {"op": "place", "kind": "belt", "x": x, "y": y, "dir": d}


def row(x0, x1, y, d=0):
    return [belt(x, y, d) for x in range(x0, x1 + 1)]


def put(kind, x, y, d=0):
    return {"op": "place", "kind": kind, "x": x, "y": y, "dir": d}


# 1번 줄: 투입구 → 출하구. (11,4)로 내려가서 위에서 들어간다
SHIP_LINE = row(1, 10, 1) + [belt(11, 1, 1), belt(11, 2, 1), belt(11, 3, 1)]


def run(plant, seconds):
    for _ in range(round(seconds / TICK)):
        plant.step()
    return plant


def full_line():
    """1번 줄 철판 → 가공기 → 조립기, 3번 줄 철판 → 조립기 → 출하"""
    return [belt(1, 1, 0), put("press", 2, 1), belt(3, 1, 0), belt(4, 1, 1), belt(4, 2, 1), put("assembler", 4, 3)] + row(1, 3, 3) + \
        row(5, 10, 3) + [belt(11, 3, 1)]


def test_plate_travels_to_shipping():
    plant = Plant()
    plant.apply(SHIP_LINE)
    run(plant, 14)
    assert plant.shipped["plate"] == 0
    run(plant, 60)
    assert 28 <= plant.state()["per_minute"]["plate"] <= 31 and plant.state()["goals"][0]["done"]      # 2초에 1개


def test_press_makes_parts_at_its_own_speed():
    plant = Plant()
    plant.apply(row(1, 4, 1) + [put("press", 5, 1)] + row(6, 10, 1) + SHIP_LINE[-3:])
    run(plant, 120)
    state = plant.state()
    assert plant.shipped["plate"] == 0 and 19 <= state["per_minute"]["part"] <= 21                     # 3초에 1개. 투입구보다 느려 밀린다
    source = next(u for u in state["units"] if u["kind"] == "source" and u["y"] == 1)
    assert source["status"] in ("blocked", "working") and len(plant.grid[(4, 1)].items) >= 2


def test_full_line_makes_products_and_meets_the_last_goal():
    plant = Plant()
    plant.apply(full_line())
    run(plant, 180)
    assert plant.shipped["product"] >= 5 and plant.shipped["part"] == plant.shipped["plate"] == 0
    assert 9 <= plant.state()["per_minute"]["product"] <= 11                                           # 부품 2개에 6초라 가공기가 병목
    assert all(g["done"] for g in plant.state()["goals"])          # 제품만 출하해도 앞의 목표까지 끝난다


def test_assembler_waits_without_parts():
    plant = Plant()
    plant.apply(row(1, 3, 3) + [put("assembler", 4, 3)])
    run(plant, 30)
    unit = next(u for u in plant.state()["units"] if u["kind"] == "assembler")
    assert unit["status"] == "waiting" and unit["stock"] == [["plate", 2, 1], ["part", 0, 2]]


def test_nothing_enters_through_the_exit_side():
    plant = Plant()
    plant.apply(row(1, 3, 1) + [belt(4, 1, 2)])                    # 마주 보는 컨베이어
    run(plant, 30)
    assert plant.grid[(4, 1)].items == []


def test_items_keep_their_distance_when_jammed():
    plant = Plant()
    plant.apply(row(1, 6, 1))                                      # 끝이 막힌 줄
    run(plant, 60)
    line = sorted(plant.grid[(x, 1)].x * CELL + i.pos for x in range(1, 7) for i in plant.grid[(x, 1)].items)
    assert len(line) >= 12 and min(b - a for a, b in zip(line, line[1:])) >= SPACE
    ids = [i[0] for i in plant.state()["items"]]
    assert len(ids) == len(set(ids))


def test_merging_lines_take_turns():
    plant = Plant()
    plant.apply([belt(1, 1, 0), belt(2, 1, 1), belt(2, 2, 1), belt(1, 3, 0), belt(2, 3, 0)] + row(3, 10, 3) + [belt(11, 3, 1)])
    run(plant, 90)
    assert plant.state()["per_minute"]["plate"] >= 55              # 투입구 두 곳이 한 줄로 합쳐진다


def test_loop_does_not_lose_or_copy_items():
    plant = Plant()
    plant.apply([belt(1, 1, 0), belt(2, 1, 0), belt(3, 1, 1), belt(3, 2, 2), belt(2, 2, 3)])
    run(plant, 40)
    before = sorted(i[0] for i in plant.state()["items"])
    plant.grid[(0, 1)].left, plant.grid[(0, 1)].ready = 10 ** 6, False                                 # 새로 들어오지 않게
    run(plant, 40)
    assert before and sorted(i[0] for i in plant.state()["items"]) == before


@pytest.mark.parametrize("ops", [
    [], None, "x", [1], [{"op": "fly", "x": 1, "y": 1}], [belt(-1, 0, 0)], [belt(WIDTH, 0, 0)], [belt(0, HEIGHT, 0)], [belt(1.0, 1, 0)],
    [belt(True, 1, 0)], [belt(1, 1, 4)], [belt(1, 1, None)], [put("ship", 1, 1)], [put("source", 1, 1)], [put([], 1, 1)],
    [belt(FIXED[0][1], FIXED[0][2], 0)], [{"op": "remove", "x": 11, "y": 4}], [belt(1, 1, 0)] * (MAX_OPS + 1)])
def test_bad_build_changes_nothing(ops):
    plant = Plant()
    before = plant.state()
    with pytest.raises(GameError):
        plant.apply(ops)
    if isinstance(ops, list):
        with pytest.raises(GameError):
            plant.apply([belt(5, 5, 0), *ops[:MAX_OPS]] if ops else ops)
    assert plant.state() == before


def test_turning_a_belt_keeps_items_and_other_kinds_are_refused():
    plant = Plant()
    plant.apply(row(1, 3, 1))
    run(plant, 20)
    held = [i.item_id for i in plant.grid[(3, 1)].items]
    plant.apply([belt(3, 1, 1)])
    assert held and [i.item_id for i in plant.grid[(3, 1)].items] == held and plant.grid[(3, 1)].dir == 1
    with pytest.raises(GameError):
        plant.apply([put("press", 3, 1)])
    plant.apply([{"op": "remove", "x": 3, "y": 1}, put("press", 3, 1)])
    assert plant.grid[(3, 1)].kind == "press"


def test_same_layout_gives_the_same_result():
    a, b = Plant(), Plant(full_line())
    a.apply(full_line())
    assert run(a, 100).state() == run(b, 100).state()
    assert Plant(a.layout()).layout() == a.layout()


def test_clock_stops_when_nobody_is_watching():
    class Clock:
        t = 0.0

        def __call__(self):
            return self.t
    clock = Clock()
    games = BuildGames(clock=clock)
    game = games.new(full_line())["id"]
    clock.t += 3600
    assert games.state(game)["tick"] == round(MAX_GAP / TICK)
    for _ in range(10):                                            # 짧게 물어도 시간이 새지 않는다
        clock.t += 0.07
        games.state(game)
    assert games.state(game)["tick"] == round(MAX_GAP / TICK) + 3


def test_games_are_limited_and_unknown_ids_fail():
    games = BuildGames(max_games=2)
    first = games.new()["id"]
    games.new(), games.new()
    with pytest.raises(KeyError):
        games.state(first)
    with pytest.raises(GameError):
        games.new({"kind": "belt"})


def test_full_grid_is_cheap():
    """칸을 모두 채워도 3초치 계산과 응답 만들기가 짧아야 한다 (서버는 1 OCPU)"""
    fixed = {(x, y) for _, x, y, _ in FIXED}
    ops = [belt(x, y, 0) for y in range(HEIGHT) for x in range(WIDTH) if (x, y) not in fixed]
    plant = Plant(ops)
    run(plant, 120)
    start = time.perf_counter()
    run(plant, 3)
    size = len(json.dumps(plant.state()))
    assert time.perf_counter() - start < 0.1 and size < 30_000
