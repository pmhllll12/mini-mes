import pytest

from live import League, token_hash
from session import GameError
from strategies import STRATEGIES


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def league(tmp_path=None, **kw):
    return League(seed=1, day_seconds=60, clock=Clock(), state_file=tmp_path and tmp_path / "state.json",
                  log_dir=tmp_path, **kw)


def as_dict(d):
    return {**d.__dict__, "maintenance": list(d.maintenance), "accept_orders": list(d.accept_orders)}


def test_rule_player_scores_like_engine(tmp_path):
    lg, rule = league(tmp_path), STRATEGIES["condition"]()
    p = lg.player(lg.join("규칙 따라하기"))
    rules = p.game.rules()
    while not p.game.done:
        lg.submit(p, as_dict(rule.decide(p.game.observe(), rules)))
        lg.tick()
    assert p.best == lg.bots["condition"]["profit"]
    assert (tmp_path / f"live_{token_hash('규칙 따라하기')[:8]}-1.json").exists()
    assert lg.leaderboard()[0]["best"] >= p.best


def test_no_decision_means_rest_day():
    lg = league()
    p = lg.player(lg.join("느린 AI"))
    lg.tick()
    assert p.days[0]["decision"]["production"] == {} and sum(p.days[0]["result"]["produced"].values()) == 0
    assert lg.status(p)["today"]["day"] == 2


def test_submit_validates_and_can_be_replaced():
    lg = league()
    p = lg.player(lg.join("민호"))
    with pytest.raises(GameError, match="EQ-009"):
        lg.submit(p, {"production": {"EQ-009": 1}})
    lg.submit(p, {"production": {"EQ-001": 10}})
    lg.submit(p, {"production": {"EQ-001": 50}, "note": "바꿈"})
    lg.tick()
    assert p.days[0]["decision"]["production"] == {"EQ-001": 50}


def test_join_rules():
    lg = league(max_players=1)
    token = lg.join("하나")
    assert token.startswith("fg_") and token_hash(token) in lg.players and token not in str(lg.snapshot())
    for name, msg in [("하나", "이미 있는"), ("둘째", "가득"), ("x", "2~16자")]:
        with pytest.raises(GameError, match=msg):
            lg.join(name)
    with pytest.raises(GameError, match="이미 있는"):
        league().join("센서 규칙")
    with pytest.raises(GameError, match="토큰"):
        lg.player("fg_wrong")


def test_state_survives_restart(tmp_path):
    lg = league(tmp_path)
    token = lg.join("재시작")
    p = lg.player(token)
    for qty in (40, 60, 80):
        lg.submit(p, {"production": {"EQ-002": qty}})
        lg.tick()
    lg.submit(p, {"production": {"EQ-003": 30}})
    again = league(tmp_path)
    q = again.player(token)
    assert q.game.observe() == p.game.observe() and q.game.cash == p.game.cash
    assert q.pending.production == {"EQ-003": 30} and again.tick_count == 3


def test_restart_keeps_best():
    lg = league()
    p = lg.player(lg.join("다시"))
    for _ in range(30):
        lg.tick()
    best = p.best
    lg.restart(p)
    assert p.game.day == 1 and p.best == best and p.runs == 1
