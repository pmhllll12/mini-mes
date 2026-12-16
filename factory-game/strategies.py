"""
LLM 없이 정해진 규칙으로만 결정하는 기준 전략. 관측(observe)과 공개 규칙(rules)만 본다.

- max_run: 고장 나면 고치고 항상 최대로 생산, 주문은 모두 수락 (가장 단순한 기준선)
- scheduled: 날짜를 정해 정비하고, 납기를 맞출 수 있는 주문만 수락
- condition: 열화 경보·진동을 보고 정비하고, 검사 결과에 따라 검사 강도를 바꿈 (LLM이 넘어야 할 기준선)
"""
from engine import Decision

SAFETY = 0.85              # 설비 능력 중 납기 약속에 쓰는 비율 (고장·정비·불량 여유)
NO_SERVICE_LAST_DAYS = 3   # 게임 끝 무렵 정비는 회수하지 못한다


class MaxRun:
    name = "max_run"
    material_days = 4

    def decide(self, obs: dict, rules: dict) -> Decision:
        cap = rules["capacity_per_day"]
        running = [eq for eq, e in obs["equipment"].items() if e["available"]]
        target = self.material_days * cap * len(obs["equipment"])
        return Decision(
            production={eq: cap for eq in running},
            accept_orders=tuple(o["order_id"] for o in obs["new_orders"]),
            buy_material=_buy(obs, rules, target),
            note="항상 최대 생산, 고장 나면 수리",
        )


class _Planned:
    """주문을 보고 필요한 만큼 생산하는 전략의 공통 부분. 정비·검사 판단만 하위 클래스가 정한다."""

    def decide(self, obs: dict, rules: dict) -> Decision:
        service = self._pick_service(obs) if obs["days_left"] > NO_SERVICE_LAST_DAYS else ()
        running = [eq for eq, e in obs["equipment"].items() if e["available"] and eq not in service]
        accepted = self._pick_orders(obs, rules, len(running))
        ids = {o["order_id"] for o in accepted}
        backlog = sum(o["remaining"] for o in obs["open_orders"]) + sum(o["qty"] for o in accepted)

        cap = rules["capacity_per_day"]
        need = max(0, round(backlog * 1.05) - obs["product_stock"])   # 불량으로 빠질 몫 5%
        if obs["days_left"] > 5:
            need += cap                                                # 다음 주문에 대비한 재고
        per_machine = min(cap, -(-need // len(running))) if running else 0

        daily = cap * len(obs["equipment"])
        target = min(need + daily * 3, daily * max(0, obs["days_left"] - rules["material_lead_days"]))
        if obs["days_left"] <= rules["material_lead_days"] + 3:
            target = need
        return Decision(
            production={eq: per_machine for eq in running},
            maintenance=service,
            inspection=self._pick_inspection(obs),
            accept_orders=tuple(o["order_id"] for o in obs["new_orders"] if o["order_id"] in ids),
            buy_material=_buy(obs, rules, target),
            note=f"정비 {', '.join(service) or '없음'}, 주문 {len(ids)}/{len(obs['new_orders'])}건 수락",
        )

    def _pick_orders(self, obs: dict, rules: dict, running_today: int) -> list:
        """비싼 주문부터, 이미 받은 주문까지 모두 납기에 맞출 수 있을 때만 받는다."""
        cap = rules["capacity_per_day"] * SAFETY
        committed = [(o["due_day"], o["remaining"]) for o in obs["open_orders"]]
        accepted = []
        for order in sorted(obs["new_orders"], key=lambda o: -o["unit_price"]):
            trial = sorted(committed + [(order["due_day"], order["qty"])])
            total, ok = 0, True
            for due, qty in trial:
                total += qty
                later_days = due - obs["day"]
                supply = obs["product_stock"] + cap * (running_today + later_days * len(obs["equipment"]))
                ok = ok and total <= supply
            if ok:
                committed = trial
                accepted.append(order)
        return accepted


class Scheduled(_Planned):
    name = "scheduled"
    interval_days = 10

    def _pick_service(self, obs: dict) -> tuple:
        due = [(e["days_since_service"], eq) for eq, e in obs["equipment"].items()
               if e["available"] and e["days_since_service"] >= self.interval_days]
        return (max(due)[1],) if due else ()   # 하루에 한 대씩

    def _pick_inspection(self, obs: dict) -> str:
        return "sample"


class ConditionBased(_Planned):
    name = "condition"
    # 연습용 시드 30개에서 고른 값 (진동 3.5~6.0 x 불량률 3·5·8%). 기준선이 약하면 LLM이 쉽게 이긴 것처럼 보인다
    vibration_limit = 4.5
    defect_limit = 0.03

    def _pick_service(self, obs: dict) -> tuple:
        worn = [(e["last_report"]["vibration"], eq) for eq, e in obs["equipment"].items()
                if e["available"] and e["last_report"]
                and (e["wear_alarm"] or e["last_report"]["vibration"] > self.vibration_limit)]
        return (max(worn)[1],) if worn else ()

    def _pick_inspection(self, obs: dict) -> str:
        reports = [e["last_report"] for e in obs["equipment"].values() if e["last_report"]]
        inspected = sum(r["inspected"] for r in reports)
        found = sum(r["defects_found"] for r in reports)
        return "full" if inspected and found / inspected > self.defect_limit else "sample"


def _buy(obs: dict, rules: dict, target: int) -> int:
    """자재(입고 예정 포함)를 target까지 채운다. 끝나기 전에 도착하지 않을 발주는 하지 않는다."""
    lead = rules["material_lead_days"] + (rules["material_delay_days"] if obs["supplier_delay_until"] else 0)
    if obs["day"] + lead > rules["days"]:
        return 0
    have = obs["material"] + sum(t["qty"] for t in obs["material_in_transit"])
    return max(0, min(target - have, rules["max_material_order"], obs["cash"] // rules["material_cost"]))


STRATEGIES = {s.name: s for s in (MaxRun, Scheduled, ConditionBased)}
