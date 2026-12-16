"""
LLM이 결정하는 전략. 규칙 기반 전략과 똑같이 관측(observe)과 공개 규칙(rules)만 본다.

- single: 에이전트 하나가 매일 모든 결정을 내린다
- team: 생산·품질·설비 담당이 각자 맡은 정보만 보고 의견을 내고, 총괄이 의견을 모아 결정한다.
- team2: team에 협업 규칙 두 가지를 더한다. (1) 설비 담당이 "오늘 꼭 정비"로 지정한 설비는 총괄이 미룰 수 없다
  (2) 납기를 맞출 수 있는 주문은 코드로 계산해 생산 담당과 총괄에게 준다 (기준 전략과 같은 계산식)
  회의는 하루 한 번(담당 의견 1회 → 총괄 결정)으로 끝낸다. 담당끼리 되묻지 않으므로 호출 수가 정해져 있다

기준 전략을 맞추며 알게 된 값(정비 기준 진동 등)은 프롬프트에 넣지 않는다.
"""
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from engine import EQUIPMENT_IDS, INSPECTION_RATE, Decision, InvalidDecision
from strategies import SAFETY, feasible_orders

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
        self.last_analysis, self.last_opinions, self.last_enforced = "", {}, []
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


OPINION_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["findings", "recommendation", "risk"],
    "properties": {
        "findings": {"type": "string", "description": "맡은 정보에서 읽은 사실과 계산 (숫자 포함, 4문장 이내)"},
        "recommendation": {"type": "string", "description": "오늘 권하는 결정. 설비 ID·주문 ID·수량을 분명히"},
        "risk": {"type": "string", "description": "권고대로 하지 않을 때 또는 권고가 틀렸을 때의 손해 한 문장"},
    },
}

ROLES = {
    "production": "생산·영업 담당입니다. 어떤 주문을 받을지, 설비별로 몇 개를 만들지, 자재를 몇 개 살지 권고하세요. "
                  "이미 받은 주문과 새 주문을 합쳐 납기까지 만들 수 있는지 숫자로 따지세요. "
                  "설비 마모와 품질은 다른 담당이 봅니다.",
    "quality": "품질 담당입니다. 오늘의 검사 강도(none/sample/full)를 권고하세요. "
               "검사 결과로 설비별 불량률을 추정하고 검사비와 클레임 손해를 비교하세요. "
               "불량이 갑자기 늘어난 설비가 있으면 알리세요.",
    "maintenance": "설비 담당입니다. 오늘 정비할 설비가 있는지 권고하세요. "
                   "진동과 사이클타임의 추세로 마모를 추정하고, 지금 정비하는 비용과 고장 났을 때의 손해를 비교하세요. "
                   "여러 대가 동시에 멈추지 않도록 순서도 제안하세요.",
}

CEO_PROMPT = GAME_GUIDE + """
당신은 총괄입니다. 생산·품질·설비 담당의 의견을 듣고 오늘의 생산량, 정비, 검사 강도, 주문 수락, 자재 발주를 최종 결정하세요.
담당은 자기 분야만 봅니다. 의견이 부딪치면(예: 정비할 설비로 생산하자는 권고) 이익을 기준으로 조정하고, 근거가 약한 권고는 따르지 않아도 됩니다."""


class TeamAgent(LLMStrategy):
    name = "team"
    roles, schemas, ceo_prompt = ROLES, {}, CEO_PROMPT

    def _ask(self, obs: dict, rules: dict, errors) -> Decision:
        guide = GAME_GUIDE.format(**rules)
        if not errors:   # 결정을 고쳐 낼 때는 담당 의견을 다시 묻지 않는다
            views = self._role_views(obs, rules)
            with ThreadPoolExecutor(len(self.roles)) as pool:
                jobs = {role: pool.submit(self._call, f"{guide}\n당신은 {text}", views[role],
                                          self.schemas.get(role, OPINION_SCHEMA))
                        for role, text in self.roles.items()}
                self.last_opinions = {role: job.result() for role, job in jobs.items()}
        recent = [{k: h[k] for k in ("day", "day_profit", "events")} for h in self.history[-HISTORY_DAYS:]]
        user = "\n".join([_today(obs), f"## 최근 손익 {json.dumps(recent, ensure_ascii=False)}", "## 담당 의견",
                          *(f"[{role}] {json.dumps(o, ensure_ascii=False)}" for role, o in self.last_opinions.items()),
                          *self._extra_facts(obs, rules)])
        return self._decision(self.ceo_prompt.format(**rules), user, errors)

    def _extra_facts(self, obs: dict, rules: dict) -> list:
        return []

    def _role_views(self, obs: dict, rules: dict) -> dict:
        """담당마다 필요한 정보만 준다."""
        def part(*keys) -> str:
            return json.dumps({k: obs[k] for k in keys}, ensure_ascii=False)

        def recent(*keys) -> str:
            return json.dumps([{k: h[k] for k in ("day", *keys)} for h in self.history[-HISTORY_DAYS:]],
                              ensure_ascii=False)

        head = f"## {obs['day']}일차, 오늘 포함 {obs['days_left']}일 남음"
        status = json.dumps({eq: {k: e[k] for k in ("available", "back_on_day", "days_since_service", "wear_alarm")}
                             for eq, e in obs["equipment"].items()}, ensure_ascii=False)
        sensors = f"## 설비별 센서·검사 기록\n{json.dumps(self._sensors(), ensure_ascii=False)}"
        stock = part("cash", "material", "material_in_transit", "supplier_delay_until", "product_stock")
        return {
            "production": f"{head}\n{stock}\n{part('new_orders', 'open_orders')}\n## 설비 상태\n{status}\n"
                          f"## 최근 생산·출하\n{recent('produced', 'shipped')}",
            "quality": f"{head}\n{sensors}\n## 최근 검사·출하·사건\n{recent('inspection', 'shipped', 'events')}",
            "maintenance": f"{head}\n## 설비 상태\n{status}\n{sensors}\n## 최근 정비·사건\n"
                           f"{recent('maintenance', 'events')}\n## 진행 중인 주문\n{part('open_orders')}",
        }


MUST_SERVICE_SCHEMA = {
    **OPINION_SCHEMA,
    "required": [*OPINION_SCHEMA["required"], "must_service"],
    "properties": {
        **OPINION_SCHEMA["properties"],
        "must_service": {"type": "array", "items": {"type": "string", "enum": list(EQUIPMENT_IDS)}, "maxItems": 1,
                         "description": "오늘 반드시 정비할 설비 1대. 없으면 빈 배열"},
    },
}

TEAM2_ROLES = {
    **ROLES,
    "production": ROLES["production"] + " 납기 계산기는 정비·고장 여유를 두고 계산한 값입니다. "
                                        "계산기가 어렵다고 한 주문을 권하려면 위약금까지 따져 이유를 대세요.",
    "maintenance": ROLES["maintenance"] + " 오늘 미루면 손해가 더 크다고 판단한 설비는 must_service에 넣으세요. "
                                          "여기에 넣은 설비는 총괄이 미룰 수 없으니, 멈추는 하루의 생산 손실보다 "
                                          "고장 위험이 클 때만 쓰고 확실하지 않으면 비워 두세요.",
}

TEAM2_CEO_PROMPT = CEO_PROMPT + """

협업 규칙
- 설비 담당이 must_service로 지정한 설비는 오늘 반드시 정비합니다(생산량 0). 생산이 급하다는 이유로 미룰 수 없습니다.
- 납기 계산기가 어렵다고 한 주문은 위약금을 내고도 이익이 남는 이유가 분명할 때만 받으세요."""


class TeamAgentV2(TeamAgent):
    name = "team2"
    roles, ceo_prompt = TEAM2_ROLES, TEAM2_CEO_PROMPT
    schemas = {"maintenance": MUST_SERVICE_SCHEMA}

    def _must_service(self, obs: dict) -> list:
        wanted = self.last_opinions.get("maintenance", {}).get("must_service", [])
        return [eq for eq in wanted if eq in obs["equipment"] and obs["equipment"][eq]["available"]]

    def _delivery_check(self, obs: dict, rules: dict, service: list) -> str:
        running = sum(e["available"] and eq not in service for eq, e in obs["equipment"].items())
        ok = [o["order_id"] for o in feasible_orders(obs, rules, running)]
        hard = [o["order_id"] for o in obs["new_orders"] if o["order_id"] not in ok]
        return (f"## 납기 계산기 (설비 능력의 {SAFETY:.0%}로 계산, 단가가 높은 주문부터)\n"
                f"받아도 모든 납기를 맞출 수 있는 새 주문: {', '.join(ok) or '없음'} / 어려운 주문: {', '.join(hard) or '없음'}")

    def _role_views(self, obs: dict, rules: dict) -> dict:
        views = super()._role_views(obs, rules)
        views["production"] += "\n" + self._delivery_check(obs, rules, [])
        return views

    def _extra_facts(self, obs: dict, rules: dict) -> list:
        return [self._delivery_check(obs, rules, self._must_service(obs))]

    def _ask(self, obs: dict, rules: dict, errors) -> Decision:
        """총괄이 협업 규칙을 어기면 코드가 바로잡고 last_enforced에 남긴다."""
        decision = super()._ask(obs, rules, errors)
        self.last_enforced = [eq for eq in self._must_service(obs) if eq not in decision.maintenance]
        if not self.last_enforced:
            return decision
        return replace(decision, maintenance=(*decision.maintenance, *self.last_enforced),
                       production={eq: 0 if eq in self.last_enforced else qty
                                   for eq, qty in decision.production.items()})


AGENTS = {a.name: a for a in (SingleAgent, TeamAgent, TeamAgentV2)}
