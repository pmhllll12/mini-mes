"""사람이 하는 판: 라이벌의 미래와 숨은 값을 보내지 않고, 오래된 판부터 지운다."""
import json

import pytest

from solo import GameError, SoloGames, rival_run


def test_full_game_reveals_rival_only_as_days_pass():
    games = SoloGames()
    state = games.new(1)
    assert state["rival_cash"] == [] and "rival_profit" not in state and state["today"]["day"] == 1
    for day in range(1, 31):
        out = games.decide(state["id"], {})
        assert len(out["rival_cash"]) == day
        assert "wear\"" not in json.dumps(out)
        if out["done"]:
            break
    assert out["done"] and "today" not in out
    assert out["rival_profit"] == rival_run(1)[1] and "profit" in out["summary"]
    again = games.state(state["id"])
    assert again["done"] and len(again["history"]) == day
    with pytest.raises(GameError):
        games.decide(state["id"], {})


def test_stage_must_be_dev_seed():
    for bad in (0, 31, 1001, "1", None, True):
        with pytest.raises(GameError):
            SoloGames().new(bad)


def test_oldest_idle_game_is_dropped():
    games = SoloGames(max_games=2)
    a, b = games.new(1)["id"], games.new(2)["id"]
    games.state(a)                         # a를 방금 봤으므로 b가 더 오래 쉰 판
    games.new(3)
    assert games.state(a)["seed"] == 1
    with pytest.raises(KeyError):
        games.state(b)
