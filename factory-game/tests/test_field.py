"""현장 모드: 이상 발생, 센서 단서, 조치 판정, 방치 하락. 30일 게임에는 영향을 주지 않는다."""
import json
import random

import pytest

from engine import EQUIPMENT_IDS
from field import BASE, CAUSES, FLOOR, GRACE, MAX_ACTIVE, MAX_GAP, WRONG_PENALTY, FieldShift
from session import GameError
from solo import SoloGames


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock()


def run(shift, clock, seconds, down=()):
    for _ in range(int(seconds)):
        clock.t += 1
        shift.sync(down)


def broken(clock, cause=None, seed=0):
    """이상이 하나 난 현장. cause를 주면 그 원인이 나올 때까지 시드를 바꾼다"""
    for s in range(seed, seed + 200):
        shift = FieldShift(random.Random(s), clock)
        shift.sync()
        while not shift.incidents:
            run(shift, clock, 1)
        [inc] = shift.incidents.values()
        if cause in (None, inc.cause):
            return shift, inc
    raise AssertionError(cause)


def test_incident_starts_soon_and_active_count_is_limited(clock):
    shift = FieldShift(random.Random(1), clock)
    shift.sync()
    assert shift.incidents == {}
    run(shift, clock, 10)
    assert len(shift.incidents) == 1
    run(shift, clock, 300)
    assert len(shift.incidents) == MAX_ACTIVE


def test_clock_stops_while_nobody_is_watching(clock):
    shift, inc = broken(clock)
    before = shift.now
    clock.t += 3600
    shift.sync()
    assert shift.now == before + MAX_GAP and shift.levels[inc.equipment_id] == BASE


@pytest.mark.parametrize("elapsed", [0, 30, 600])
def test_each_cause_has_its_own_sensor_pattern(clock, elapsed):
    seen = {}
    for cause in CAUSES:
        shift, inc = broken(clock, cause)
        run(shift, clock, elapsed)
        patterns = {tuple(s["state"] for s in shift.inspect(inc.equipment_id)["sensors"]) for _ in range(50)}
        assert len(patterns) == 1, cause       # 잡음 때문에 단서가 흔들리지 않는다
        seen[cause] = patterns.pop()
    assert len(set(seen.values())) == len(CAUSES) and ("ok",) * 3 not in seen.values()


def test_answer_is_not_sent_before_it_is_fixed(clock):
    for cause in CAUSES:
        shift, inc = broken(clock, cause)
        view = shift.inspect(inc.equipment_id)
        sent = json.dumps([shift.state(), view], ensure_ascii=False)
        assert "cause" not in sent and CAUSES[cause].name not in sent and CAUSES[cause].why not in sent
        assert len(view["actions"]) == 3 and cause in [a["id"] for a in view["actions"]]


def test_right_action_fixes_and_records(clock):
    shift, inc = broken(clock)
    shift.inspect(inc.equipment_id)
    run(shift, clock, 12)
    out = shift.act(inc.incident_id, inc.cause)
    assert out["correct"] and out["cause"] == CAUSES[inc.cause].name and out["duration_sec"] == 12
    assert shift.state()["equipment"][inc.equipment_id]["incident"] is None
    [record] = shift.history
    assert record["result"] == "first_try" and record["actions"] == [inc.cause] and record["equipment_id"] == inc.equipment_id
    with pytest.raises(GameError):
        shift.act(inc.incident_id, inc.cause)
    view = shift.inspect(inc.equipment_id)
    assert view["actions"] == [] and {s["state"] for s in view["sensors"]} == {"ok"}


def test_wrong_action_costs_and_cannot_be_repeated(clock):
    shift, inc = broken(clock)
    shift.inspect(inc.equipment_id)
    wrong = next(c for c in inc.choices if c != inc.cause)
    out = shift.act(inc.incident_id, wrong)
    assert not out["correct"] and "cause" not in out
    assert shift.levels[inc.equipment_id]["availability"] == BASE["availability"] - WRONG_PENALTY
    with pytest.raises(GameError):
        shift.act(inc.incident_id, wrong)
    assert shift.act(inc.incident_id, inc.cause)["attempts"] == 2 and shift.history[0]["result"] == "retried"


def test_act_needs_inspection_and_valid_input(clock):
    shift, inc = broken(clock)
    with pytest.raises(GameError, match="점검"):
        shift.act(inc.incident_id, inc.cause)
    shift.inspect(inc.equipment_id)
    other = next(c for c in CAUSES if c not in inc.choices)
    for args in ((inc.incident_id, other), (inc.incident_id, None), (inc.incident_id, []), (999, inc.cause),
                 (None, inc.cause), ("1", inc.cause), (True, inc.cause), ([], inc.cause)):
        with pytest.raises(GameError):
            shift.act(*args)
    with pytest.raises(GameError):
        shift.inspect("EQ-999")
    assert not inc.tried


def test_neglect_drops_levels_to_floor_then_recovers(clock):
    shift, inc = broken(clock)
    level = shift.levels[inc.equipment_id]
    run(shift, clock, GRACE)
    assert level == BASE
    run(shift, clock, 10)
    assert level["availability"] == pytest.approx(87) and level["quality"] == pytest.approx(96.5)
    run(shift, clock, 600)
    assert level == FLOOR
    assert [x["state"] for x in shift.inspect(inc.equipment_id)["levels"]] == ["low", "low"]
    shift.act(inc.incident_id, inc.cause)
    clock.t += 1
    shift.sync()
    assert level["availability"] == FLOOR["availability"] + 4


def test_machine_under_repair_has_no_incident(clock):
    shift, inc = broken(clock)
    run(shift, clock, 1, down=[inc.equipment_id])
    assert inc.equipment_id not in shift.incidents
    run(shift, clock, 300, down=EQUIPMENT_IDS)
    assert shift.incidents == {} and not shift.state(EQUIPMENT_IDS)["equipment"]["EQ-001"]["available"]
    with pytest.raises(GameError, match="수리 중"):
        shift.inspect("EQ-001", EQUIPMENT_IDS)


def test_field_does_not_change_the_30_day_game(clock):
    games = SoloGames(clock=clock)
    a, b = games.new(5)["id"], games.new(5)["id"]
    decision = {"production": {eq: 80 for eq in EQUIPMENT_IDS}, "inspection": "sample"}
    for _ in range(5):
        for _ in range(60):
            clock.t += 1
            games.field(a)
        assert games.decide(a, decision) == games.decide(b, decision)


def test_field_needs_running_game(clock):
    games = SoloGames(max_games=1, clock=clock)
    first = games.new(1)["id"]
    second = games.new(2)["id"]
    with pytest.raises(KeyError):
        games.field(first)
    assert list(games.shifts) == [] or first not in games.shifts
    while not games.decide(second, {})["done"]:
        pass
    with pytest.raises(GameError):
        games.field(second)
