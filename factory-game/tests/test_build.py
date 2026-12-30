"""공장 짓기: 놓기·철거 규칙, 물건 흐름, 병목, 결정성."""
import json
import time

import pytest

from build import CARE_AT, CARE_SECONDS, CELL, FIXED, HEIGHT, LEVELS, LIFE, LIFE_MIN, MAX_GAP, MAX_OPS, SPACE, TICK, WEAR_LEVEL, WIDTH, WRONG_SECONDS, BuildGames, Plant
from session import GameError


def belt(x, y, d):
    return {"op": "place", "kind": "belt", "x": x, "y": y, "dir": d}


def row(x0, x1, y, d=0):
    return [belt(x, y, d) for x in range(x0, x1 + 1)]


def put(kind, x, y, d=0):
    return {"op": "place", "kind": kind, "x": x, "y": y, "dir": d}


# 1번 줄: 투입구 → 출하구. (11,4)로 내려가서 위에서 들어간다
SHIP_LINE = row(1, 10, 1) + [belt(11, 1, 1), belt(11, 2, 1), belt(11, 3, 1)]


def opened(level=len(LEVELS)):
    """그 단계까지 열린 공장"""
    return Plant(progress={"level": level})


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
    assert 28 <= plant.state()["per_minute"]["plate"] <= 31                 # 2초에 1개


def test_press_makes_parts_at_its_own_speed():
    plant = opened()
    plant.apply(row(1, 4, 1) + [put("press", 5, 1)] + row(6, 10, 1) + SHIP_LINE[-3:])
    run(plant, 120)
    state = plant.state()
    assert plant.shipped["plate"] == 0 and 19 <= state["per_minute"]["part"] <= 21                     # 3초에 1개. 투입구보다 느려 밀린다
    source = next(u for u in state["units"] if u["kind"] == "source" and u["y"] == 1)
    assert source["status"] in ("blocked", "working") and len(plant.grid[(4, 1)].items) >= 2


def test_full_line_makes_products():
    plant = opened()
    plant.apply(full_line())
    run(plant, 180)
    assert plant.shipped["product"] >= 5 and plant.shipped["part"] == plant.shipped["plate"] == 0
    assert 9 <= plant.state()["per_minute"]["product"] <= 11                                           # 부품 2개에 6초라 가공기가 병목


def test_assembler_waits_without_parts():
    plant = opened()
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
    plant = opened()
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
    a, b = opened(), Plant(full_line(), progress={"level": len(LEVELS)})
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


# 마지막 단계까지 쓰는 공장: 고속 가공기, 구리 → 전선, 제품 + 전선 → 제어기
CONTROLLER_LINE = [{"op": "remove", "x": 7, "y": 3}, put("press2", 2, 1), put("maker", 7, 3), belt(1, 6, 0), put("winder", 2, 6)] + row(3, 6, 6) + \
    [belt(7, 6, 3), belt(7, 5, 3), belt(7, 4, 3)]


def test_every_level_can_be_finished_with_what_is_open():
    """잠긴 설비 없이 처음부터 끝까지 갈 수 있어야 한다"""
    plant = Plant()
    builds = {0: SHIP_LINE, 1: [{"op": "remove", "x": 5, "y": 1}, put("press", 5, 1)],
              2: [{"op": "remove", "x": x, "y": 1} for x in range(1, 12)] + [{"op": "remove", "x": 11, "y": 2}] + full_line(),
              4: [put("press2", 2, 1)], 5: CONTROLLER_LINE}
    took = []
    for level in range(len(LEVELS)):
        assert plant.level == level
        if level in builds:
            plant.apply(builds[level])
        start = plant.tick
        while plant.level == level:
            plant.step()
            for u in plant.grid.values():                                # 닳은 설비는 미리 정비한다
                if u.cond and not u.cond.rest and u.cond.wear >= CARE_AT * LIFE / TICK:
                    plant.care({"x": u.x, "y": u.y})
            assert plant.tick - start < 420 / TICK, f"{level}번 목표를 7분 안에 못 채움"
        took.append(round((plant.tick - start) * TICK))
    state = plant.state()
    assert state["goal"] is None and state["level"] == len(LEVELS) and state["shipped"]["controller"] >= 60, took
    assert state["upkeep"]["faults"] == 0 and state["upkeep"]["cared"] > 0


def test_locked_machines_are_refused_until_the_goal_is_met():
    plant = Plant()
    with pytest.raises(GameError, match="아직 열리지 않았습니다"):
        plant.apply([put("press", 5, 1)])
    plant.apply(SHIP_LINE)
    run(plant, 30)
    assert plant.level == 1 and "press" in plant.state()["unlocked"] and plant.state()["goal"]["have"] == 0
    plant.apply([{"op": "remove", "x": 5, "y": 1}, put("press", 5, 1)])


def test_speed_goal_needs_a_faster_line():
    """가공기 하나로는 분당 10개라 못 채우고, 고속 가공기로 바꾸면 채운다"""
    plant = opened(4)
    plant.apply(full_line())
    run(plant, 240)
    assert plant.level == 4
    plant.apply([put("press2", 2, 1)])
    run(plant, 120)
    assert plant.level == 5


def test_copper_stays_closed_until_opened():
    plant = opened(4)
    plant.apply(row(1, 3, 6))
    run(plant, 20)
    copper = next(u for u in plant.state()["units"] if u["kind"] == "copper")
    assert copper["status"] == "closed" and plant.grid[(1, 6)].items == []
    plant.level = 5
    run(plant, 20)
    assert plant.grid[(3, 6)].items[0].kind == "copper"


def test_splitter_shares_evenly_and_skips_a_blocked_side():
    plant = opened()
    plant.apply([belt(1, 3, 0), put("splitter", 2, 3), belt(3, 3, 0), belt(4, 3, 0), belt(2, 2, 3), belt(2, 1, 3), belt(2, 4, 1), belt(2, 5, 1)])
    run(plant, 13)
    ends = [sum(len(plant.grid[c].items) for c in side) for side in (((2, 2), (2, 1)), ((3, 3), (4, 3)), ((2, 4), (2, 5)))]
    assert sum(ends) >= 4 and max(ends) - min(ends) <= 1
    run(plant, 60)                                                  # 셋 다 막히면 뒤로 밀리고, 하나를 트면 그쪽으로만 간다
    assert plant.grid[(2, 3)].items and len(plant.grid[(1, 3)].items) >= 2
    before = plant.shipped["plate"]
    plant.apply(row(5, 10, 3) + [belt(11, 3, 1)])
    run(plant, 60)
    assert plant.shipped["plate"] - before >= 25


def test_splitter_takes_items_only_from_behind():
    plant = opened()
    plant.apply([belt(1, 1, 0), belt(2, 1, 1), put("splitter", 2, 2, 0)])
    run(plant, 20)
    assert plant.grid[(2, 2)].items == []


def test_upgrading_a_press_keeps_what_is_inside():
    plant = opened()
    plant.apply([belt(1, 1, 0), put("press", 2, 1)])
    run(plant, 6)
    stock, left = dict(plant.grid[(2, 1)].stock), plant.grid[(2, 1)].left
    plant.apply([put("press2", 2, 1)])
    unit = plant.grid[(2, 1)]
    assert unit.kind == "press2" and unit.stock == stock and unit.left == min(left, 8)


def test_progress_is_restored_and_checked():
    plant = Plant(progress={"level": 3, "got": 7, "shipped": {"product": 12}})
    assert (plant.level, plant.got, plant.shipped["product"], plant.shipped["plate"]) == (3, 7, 12, 0)
    assert plant.state()["goal"]["have"] == 7
    for bad in ([], "x", {"level": 99}, {"level": -1}, {"level": True}, {"got": 1.5}, {"shipped": []}, {"shipped": {"plate": "1"}}):
        with pytest.raises(GameError):
            Plant(progress=bad)


def test_old_layout_without_progress_opens_what_it_uses():
    """1단계 때 저장한 배치에는 진행 상황이 없다. 지은 조립기를 쓸 수 있는 단계부터 이어진다"""
    plant = Plant(full_line())
    assert plant.level == 2 and "assembler" in plant.unlocked() and "splitter" not in plant.unlocked()


# ---------- 가동률과 느린 곳 ----------

def unit(plant, x, y):
    return next(u for u in plant.state()["units"] if (u["x"], u["y"]) == (x, y))


def test_bottleneck_is_the_machine_that_never_rests():
    """가공기(부품 1분에 20개)가 조립기(30개 필요)를 못 따라간다. 고속으로 바꾸면 느린 곳이 옮겨 간다"""
    plant = opened(4)
    plant.apply(full_line())
    assert plant.state()["bottleneck"] is None                      # 아직 지켜보지 않았다
    run(plant, 120)
    assert plant.state()["bottleneck"] == [2, 1]
    press, assembler = unit(plant, 2, 1)["share"], unit(plant, 4, 3)["share"]
    assert press["working"] >= 98 and 60 <= assembler["working"] <= 72 and assembler["waiting"] >= 25
    plant.apply([put("press2", 2, 1)])
    run(plant, 120)
    assert plant.state()["bottleneck"] == [4, 3]


def test_source_is_the_bottleneck_when_every_machine_waits():
    plant = opened(4)
    plant.apply(SHIP_LINE)
    run(plant, 90)
    assert plant.state()["bottleneck"] == [0, 1]


def test_no_bottleneck_without_shipping():
    plant = opened(4)
    plant.apply([belt(1, 1, 0), put("press", 2, 1), belt(3, 1, 0)])
    run(plant, 60)
    assert plant.state()["bottleneck"] is None and unit(plant, 2, 1)["share"]["blocked"] > 50


# ---------- 마모와 고장 ----------

def break_press(seed=1):
    """가공기가 고장 날 때까지 돌린 공장"""
    plant = Plant(progress={"level": len(LEVELS)}, seed=seed)
    plant.apply([belt(1, 1, 0), put("press", 2, 1)] + row(3, 10, 1) + [belt(11, 1, 1), belt(11, 2, 1), belt(11, 3, 1)])
    press = plant.grid[(2, 1)]
    start = plant.tick
    while press.cond.fault is None:
        plant.step()
        assert (plant.tick - start) * TICK < LIFE + 30
    assert (plant.tick - start) * TICK >= LIFE_MIN
    return plant, press


def test_machines_do_not_wear_before_the_level():
    plant = opened(WEAR_LEVEL - 1)
    plant.apply(full_line())
    run(plant, LIFE + 60)
    assert "wear" not in unit(plant, 2, 1) and plant.state()["upkeep"]["faults"] == 0
    with pytest.raises(GameError, match="필요가 없습니다"):
        Plant(full_line(), progress={"level": 3}).care({"x": 2, "y": 1})


def test_worn_machine_breaks_and_stops_without_telling_the_cause():
    plant, press = break_press()
    seen = unit(plant, 2, 1)
    assert seen["status"] == "broken" and len(seen["fault"]["actions"]) == 3 and "cause" not in seen["fault"]
    assert any(s["state"] != "ok" for s in seen["fault"]["sensors"])
    left, ready = press.left, press.ready
    run(plant, 30)
    assert (press.left, press.ready) == (left, ready)


def test_right_action_restarts_the_machine_and_wrong_one_costs_time():
    plant, press = break_press()
    fault = press.cond.fault
    wrong = [c for c in fault.choices if c != fault.cause]
    ask = {"x": 2, "y": 1, "id": fault.fault_id}
    assert plant.fix({**ask, "action": wrong[0]})["correct"] is False
    with pytest.raises(GameError, match="되돌리고"):
        plant.fix({**ask, "action": fault.cause})
    run(plant, WRONG_SECONDS)
    with pytest.raises(GameError, match="이미 해 본"):
        plant.fix({**ask, "action": wrong[0]})
    out = plant.fix({**ask, "action": fault.cause})
    assert out["correct"] and out["seconds"] == WRONG_SECONDS and plant.state()["upkeep"]["mttr_sec"] == WRONG_SECONDS
    run(plant, 5)
    assert press.cond.fault is None and unit(plant, 2, 1)["status"] == "working" and unit(plant, 2, 1)["wear"] < 10
    with pytest.raises(GameError, match="끝났거나"):
        plant.fix({**ask, "action": fault.cause})


def test_bad_repair_requests_are_refused():
    plant, press = break_press()
    fault = press.cond.fault
    for bad in (None, [], {}, {"x": 0, "y": 1}, {"x": 1, "y": 1}, {"x": True, "y": 1}, {"x": [2], "y": 1}, {"x": 2, "y": 1},
                {"x": 2, "y": 1, "id": True, "action": fault.cause}, {"x": 2, "y": 1, "id": fault.fault_id, "action": []},
                {"x": 2, "y": 1, "id": fault.fault_id, "action": "x"}):
        with pytest.raises(GameError):
            plant.fix(bad)
    with pytest.raises(GameError, match="이미 고장"):
        plant.care({"x": 2, "y": 1})
    assert fault.tried == []


def test_care_stops_briefly_and_prevents_the_fault():
    plant = Plant(progress={"level": len(LEVELS)}, seed=1)
    plant.apply([belt(1, 1, 0), put("press", 2, 1)] + row(3, 10, 1) + [belt(11, 1, 1), belt(11, 2, 1), belt(11, 3, 1)])
    for _ in range(4):
        run(plant, 150)
        plant.care({"x": 2, "y": 1})
        assert unit(plant, 2, 1)["status"] == "care"
        with pytest.raises(GameError, match="이미 정비"):
            plant.care({"x": 2, "y": 1})
        run(plant, CARE_SECONDS + 1)
        assert unit(plant, 2, 1)["status"] in ("working", "waiting")
    assert plant.state()["upkeep"] == {"faults": 0, "cared": 4, "mttr_sec": None}


def test_rebuilding_or_reloading_does_not_repair():
    plant, press = break_press()
    plant.apply([{"op": "remove", "x": 2, "y": 1}, put("press2", 2, 1)])
    assert unit(plant, 2, 1)["status"] == "broken"
    saved = [{k: u[k] for k in ("kind", "x", "y", "dir", "wear") if k in u} for u in plant.state()["units"] if u["kind"] in ("belt", "press2")]
    again = Plant(saved, progress={"level": len(LEVELS)})
    run(again, 1)
    assert unit(again, 2, 1)["status"] == "broken"
    for bad in (-1, LIFE + 1, 1.5, True, "1"):
        with pytest.raises(GameError):
            Plant([{**saved[0], "wear": bad}], progress={"level": len(LEVELS)})


def test_fault_restarts_the_clean_goal():
    plant, press = break_press()
    press.cond.fault, press.cond.wear, press.cond.limit = None, 0, 5
    plant.level, plant.got = len(LEVELS) - 1, 30
    run(plant, 10)
    assert press.cond.fault and plant.got == 0


def test_same_seed_gives_the_same_faults():
    (a, pa), (b, pb) = break_press(7), break_press(7)
    assert a.tick == b.tick and (pa.cond.fault.cause, pa.cond.fault.choices) == (pb.cond.fault.cause, pb.cond.fault.choices)
