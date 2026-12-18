import json

import pytest

from session import GameError, GameSession
from strategies import STRATEGIES


def play_rule(session, seed=1):
    """기준 전략의 결정을 세션으로 보내 한 판을 끝까지 둔다"""
    strategy, out = STRATEGIES["condition"](), session.new_game(seed=seed, player="test")
    rules, today = out["rules"], out["today"]
    while True:
        d = strategy.decide(today, rules)
        out = session.decide_day({**d.__dict__, "maintenance": list(d.maintenance), "accept_orders": list(d.accept_orders)})
        if out["done"]:
            return out
        today = out["today"]


def test_same_score_as_engine(tmp_path):
    from play import play
    out = play_rule(GameSession(tmp_path))
    assert out["summary"]["profit"] == play(STRATEGIES["condition"](), 1)["summary"]["profit"]


def test_finished_game_is_saved_for_replay(tmp_path):
    from replay import load_runs
    out = play_rule(GameSession(tmp_path))
    saved = json.loads((tmp_path / "mcp_test-1.json").read_text(encoding="utf-8"))
    assert out["log"].endswith("mcp_test-1.json")
    assert saved["strategy"] == "mcp_test" and len(saved["days"]) == 30
    assert load_runs(tmp_path)[0]["summary"] == out["summary"]


def test_invalid_decision_keeps_state():
    s = GameSession()
    s.new_game(seed=2)
    with pytest.raises(GameError, match="EQ-009"):
        s.decide_day({"production": {"EQ-009": 10}})
    with pytest.raises(GameError, match="알 수 없는 필드"):
        s.decide_day({"produce": {}})
    assert s.get_status()["today"]["day"] == 1
    assert s.decide_day({})["today"]["day"] == 2


def test_needs_game_and_dev_seed():
    s = GameSession()
    with pytest.raises(GameError, match="new_game"):
        s.get_status()
    with pytest.raises(GameError, match="연습용"):
        s.new_game(seed=1001)
    with pytest.raises(GameError, match="player"):
        s.new_game(player="../team2")
    assert s.new_game()["today"]["day"] == 1
    assert s.player == "mcp"


def test_history_and_end_of_game(tmp_path):
    s = GameSession(tmp_path)
    s.new_game(seed=3)
    for _ in range(3):
        s.decide_day({"note": "쉬는 날"})
    assert [d["day"] for d in s.get_history(2)["days"]] == [2, 3]
    play_rule(s, seed=3)
    assert s.get_status()["done"] is True
    with pytest.raises(GameError, match="끝난"):
        s.decide_day({})
