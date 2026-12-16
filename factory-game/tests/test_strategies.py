"""기준 전략과 비교 도구 검증"""
import json
from statistics import mean

import pytest

from play import SEED_SETS, compare, play
from strategies import STRATEGIES


@pytest.mark.parametrize("name", STRATEGIES)
def test_strategy_never_makes_an_invalid_decision(name):
    for seed in range(1, 16):
        game = play(STRATEGIES[name](), seed)   # 규칙에 어긋나면 InvalidDecision이 난다
        assert game["summary"]["bankrupt"] or len(game["days"]) == 30
        json.dumps(game)


def test_scores_are_pinned():
    """게임 규칙이 바뀌면 이전 결과와 비교할 수 없다. 이 값이 달라지면 모든 전략을 다시 돌려야 한다."""
    scores = {name: [play(cls(), seed)["summary"]["profit"] for seed in (1, 2, 3)] for name, cls in STRATEGIES.items()}
    assert scores == PINNED


def test_planned_strategies_beat_max_run():
    means = {name: mean(play(cls(), s)["summary"]["profit"] for s in range(1, 11)) for name, cls in STRATEGIES.items()}
    assert means["max_run"] < means["scheduled"] < means["condition"]


def test_seed_sets_do_not_overlap():
    assert not set(SEED_SETS["dev"]) & set(SEED_SETS["test"])


def test_compare_counts_wins_on_the_same_seed():
    def game(profit):
        return {"summary": {"profit": profit, "orders_on_time": 3, "orders_late": 1, "bankrupt": False,
                            "breakdowns": 1, "maintenances": 2}}

    rows = compare({"a": [game(10), game(20)], "b": [game(15), game(5)]})
    assert rows[1]["wins_vs_first"] == 1 and rows[1]["profit_mean"] == 10 and rows[1]["on_time_rate"] == 0.75


PINNED = {"max_run": [-4754150, -8069700, -7153900], "scheduled": [8103000, 8407550, 11159800], "condition": [9441850, 7900900, 11311500]}
