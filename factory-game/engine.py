"""
AI 공장장 게임 엔진 (LLM 없음, 표준 라이브러리만 사용)

설비 3대인 가상 공장을 30일 동안 운영한다. 매일 아침 observe()로 상황을 보고 step(Decision)으로 하루를 진행한다.
단가·비용·고장 확률은 모두 가상 값이다. 점수는 이 시뮬레이션 안의 이익이고 실제 절감액이 아니다.

- 같은 시드면 전략과 상관없이 같은 주문·돌발 상황·난수를 만난다 (날짜·설비·용도별로 난수 흐름을 나눔)
- 실제 마모도(wear)와 품질 급변은 observe()에 넣지 않는다. 잡음 섞인 센서 값과 검사 결과로 추측해야 한다
- 규칙에 어긋난 결정은 InvalidDecision으로 거부하고 게임 상태를 바꾸지 않는다
- 하루 순서: 자재 입고·주문 접수 → 결정 → 자재 발주 → 정비·생산 → 검사 → 출하 → 납기 정산 → 비용
"""
import random
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Tuple

EQUIPMENT_IDS = ("EQ-001", "EQ-002", "EQ-003")
INSPECTION_RATE = {"none": 0.0, "sample": 0.2, "full": 1.0}


@dataclass(frozen=True)
class Config:
    days: int = 30
    start_cash: int = 10_000_000
    start_material: int = 600
    # 생산
    capacity_per_day: int = 100          # 마모가 없을 때 설비 1대의 하루 최대 생산량
    planned_time_sec: int = 28_800
    processing_cost: int = 500           # 개당
    fixed_cost_per_day: int = 700_000
    # 자재
    material_cost: int = 4_000           # 제품 1개에 자재 1개
    material_lead_days: int = 2
    material_delay_days: int = 2         # 공급 지연 기간에 발주하면 더 걸리는 날
    material_holding_cost: int = 50      # 개당 하루
    max_material_order: int = 2_000
    # 정비·고장
    maintenance_cost: int = 300_000      # 계획 정비: 그날 생산 못 함
    repair_cost: int = 1_200_000         # 고장: 그날 절반 생산 후 repair_days 동안 정지
    repair_days: int = 2
    # 품질
    inspection_cost: int = 1_000         # 검사한 개수당
    detection_rate: float = 0.95
    claim_cost: int = 40_000             # 출하된 불량 1개당
    # 재고
    product_holding_cost: int = 100      # 개당 하루
    material_salvage: int = 2_000        # 게임 종료 때 남은 자재 1개의 가치
    product_salvage: int = 3_000


# 플레이어에게 공개하지 않는 공정 특성
@dataclass(frozen=True)
class HiddenConfig:
    wear_per_day: float = 0.045          # 최대로 돌렸을 때 하루 마모 (0.7~1.3배 변동)
    wear_after_service: float = 0.05
    wear_shock: float = 0.25
    wear_shock_prob: float = 0.03
    breakdown_base: float = 0.005
    breakdown_wear: float = 0.35         # 고장 확률 = base + 이 값 * wear^3 (생산량에 비례)
    slowdown: float = 0.35               # 사이클타임 증가 = 이 값 * wear^1.5
    defect_base: float = 0.015
    defect_wear: float = 0.10
    defect_spike: float = 0.08
    defect_spike_prob: float = 0.04
    defect_spike_days: int = 3
    rush_order_prob: float = 0.12
    supplier_delay_prob: float = 0.05
    supplier_delay_days: int = 3
    alarm_vibration: float = 5.0         # 최근 3회 진동 평균이 이 값을 넘으면 열화 경보


@dataclass(frozen=True)
class Order:
    order_id: str
    qty: int
    unit_price: int
    late_penalty: int                    # 납기까지 못 보낸 개당 위약금
    due_day: int                         # 이 날 출하분까지 인정
    rush: bool


@dataclass(frozen=True)
class Decision:
    production: Dict[str, int] = field(default_factory=dict)   # 설비별 생산 목표 (없으면 0)
    maintenance: Tuple[str, ...] = ()
    inspection: str = "none"
    accept_orders: Tuple[str, ...] = ()                         # 오늘 들어온 주문 중 받을 것 (나머지는 거절)
    buy_material: int = 0
    note: str = ""                                              # 결정 이유 (기록용, 게임에는 영향 없음)

    @classmethod
    def from_dict(cls, data: dict) -> "Decision":
        """JSON(LLM 출력)에서 만든다. 모르는 필드는 오타일 수 있으므로 거부한다."""
        if not isinstance(data, dict):
            raise InvalidDecision(["결정은 JSON 객체여야 합니다"])
        unknown = set(data) - set(cls.__dataclass_fields__)
        if unknown:
            raise InvalidDecision([f"알 수 없는 필드: {', '.join(sorted(map(str, unknown)))}"])
        values = dict(data)
        for key in ("maintenance", "accept_orders"):
            if key in values:
                if not isinstance(values[key], (list, tuple)):
                    raise InvalidDecision([f"{key}는 배열이어야 합니다"])
                values[key] = tuple(values[key])
        return cls(**values)


class InvalidDecision(ValueError):
    def __init__(self, errors: List[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass
class _Machine:
    wear: float
    down_until: int = 0                  # 이 날까지 수리 중
    last_service_day: int = 0
    vibration: List[float] = field(default_factory=list)
    report: Optional[dict] = None


@dataclass
class _OpenOrder:
    order: Order
    shipped: int = 0


class FactoryGame:
    def __init__(self, seed: int, config: Config = Config(), hidden: HiddenConfig = HiddenConfig()):
        self.seed, self.config, self.hidden = seed, config, hidden
        self.day = 1
        self.cash = config.start_cash
        self.material = config.start_material
        self.in_transit: List[Tuple[int, int]] = []             # (입고일, 수량)
        self.lots: List[List[int]] = []                         # 제품 재고 [수량, 숨은 불량] (먼저 만든 것부터 출하)
        self.open_orders: List[_OpenOrder] = []
        self.bankrupt = False
        self.machines = {
            eq: _Machine(wear=self._rng("start-wear", 0, eq).uniform(0.05, 0.35)) for eq in EQUIPMENT_IDS
        }
        self.totals = {"orders_offered": 0, "orders_accepted": 0, "orders_on_time": 0, "orders_late": 0,
                       "produced": 0, "breakdowns": 0, "maintenances": 0, "claims": 0}
        self.ledger: Dict[str, int] = {}
        self._start_day()

    # ---------- 난수 ----------

    def _rng(self, purpose: str, day: int, key: str = "") -> random.Random:
        # 문자열 시드는 실행·플랫폼과 상관없이 같은 값을 낸다. 용도별로 나눠 결정이 다른 난수를 밀어내지 않게 한다
        return random.Random(f"{self.seed}|{purpose}|{day}|{key}")

    def _orders_for(self, day: int) -> List[Order]:
        rng = self._rng("orders", day)
        specs = [(rng.randint(8, 24) * 10, rng.randint(90, 120) * 100, 3_000, rng.randint(3, 7), False)
                 for _ in range(rng.choice((1, 1, 2, 2, 3)))]
        if rng.random() < self.hidden.rush_order_prob:
            specs.append((rng.randint(10, 25) * 10, rng.randint(140, 170) * 100, 6_000, rng.randint(1, 2), True))
        # 게임 안에서 정산이 끝나도록 납기는 마지막 날을 넘지 않는다 (막판 주문일수록 빠듯해짐)
        return [Order(f"D{day:02d}-{i}", qty, price, penalty, min(day + lead, self.config.days), rush)
                for i, (qty, price, penalty, lead, rush) in enumerate(specs, start=1)]

    def _supplier_delay_until(self, day: int) -> Optional[int]:
        span = self.hidden.supplier_delay_days
        for start in range(day, max(0, day - span), -1):
            if self._rng("supplier", start).random() < self.hidden.supplier_delay_prob:
                return start + span - 1
        return None

    def _defect_rate(self, eq: str, day: int) -> float:
        h = self.hidden
        rate = h.defect_base + h.defect_wear * self.machines[eq].wear ** 2
        if any(self._rng("spike", d, eq).random() < h.defect_spike_prob
               for d in range(max(1, day - h.defect_spike_days + 1), day + 1)):
            rate += h.defect_spike
        return rate

    # ---------- 관측 ----------

    @property
    def done(self) -> bool:
        return self.bankrupt or self.day > self.config.days

    @property
    def stock(self) -> int:
        return sum(lot[0] for lot in self.lots)

    def rules(self) -> dict:
        """플레이어에게 공개하는 규칙 (비용·용량). 고장·마모 공식은 넣지 않는다."""
        return {**asdict(self.config), "equipment_ids": list(EQUIPMENT_IDS), "inspection_rate": dict(INSPECTION_RATE)}

    def observe(self) -> dict:
        """오늘 아침에 알 수 있는 정보 (JSON으로 바꿀 수 있는 값만). 마모도·품질 급변 여부는 넣지 않는다."""
        return {
            "day": self.day,
            "days_left": self.config.days - self.day + 1,
            "cash": self.cash,
            "material": self.material,
            "material_in_transit": [{"arrive_day": d, "qty": q} for d, q in sorted(self.in_transit)],
            "supplier_delay_until": self._supplier_delay_until(self.day),
            "product_stock": self.stock,
            "new_orders": [asdict(o) for o in self.new_orders],
            "open_orders": [{**asdict(o.order), "remaining": o.order.qty - o.shipped} for o in self._orders_by_due()],
            "equipment": {
                eq: {
                    "available": m.down_until < self.day,
                    "back_on_day": m.down_until + 1 if m.down_until >= self.day else None,
                    "days_since_service": self.day - m.last_service_day,
                    "wear_alarm": self._alarm(m),
                    "last_report": dict(m.report) if m.report else None,
                }
                for eq, m in self.machines.items()
            },
        }

    def _alarm(self, m: _Machine) -> bool:
        recent = m.vibration[-3:]
        return len(recent) == 3 and sum(recent) / 3 > self.hidden.alarm_vibration

    def _orders_by_due(self) -> List[_OpenOrder]:
        return sorted(self.open_orders, key=lambda o: (o.order.due_day, o.order.order_id))

    # ---------- 결정 검증 ----------

    def validate(self, d: Decision) -> None:
        errors = []

        def is_count(value) -> bool:
            return isinstance(value, int) and not isinstance(value, bool) and value >= 0

        for label, ids, allowed in (("maintenance", d.maintenance, set(EQUIPMENT_IDS)),
                                    ("accept_orders", d.accept_orders, {o.order_id for o in self.new_orders})):
            if any(not isinstance(i, str) for i in ids):
                errors.append(f"{label}에는 ID 문자열만 넣을 수 있습니다")
                continue
            if len(set(ids)) != len(ids):
                errors.append(f"{label}에 중복이 있습니다")
            for i in sorted(set(ids) - allowed):
                errors.append(f"{label}에 없는 ID: {i}")
        if not isinstance(d.production, dict):
            errors.append("production은 설비 ID별 수량이어야 합니다")
        else:
            for eq, qty in d.production.items():
                if eq not in EQUIPMENT_IDS:
                    errors.append(f"production에 없는 설비: {eq}")
                elif not is_count(qty) or qty > self.config.capacity_per_day:
                    errors.append(f"{eq} 생산량은 0~{self.config.capacity_per_day} 정수여야 합니다: {qty}")
                elif qty > 0 and self.machines[eq].down_until >= self.day:
                    errors.append(f"{eq}는 {self.machines[eq].down_until}일까지 수리 중이라 생산할 수 없습니다")
                elif qty > 0 and eq in d.maintenance:
                    errors.append(f"{eq}는 정비와 생산을 같은 날 할 수 없습니다")
        for eq in EQUIPMENT_IDS:
            if eq in d.maintenance and self.machines[eq].down_until >= self.day:
                errors.append(f"{eq}는 {self.machines[eq].down_until}일까지 수리 중이라 정비할 수 없습니다")
        if not isinstance(d.inspection, str) or d.inspection not in INSPECTION_RATE:
            errors.append(f"inspection은 {'/'.join(INSPECTION_RATE)} 중 하나여야 합니다: {d.inspection}")
        if not is_count(d.buy_material) or d.buy_material > self.config.max_material_order:
            errors.append(f"buy_material은 0~{self.config.max_material_order} 정수여야 합니다: {d.buy_material}")
        elif d.buy_material * self.config.material_cost > self.cash:
            errors.append(f"현금 {self.cash}원으로 자재 {d.buy_material}개를 살 수 없습니다")
        if errors:
            raise InvalidDecision(errors)

    # ---------- 하루 진행 ----------

    def _start_day(self) -> None:
        self.material += sum(q for d, q in self.in_transit if d <= self.day)
        self.in_transit = [(d, q) for d, q in self.in_transit if d > self.day]
        self.new_orders = self._orders_for(self.day)
        self.totals["orders_offered"] += len(self.new_orders)

    def _book(self, money: dict, item: str, amount: int) -> None:
        if amount:
            money[item] = money.get(item, 0) + amount

    def step(self, decision: Decision) -> dict:
        if self.done:
            raise RuntimeError("이미 끝난 게임입니다")
        self.validate(decision)
        c, money, events = self.config, {}, []

        self.open_orders += [_OpenOrder(o) for o in self.new_orders if o.order_id in decision.accept_orders]
        self.totals["orders_accepted"] += len(decision.accept_orders)

        if decision.buy_material:
            delayed = self._supplier_delay_until(self.day) is not None
            lead = c.material_lead_days + (c.material_delay_days if delayed else 0)
            self.in_transit.append((self.day + lead, decision.buy_material))
            self._book(money, "material", -decision.buy_material * c.material_cost)

        produced = {eq: self._run_machine(eq, decision, money, events) for eq in EQUIPMENT_IDS}
        shipped = self._ship(money, events)
        self._settle_due_orders(money, events)

        self._book(money, "holding", -(self.material * c.material_holding_cost + self.stock * c.product_holding_cost))
        self._book(money, "fixed", -c.fixed_cost_per_day)
        self.cash += sum(money.values())
        for item, amount in money.items():
            self.ledger[item] = self.ledger.get(item, 0) + amount

        result = {"day": self.day, "produced": produced, "shipped": shipped, "events": events,
                  "money": money, "day_profit": sum(money.values()), "cash": self.cash}
        if self.cash < 0:
            self.bankrupt = True
            events.append({"type": "bankrupt"})
        self.day += 1
        if not self.done:
            self._start_day()
        return result

    def _run_machine(self, eq: str, decision: Decision, money: dict, events: list) -> int:
        c, h, m, day = self.config, self.hidden, self.machines[eq], self.day
        if m.down_until >= day:
            m.report = None
            return 0
        # 급격한 마모는 생산·정비 여부와 상관없이 그날 아침에 생긴다 (같은 시드면 같은 날)
        if self._rng("shock", day, eq).random() < h.wear_shock_prob:
            m.wear = min(1.0, m.wear + h.wear_shock)
        if eq in decision.maintenance:
            self._service(m, day)
            self.totals["maintenances"] += 1
            self._book(money, "maintenance", -c.maintenance_cost)
            events.append({"type": "maintenance", "equipment_id": eq})
            return 0

        target = min(decision.production.get(eq, 0), self.material)
        if target == 0:
            m.report = None
            return 0
        noise = self._rng("sensor", day, eq)
        cycle = c.planned_time_sec / c.capacity_per_day * (1 + h.slowdown * m.wear ** 1.5) * noise.uniform(0.98, 1.02)
        qty = min(target, int(c.planned_time_sec / cycle), c.capacity_per_day)
        load = qty / c.capacity_per_day
        broke = self._rng("breakdown", day, eq).random() < (h.breakdown_base + h.breakdown_wear * m.wear ** 3) * load
        if broke:
            qty //= 2

        self.material -= qty
        self.totals["produced"] += qty
        self._book(money, "processing", -qty * c.processing_cost)
        inspected, found, hidden_defects = self._make_parts(eq, qty, decision.inspection)
        self._book(money, "inspection", -inspected * c.inspection_cost)
        if qty - found:
            self.lots.append([qty - found, hidden_defects])

        vibration = round(2 + 6 * m.wear + noise.gauss(0, 0.5), 2)
        m.vibration.append(vibration)
        # mini-mes의 OEE(가동률 x 양품률)와 같은 정의. 검사하지 않으면 양품률을 모르므로 OEE도 없다
        availability = min(cycle * qty / c.planned_time_sec, 1.0)
        quality = 1 - found / inspected if inspected else None
        m.report = {
            "day": day, "qty": qty, "cycle_time_sec": round(cycle, 1), "vibration": vibration,
            "inspected": inspected, "defects_found": found, "availability": round(availability, 4),
            "oee": round(availability * quality, 4) if quality is not None else None,
        }
        m.wear = min(1.0, m.wear + h.wear_per_day * load * self._rng("wear", day, eq).uniform(0.7, 1.3))
        if broke:
            self._service(m, day + c.repair_days)
            m.down_until = day + c.repair_days
            self.totals["breakdowns"] += 1
            self._book(money, "repair", -c.repair_cost)
            events.append({"type": "breakdown", "equipment_id": eq, "back_on_day": m.down_until + 1})
        return qty

    def _service(self, m: _Machine, day: int) -> None:
        m.wear = self.hidden.wear_after_service
        m.last_service_day = day
        m.vibration.clear()
        m.report = None

    def _make_parts(self, eq: str, qty: int, inspection: str) -> Tuple[int, int, int]:
        """(검사 수, 찾은 불량 수, 재고로 넘어간 불량 수)"""
        rate, rng = self._defect_rate(eq, self.day), self._rng("parts", self.day, eq)
        inspected = round(qty * INSPECTION_RATE[inspection])
        found = escaped = 0
        for i in range(qty):
            defect, detect = rng.random() < rate, rng.random() < self.config.detection_rate
            if defect and i < inspected and detect:
                found += 1
            elif defect:
                escaped += 1
        return inspected, found, escaped

    def _ship(self, money: dict, events: list) -> int:
        """납기가 빠른 주문부터 재고가 되는 만큼 나눠 출하한다."""
        total = claims = 0
        for o in self._orders_by_due():
            while o.shipped < o.order.qty and self.lots:
                lot = self.lots[0]
                take = min(o.order.qty - o.shipped, lot[0])
                bad = lot[1] if take == lot[0] else round(lot[1] * take / lot[0])
                lot[0] -= take
                lot[1] -= bad
                if not lot[0]:
                    self.lots.pop(0)
                o.shipped += take
                total += take
                claims += bad
                self._book(money, "revenue", take * o.order.unit_price)
        if claims:
            self.totals["claims"] += claims
            self._book(money, "claims", -claims * self.config.claim_cost)
            events.append({"type": "claims", "qty": claims})
        return total

    def _settle_due_orders(self, money: dict, events: list) -> None:
        remaining = []
        for o in self.open_orders:
            short = o.order.qty - o.shipped
            if short == 0:
                self.totals["orders_on_time"] += 1
                events.append({"type": "order_done", "order_id": o.order.order_id})
            elif o.order.due_day <= self.day:
                self.totals["orders_late"] += 1
                self._book(money, "late_penalty", -short * o.order.late_penalty)
                events.append({"type": "order_late", "order_id": o.order.order_id, "short_qty": short})
            else:
                remaining.append(o)
        self.open_orders = remaining

    # ---------- 결과 ----------

    def summary(self) -> dict:
        """점수 = 최종 현금 + 남은 재고 가치 - 시작 현금 - 시작 자재 원가"""
        if not self.done:
            raise RuntimeError("게임이 끝난 뒤에 점수를 낼 수 있습니다")
        c = self.config
        material_left = self.material + sum(q for _, q in self.in_transit)
        salvage = material_left * c.material_salvage + self.stock * c.product_salvage
        profit = self.cash + salvage - c.start_cash - c.start_material * c.material_cost
        return {"seed": self.seed, "profit": profit, "bankrupt": self.bankrupt, "days_played": self.day - 1,
                "final_cash": self.cash, "salvage": salvage, "ledger": dict(self.ledger), **self.totals}
