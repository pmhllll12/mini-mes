"""
LLM이 결정하는 전략. 규칙 기반 전략과 똑같이 관측(observe)과 공개 규칙(rules)만 본다.

- single: 에이전트 하나가 매일 모든 결정을 내린다

기준 전략을 맞추며 알게 된 값(정비 기준 진동 등)은 프롬프트에 넣지 않는다.
"""
import json

from engine import EQUIPMENT_IDS, INSPECTION_RATE, Decision, InvalidDecision

MAX_TRIES = 3          # 규칙에 어긋난 결정을 고쳐 낼 기회 (첫 시도 포함)
HISTORY_DAYS = 7

_COUNT = {"type": "integer", "minimum": 0}
DECISION_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["analysis", "production", "maintenance", "inspection", "accept_orders", "buy_material", "note"],
    "properties": {
        "analysis": {"type": "string", "description": "설비 상태, 납기, 자재, 현금을 따져 본 판단 근거 (5문장 이내)"},
        "production": {"type": "object", "additionalProperties": False, "required": list(EQUIPMENT_IDS),
                       "properties": {eq: _COUNT for eq in EQUIPMENT_IDS}},
        "maintenance": {"type": "array", "items": {"type": "string", "enum": list(EQUIPMENT_IDS)}},
        "inspection": {"type": "string", "enum": list(INSPECTION_RATE)},
        "accept_orders": {"type": "array", "items": {"type": "string"}, "description": "new_orders 중 받을 order_id"},
        "buy_material": _COUNT,
        "note": {"type": "string", "description": "오늘 결정의 핵심 이유 한 문장"},
    },
}

GAME_GUIDE = """당신은 설비 3대로 한 가지 제품을 만드는 공장을 {days}일 동안 운영합니다. 목표는 마지막 날까지의 누적 이익을 최대로 만드는 것입니다.

하루 순서: 아침에 자재가 입고되고 새 주문이 들어온다 → 결정 → 정비·생산 → 검사 → 납기가 빠른 주문부터 자동 출하 → 납기가 된 주문 정산 → 고정비.

규칙 (금액은 원)
- 생산: 설비당 하루 최대 {capacity_per_day}개, 개당 가공비 {processing_cost}. 자재 1개로 1개를 만든다. 오늘 만든 제품은 오늘 출하할 수 있다.
- 마모: 생산할수록 설비가 닳는다. 닳을수록 사이클타임이 길어져 생산량이 줄고, 불량률과 고장 확률이 오른다. 가끔 이유 없이 급격히 닳는다. 마모도는 직접 볼 수 없고 진동(vibration)과 사이클타임으로 추측한다. 센서 값에는 잡음이 있다. wear_alarm은 최근 진동 평균이 높다는 경보다.
- 정비: 1대에 {maintenance_cost}. 그날 그 설비는 생산할 수 없고(생산량 0으로 적을 것) 마모가 거의 없어진다.
- 고장: 수리비 {repair_cost}. 그날 절반만 생산하고 이후 {repair_days}일 동안 멈춘다. 수리 중인 설비의 생산량은 0이어야 한다.
- 검사: none 0%, sample 20%, full 100%를 검사한다. 검사한 개수당 {inspection_cost}. 검사한 불량의 95%를 찾아 버린다. 못 찾은 불량이 출하되면 개당 클레임 {claim_cost}. 가끔 특정 설비의 불량률이 며칠 동안 오른다.
- 주문: 오늘 들어온 주문은 오늘만 받을 수 있고, 받지 않으면 사라진다. 출하한 만큼 단가를 받고, 납기일 출하까지 못 보낸 수량은 개당 late_penalty를 내고 주문이 끝난다.
- 자재: 개당 {material_cost}, 발주 즉시 현금이 나가고 {material_lead_days}일 뒤 아침에 입고된다. supplier_delay_until이 있으면 {material_delay_days}일 더 걸린다. 하루 최대 {max_material_order}개.
- 보관비: 하루에 자재 개당 {material_holding_cost}, 제품 개당 {product_holding_cost}. 고정비는 하루 {fixed_cost_per_day}.
- 게임이 끝나면 남은 자재는 개당 {material_salvage}, 제품은 개당 {product_salvage}로만 쳐준다. 원가보다 낮으므로 막판에는 재고를 줄인다.
- 현금이 0보다 작아지면 파산해 그날 게임이 끝난다.
"""

SINGLE_PROMPT = GAME_GUIDE + """
매일 생산량, 정비, 검사 강도, 주문 수락, 자재 발주를 모두 결정하세요. 이미 받은 주문과 새 주문을 합쳐 납기까지 만들 수 있는지 숫자로 따져 보고 정하세요."""


def _today(obs: dict) -> str:
    return (f"## 오늘 상황 ({obs['day']}일차, 오늘 포함 {obs['days_left']}일 남음)\n"
            + json.dumps({k: v for k, v in obs.items() if k not in ("day", "days_left")}, ensure_ascii=False))


class LLMStrategy:
    """하루 기록을 모으고, 규칙에 어긋난 결정은 이유를 알려 다시 받는다."""

    def __init__(self, llm, log=None):
        self.llm, self.log = llm, log or (lambda text: None)
        self.history, self.sensor_log, self.usage = [], [], []
        self.last_analysis = ""
        self.invalid_decisions = self.fallbacks = 0

    def decide(self, obs: dict, rules: dict, check) -> Decision:
        self._remember_sensors(obs)
        errors = None
        for _ in range(MAX_TRIES):
            try:
                decision = self._ask(obs, rules, errors)
                check(decision)
                return decision
            except InvalidDecision as e:
                self.invalid_decisions += 1
                errors = e.errors
        self.fallbacks += 1
        return Decision(note="유효한 결정을 받지 못해 하루 쉼")

    def record(self, obs: dict, decision: Decision, result: dict) -> None:
        """하루 결과를 다음 날 프롬프트에 쓸 기록으로 남긴다. 공개된 정보만 담는다."""
        self.history.append({
            "day": result["day"], "produced": result["produced"], "maintenance": list(decision.maintenance),
            "inspection": decision.inspection, "shipped": result["shipped"], "day_profit": result["day_profit"],
            "money": result["money"],
            "events": [e for e in result["events"] if e["type"] != "order_done"],
        })
        self.log(f"{result['day']:>2}일 손익 {result['day_profit']:>11,} 현금 {result['cash']:>11,}  {decision.note}")

    def stats(self) -> dict:
        total = {k: sum(u[k] for u in self.usage)
                 for k in ("calls", "seconds", "input_tokens", "output_tokens", "cost_usd")}
        return {**total, "seconds": round(total["seconds"], 1), "cost_usd": round(total["cost_usd"], 4),
                "invalid_decisions": self.invalid_decisions, "fallbacks": self.fallbacks}

    def _call(self, system: str, user: str, schema: dict) -> dict:
        data, usage = self.llm(system, user, schema)
        self.usage.append(usage)
        return data

    def _situation(self, obs: dict) -> str:
        return "\n".join([
            _today(obs),
            f"## 설비별 센서 기록 (최근 {HISTORY_DAYS}일, 생산한 날만)",
            json.dumps(self._sensors(), ensure_ascii=False),
            f"## 지난 {HISTORY_DAYS}일의 결정과 손익",
            *(json.dumps(h, ensure_ascii=False) for h in self.history[-HISTORY_DAYS:]),
        ])

    def _sensors(self) -> dict:
        sensors = {}
        for day in self.sensor_log:
            for eq, report in day.items():
                sensors.setdefault(eq, []).append(report)
        return sensors

    def _decision(self, system: str, user: str, errors) -> Decision:
        if errors:
            user += "\n## 방금 낸 결정이 거부된 이유 (고쳐서 다시 내세요)\n- " + "\n- ".join(errors)
        data = self._call(system, user, DECISION_SCHEMA)
        self.last_analysis = data.get("analysis", "")
        return Decision.from_dict({k: v for k, v in data.items() if k != "analysis"})

    def _remember_sensors(self, obs: dict) -> None:
        reports = {eq: e["last_report"] for eq, e in obs["equipment"].items() if e["last_report"]}
        if reports:
            self.sensor_log = (self.sensor_log + [{
                eq: {k: r[k] for k in ("day", "qty", "cycle_time_sec", "vibration", "inspected", "defects_found")}
                for eq, r in reports.items()}])[-HISTORY_DAYS:]


class SingleAgent(LLMStrategy):
    name = "single"

    def _ask(self, obs: dict, rules: dict, errors) -> Decision:
        return self._decision(SINGLE_PROMPT.format(**rules), self._situation(obs), errors)


AGENTS = {a.name: a for a in (SingleAgent,)}
