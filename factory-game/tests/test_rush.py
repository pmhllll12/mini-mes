"""3분 출동: 시간, 점수, 연속, 종료 조건. 가상 플레이어로 난이도 순서도 확인한다."""
import random
import unicodedata

import pytest

from field import FieldShift
from field_store import FieldStore
from rush import DURATION, FAIL_AT, RETRY_POINTS, RULES_VERSION, SECOND_AT, STARS, RushShift
from session import GameError
from solo import SoloGames


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock()


def start(clock, seed=1):
    shift = RushShift(random.Random(seed), clock)
    shift.sync()
    return shift


def until_fault(shift, clock):
    while not shift.incidents:
        clock.t += 0.5
        shift.sync()
    inc = min(shift.incidents.values(), key=lambda i: i.started)
    shift.inspect(inc.equipment_id)
    return inc


def play(clock, seconds, accuracy, seed):
    """이상 하나에 seconds초를 쓰고 accuracy 확률로 한 번에 맞히는 가상 플레이어 (seconds가 None이면 방치)"""
    rng, shift, job, ready = random.Random(seed + 1000), start(clock, seed), None, 0.0
    while not shift.result:
        clock.t += 0.5
        shift.sync()
        if seconds is None or shift.result:
            continue
        if job not in shift.incidents.values():
            job = min(shift.incidents.values(), key=lambda i: i.started, default=None)
            ready = clock.t + seconds
        if job and clock.t >= ready:
            shift.inspect(job.equipment_id)
            wrong = [c for c in job.choices if c not in job.tried and c != job.cause]
            shift.act(job.incident_id, rng.choice(wrong) if wrong and rng.random() > accuracy else job.cause)
            ready = clock.t + 1.5
    return shift.result


def test_fast_and_first_try_scores_more(clock):
    shift = start(clock)
    inc = until_fault(shift, clock)
    quick = shift.act(inc.incident_id, inc.cause)
    inc = until_fault(shift, clock)
    for _ in range(9):
        clock.t += 1
        shift.sync()
    slow = shift.act(inc.incident_id, inc.cause)
    assert quick["points"] > slow["points"] > 100 and slow["combo"] == 2 and shift.multiplier() == 1.1
    assert shift.score == quick["points"] + slow["points"]


def test_wrong_answer_breaks_the_combo(clock):
    shift = start(clock)
    inc = until_fault(shift, clock)
    shift.act(inc.incident_id, inc.cause)
    inc = until_fault(shift, clock)
    before = shift.plant()
    assert not shift.act(inc.incident_id, next(c for c in inc.choices if c != inc.cause))["correct"]
    assert shift.combo == 0 and shift.plant() == pytest.approx(before - 5)
    assert shift.act(inc.incident_id, inc.cause)["points"] == RETRY_POINTS and shift.combo == 0


def test_multiplier_is_capped(clock):
    shift = start(clock)
    shift.combo = 50
    assert shift.multiplier() == 2.0


def test_two_faults_at_once_only_later(clock):
    shift, most = start(clock), {False: 0, True: 0}
    while not shift.result:
        clock.t += 0.5
        late = shift.now >= SECOND_AT
        shift.levels = {eq: {"availability": 95.0, "quality": 99.0} for eq in shift.levels}     # 끝나지 않게 붙잡아 둔다
        shift.sync()
        if not shift.result:
            most[late] = max(most[late], len(shift.incidents))
    assert most == {False: 1, True: 2} and shift.result["reason"] == "time"


def test_leaving_everything_ends_the_run(clock):
    out = play(clock, None, 0, 1)
    assert out["reason"] == "down" and out["plant"] <= FAIL_AT and clock.t < DURATION
    assert out["stars"] == out["score"] == out["bonus"] == out["solved"] == 0 and out["slowest"] is None and out["mttr_sec"] is None


def test_nothing_changes_after_the_end(clock):
    shift = start(clock)
    inc = until_fault(shift, clock)
    while not shift.result:
        clock.t += 1
        shift.sync()
    done = shift.state()
    clock.t += 30
    shift.sync()
    assert shift.state() == done and not shift.incidents
    with pytest.raises(GameError):
        shift.act(inc.incident_id, inc.cause)


def test_difficulty_order():
    """방치하면 지고, 찍기는 별 3개를 못 받고, 잘할수록 점수가 높다"""
    runs = {name: [play(Clock(), seconds, accuracy, s) for s in range(40)]
            for name, seconds, accuracy in [("guess", 6, 1 / 3), ("new", 12, .7), ("normal", 9, .85), ("good", 7, .95), ("best", 5, 1)]}
    middle = {name: sorted(r["score"] for r in rs)[20] for name, rs in runs.items()}
    assert middle["new"] < STARS[0] < middle["normal"] < STARS[1] < middle["good"] < middle["best"]
    assert max(r["stars"] for r in runs["guess"]) < 3 and middle["guess"] < STARS[0]
    assert sum(r["reason"] == "time" for r in runs["new"]) >= 20


def test_rush_is_separate_from_field_and_history(clock):
    games = SoloGames(clock=clock, store=FieldStore("http://127.0.0.1:9"))
    game = games.new(1)["id"]
    with pytest.raises(GameError):
        games.field(game, rush=True)
    before = games.state(game)
    assert games.rush_start(game)["rush"]["left_sec"] == DURATION
    shift = games.rushes[game]
    while not shift.incidents:
        clock.t += 1
        games.field(game, rush=True)
    [inc] = shift.incidents.values()
    seen = games.field(game, inc.equipment_id, rush=True)
    assert inc.cause not in str({k: v for k, v in seen.items() if k != "inspection"}) and "rush" not in games.field(game)
    assert games.field_act(game, inc.incident_id, inc.cause, rush=True)["rush"]["score"] > 0
    assert not games.store.pending and games.field_records(game)[1] == [] and games.state(game) == before
    games.rush_start(game)
    assert games.rushes[game] is not shift and type(games.shifts[game]) is FieldShift


def test_record_for_the_board(clock):
    games = SoloGames(clock=clock)
    game = games.new(1)["id"]
    with pytest.raises(GameError, match="기록이 없습니다"):
        games.rush_record(game, "공장장")
    assert games.rush_id(game) == games.field_records(game)[0]
    games.rush_start(game)
    with pytest.raises(GameError, match="끝난 뒤"):
        games.rush_record(game, "공장장")
    while not games.rushes[game].result:
        clock.t += 1
        games.field(game, rush=True)
    out, result = games.rush_record(game, unicodedata.normalize("NFD", "  공장장   1 ")), games.rushes[game].result          # 풀린 자모와 겹친 공백
    assert out["nickname"] == "공장장 1" and out["score"] == result["score"] and out["end_reason"] == result["reason"] == "down"
    assert out["rush_id"] == games.rush_id(game) != game and out["mttr_sec"] is None and out["rules_version"] == RULES_VERSION
    for bad in ("x", "<b>이름</b>", "가" * 17, None, 12):
        with pytest.raises(GameError, match="이름은"):
            games.rush_record(game, bad)
