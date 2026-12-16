"""게임 엔진 규칙 검증. DB·네트워크·LLM 없이 실행된다."""
import json

import pytest

from engine import EQUIPMENT_IDS, Config, Decision, FactoryGame, HiddenConfig, InvalidDecision

# 돌발 상황이 없는 공장 (계산을 손으로 확인하기 위한 설정)
CALM = HiddenConfig(wear_per_day=0, wear_shock_prob=0, breakdown_base=0, breakdown_wear=0, slowdown=0, defect_base=0,
                    defect_wear=0, defect_spike_prob=0, rush_order_prob=0, supplier_delay_prob=0)


def max_production(game):
    return {eq: 100 for eq, e in game.observe()["equipment"].items() if e["available"]}


def finish(game, decide=lambda g: Decision()):
    results = []
    while not game.done:
        results.append(game.step(decide(game)))
    return results


def test_same_seed_and_decisions_give_same_game():
    def run():
        game = FactoryGame(5)
        return finish(game, lambda g: Decision(production=max_production(g), inspection="sample")), game.summary()

    assert run() == run()


def test_orders_and_supplier_delay_do_not_depend_on_decisions():
    """같은 시드면 전략이 달라도 같은 주문·공급 지연을 만난다"""
    idle, busy = FactoryGame(3), FactoryGame(3)
    while not idle.done and not busy.done:
        a, b = idle.observe(), busy.observe()
        assert a["new_orders"] == b["new_orders"]
        assert a["supplier_delay_until"] == b["supplier_delay_until"]
        idle.step(Decision())
        busy.step(Decision(production=max_production(busy), inspection="full"))


def test_seeds_differ():
    assert FactoryGame(1).observe()["new_orders"] != FactoryGame(2).observe()["new_orders"]


def test_observation_is_json_and_hides_process_state():
    game = FactoryGame(1)
    game.step(Decision(production=max_production(game), inspection="sample"))
    text = json.dumps({"obs": game.observe(), "rules": game.rules()})
    for hidden in ('"wear"', "wear_per_day", "breakdown", "defect_rate", "spike", "claim_qty"):
        assert hidden not in text


def test_quality_is_unknown_without_inspection():
    game = FactoryGame(1)
    game.step(Decision(production={"EQ-001": 50}))
    assert game.observe()["equipment"]["EQ-001"]["last_report"]["oee"] is None


@pytest.mark.parametrize("bad, message", [
    (Decision(production={"EQ-009": 10}), "없는 설비"),
    (Decision(production={"EQ-001": 101}), "0~100"),
    (Decision(production={"EQ-001": -1}), "0~100"),
    (Decision(production={"EQ-001": 1.5}), "0~100"),
    (Decision(production={"EQ-001": 10}, maintenance=("EQ-001",)), "같은 날"),
    (Decision(maintenance=("EQ-001", "EQ-001")), "중복"),
    (Decision(inspection="maybe"), "inspection"),
    (Decision(accept_orders=("D99-1",)), "없는 ID"),
    (Decision(buy_material=2001), "buy_material"),
])
def test_invalid_decision_is_rejected_without_side_effects(bad, message):
    game = FactoryGame(1)
    before = game.observe()
    with pytest.raises(InvalidDecision, match=message):
        game.step(bad)
    assert game.observe() == before and game.ledger == {}


def test_invalid_decision_reports_every_error():
    with pytest.raises(InvalidDecision) as e:
        FactoryGame(1).step(Decision(production={"EQ-001": 500}, inspection="x", buy_material=-1))
    assert len(e.value.errors) == 3


def test_cannot_buy_more_material_than_cash():
    with pytest.raises(InvalidDecision, match="살 수 없습니다"):
        FactoryGame(1, Config(start_cash=1_000)).step(Decision(buy_material=1))


def test_from_dict():
    d = Decision.from_dict({"production": {"EQ-001": 10}, "maintenance": ["EQ-002"], "note": "이유"})
    assert d.maintenance == ("EQ-002",)
    for bad in ([], {"produce": {}}, {"maintenance": "EQ-001"}):
        with pytest.raises(InvalidDecision):
            Decision.from_dict(bad)


def test_money_for_one_calm_day():
    game = FactoryGame(1, hidden=CALM)
    order = max(game.observe()["new_orders"], key=lambda o: o["qty"])
    result = game.step(Decision(production={eq: 10 for eq in EQUIPMENT_IDS}, inspection="full",
                                accept_orders=(order["order_id"],), buy_material=5))
    assert result["money"] == {
        "material": -5 * 4_000, "processing": -30 * 500, "inspection": -30 * 1_000,
        "revenue": 30 * order["unit_price"], "holding": -570 * 50, "fixed": -700_000,
    }
    assert game.observe()["open_orders"][0]["remaining"] == order["qty"] - 30


def test_cash_matches_ledger_and_units_are_conserved():
    for seed in range(1, 11):
        game, bought = FactoryGame(seed), 0

        def decide(g):
            nonlocal bought
            buy = min(300, max(0, g.cash) // 4_000)
            bought += buy
            return Decision(production=max_production(g), inspection="sample", buy_material=buy,
                            accept_orders=tuple(o["order_id"] for o in g.observe()["new_orders"]))

        results = finish(game, decide)
        s = game.summary()
        assert s["final_cash"] == 10_000_000 + sum(s["ledger"].values())
        assert s["profit"] == s["final_cash"] + s["salvage"] - 10_000_000 - 600 * 4_000
        in_transit = sum(q for _, q in game.in_transit)
        assert 600 + bought == game.material + in_transit + s["produced"]
        assert sum(r["shipped"] for r in results) + game.stock <= s["produced"]
        assert s["orders_accepted"] == s["orders_on_time"] + s["orders_late"] + len(game.open_orders)
        assert s["bankrupt"] or not game.open_orders   # 끝까지 갔으면 모든 주문이 정산돼 있다


def test_late_order_is_charged_once_and_closed():
    game = FactoryGame(1, hidden=CALM)
    order = game.observe()["new_orders"][0]
    game.step(Decision(accept_orders=(order["order_id"],)))
    results = finish(game)
    late = [(r["day"], e) for r in results for e in r["events"] if e["type"] == "order_late"]
    assert late == [(order["due_day"], {"type": "order_late", "order_id": order["order_id"],
                                        "short_qty": order["qty"]})]
    assert game.ledger["late_penalty"] == -order["qty"] * order["late_penalty"]


def test_material_lead_time_and_supplier_delay():
    normal = FactoryGame(1, hidden=CALM)
    normal.step(Decision(buy_material=10))
    assert normal.observe()["material_in_transit"] == [{"arrive_day": 3, "qty": 10}]
    normal.step(Decision())
    assert normal.observe()["material"] == 610

    delayed = FactoryGame(1, hidden=HiddenConfig(supplier_delay_prob=1.0))
    assert delayed.observe()["supplier_delay_until"] == 3
    delayed.step(Decision(buy_material=10))
    assert delayed.observe()["material_in_transit"] == [{"arrive_day": 5, "qty": 10}]


def test_breakdown_stops_machine_for_repair_days():
    game = FactoryGame(1, hidden=HiddenConfig(breakdown_base=1.0))
    result = game.step(Decision(production={"EQ-001": 100}))
    assert result["events"][0] == {"type": "breakdown", "equipment_id": "EQ-001", "back_on_day": 4}
    assert result["produced"]["EQ-001"] <= 50
    for _ in (2, 3):
        assert not game.observe()["equipment"]["EQ-001"]["available"]
        with pytest.raises(InvalidDecision, match="수리 중"):
            game.step(Decision(production={"EQ-001": 1}))
        with pytest.raises(InvalidDecision, match="수리 중"):
            game.step(Decision(maintenance=("EQ-001",)))
        game.step(Decision())
    assert game.observe()["equipment"]["EQ-001"]["available"]


def test_maintenance_lowers_wear_and_costs_the_day():
    game = FactoryGame(1)
    game.machines["EQ-002"].wear = 0.8
    result = game.step(Decision(maintenance=("EQ-002",)))
    assert result["produced"]["EQ-002"] == 0 and result["money"]["maintenance"] == -300_000
    assert game.machines["EQ-002"].wear < 0.1


def test_full_inspection_stops_most_claims():
    def claims(inspection):
        total = 0
        for seed in range(1, 6):
            game = FactoryGame(seed)
            finish(game, lambda g: Decision(
                production=max_production(g), inspection=inspection, buy_material=min(300, max(0, g.cash) // 4_000),
                accept_orders=tuple(o["order_id"] for o in g.observe()["new_orders"])))
            total += game.summary()["claims"]
        return total

    assert claims("full") < claims("none") * 0.2


def test_bankruptcy_ends_the_game():
    game = FactoryGame(1, Config(start_cash=1_000_000))
    results = finish(game)
    assert game.summary()["bankrupt"] and results[-1]["events"][-1] == {"type": "bankrupt"}
    assert game.summary()["days_played"] == 2
    with pytest.raises(RuntimeError):
        game.step(Decision())


def test_orders_are_always_due_within_the_game():
    for seed in range(1, 21):
        game = FactoryGame(seed)
        for day in range(1, 31):
            assert all(day <= o.due_day <= 30 and o.qty > 0 for o in game._orders_for(day))
