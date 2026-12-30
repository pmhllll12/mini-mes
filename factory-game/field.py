"""
현장 모드의 설비 이상 이벤트 (표준 라이브러리만). 발생, 센서값, 조치 판정, 방치했을 때의 하락을 모두 여기서 계산한다.

- 30일 게임(engine.py)과 따로 움직인다. 여기의 가동률·품질은 이익·날짜·기록에 영향을 주지 않는다
- 원인과 정답은 조치에 성공하기 전까지 화면에 보내지 않는다. 플레이어는 센서값으로 추측한다
- 시계는 화면이 상태를 물을 때만 간다. 한 번에 MAX_GAP초까지만 흐르므로 현장을 나가거나 창을 닫으면 멈춘다
- 온도·진동·전류와 원인은 모두 가상 값이다
"""
import random
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional

from engine import EQUIPMENT_IDS
from session import GameError

MAX_GAP = 3.0                          # 상태를 묻는 간격이 이보다 길면 그동안은 멈춘 것으로 본다 (초)
MAX_ACTIVE = 2                         # 동시에 이상이 난 설비 수
FIRST_WAIT, NEXT_WAIT = (5, 9), (20, 35)
GRACE = 15.0                           # 이 시간 안에 조치하면 가동률·품질이 떨어지지 않는다
BASE = {"availability": 95.0, "quality": 99.0}
FLOOR = {"availability": 40.0, "quality": 80.0}
LOW = {"availability": ("가동률", 80.0), "quality": ("품질", 95.0)}      # 이 값보다 낮으면 "낮음"
DROP = {"availability": 0.8, "quality": 0.25}      # 방치 1초당 하락 (%p)
RECOVER = {"availability": 4.0, "quality": 1.5}    # 정상일 때 1초당 회복 (%p)
WRONG_PENALTY = 5.0                    # 틀린 조치 1번에 떨어지는 가동률 (%p)

SENSORS = {                            # 이름, 단위, 정상 범위, 평소 값
    "temperature": ("온도", "°C", (40, 65), 54.0),
    "vibration": ("진동", "mm/s", (0.5, 4.5), 2.4),
    "current": ("전류", "A", (8, 14), 11.0),
}
NOISE = {"temperature": 0.6, "vibration": 0.12, "current": 0.2}


@dataclass(frozen=True)
class Cause:
    name: str
    action: str                        # 맞는 조치
    why: str                           # 맞혔을 때 보여 줄 설명
    readings: Dict[str, tuple]         # 센서: (발생 때 값, 60초 방치하면 더해지는 값). 없는 센서는 평소 값


CAUSES = {
    "bearing": Cause("베어링 마모", "베어링을 교체하고 윤활유를 넣는다", "진동과 온도가 함께 오르면 베어링 마찰을 의심합니다.",
                     {"temperature": (73, 9), "vibration": (6.4, 2)}),
    "cooling": Cause("냉각 불량", "냉각수를 채우고 필터를 청소한다", "진동은 정상인데 온도만 오르면 열이 빠지지 않는 것입니다.",
                     {"temperature": (81, 14)}),
    "loose_bolt": Cause("고정 볼트 풀림", "고정 볼트를 다시 조인다", "온도는 정상인데 진동만 크면 고정이 풀린 것입니다.",
                        {"vibration": (7.0, 2.5)}),
    "jam": Cause("소재 걸림", "전원을 끄고 걸린 소재를 빼낸다", "전류만 오르면 모터가 무언가에 막혀 힘을 더 쓰는 것입니다.",
                 {"current": (17.5, 4)}),
    "sensor": Cause("온도 센서 접촉 불량", "온도 센서 연결을 다시 꽂는다", "가동 중에 나올 수 없는 온도라면 설비가 아니라 센서 문제입니다.",
                    {"temperature": (-38, 0)}),
}


def pick_cause(rng: random.Random) -> tuple:
    """원인 하나와 보여 줄 조치 3개. 공장 짓기(build.py)도 같이 쓴다"""
    cause = rng.choice(list(CAUSES))
    choices = [cause] + rng.sample([c for c in CAUSES if c != cause], 2)
    rng.shuffle(choices)
    return cause, choices


def read_sensors(rng: random.Random, cause: Optional[str] = None, elapsed: float = 0.0) -> List[dict]:
    """센서값. 원인이 없으면 평소 값이고, 방치한 시간(초)이 길수록 정상에서 멀어진다"""
    out = []
    for key, (label, unit, (low, high), usual) in SENSORS.items():
        value = usual
        if cause and key in CAUSES[cause].readings:
            start, more = CAUSES[cause].readings[key]
            value = start + more * min(1.0, elapsed / 60)
        value = round(value + rng.uniform(-1, 1) * NOISE[key], 1)
        out.append({"key": key, "label": label, "unit": unit, "value": value, "normal": [low, high],
                    "state": "high" if value > high else "low" if value < low else "ok"})
    return out


@dataclass
class Incident:
    incident_id: int
    equipment_id: str
    cause: str
    choices: List[str]                 # 보여 줄 조치 3개 (CAUSES의 키, 섞은 순서)
    started: float                     # 현장 시계 (초)
    started_at: str                    # 실제 시각 (UTC)
    inspected: bool = False
    tried: List[str] = field(default_factory=list)


class FieldShift:
    """게임 한 판의 현장. sync()로 시계를 보내고, inspect()로 센서를 보고, act()로 조치한다.
    3분 출동(rush.py)은 아래 값과 _wait()만 바꿔 같은 판정을 쓴다."""
    max_active, grace, drop, recover, wrong_penalty = MAX_ACTIVE, GRACE, DROP, RECOVER, WRONG_PENALTY

    def __init__(self, rng: Optional[random.Random] = None, clock=time.monotonic):
        self.rng, self._clock = rng or random.Random(), clock
        self.play_id = secrets.token_hex(16)               # 이력용 번호. 게임 접속용 ID는 저장하지 않는다
        self.now, self._last = 0.0, None
        self.levels = {eq: dict(BASE) for eq in EQUIPMENT_IDS}
        self.incidents: Dict[str, Incident] = {}
        self.history: List[dict] = []                      # 조치를 마친 이상
        self._count, self._next = 0, self._first_wait()

    def _first_wait(self) -> float:
        return self.rng.uniform(*FIRST_WAIT)

    # ---------- 시간 ----------

    def sync(self, down=()) -> None:
        """시계를 지금까지 보낸다. down은 30일 게임에서 수리 중인 설비 (이상이 나지 않고, 나 있던 것은 없앤다)"""
        t = self._clock()
        dt = 0.0 if self._last is None else min(max(t - self._last, 0.0), MAX_GAP)
        self._last = t
        for eq in down:
            self.incidents.pop(eq, None)
        for eq, level in self.levels.items():
            inc = self.incidents.get(eq)
            if inc is None:
                for k in level:
                    level[k] = min(BASE[k], level[k] + self.recover[k] * dt)
            else:
                late = min(dt, max(0.0, self.now + dt - inc.started - self.grace))
                for k in level:
                    level[k] = max(FLOOR[k], level[k] - self.drop[k] * late)
        self.now += dt
        if self.now >= self._next:
            free = [eq for eq in EQUIPMENT_IDS if eq not in self.incidents and eq not in down]
            if free and len(self.incidents) < self.max_active:
                self._break(self.rng.choice(free))
            self._next = self.now + self._wait()

    def _wait(self) -> float:
        return self.rng.uniform(*NEXT_WAIT)

    def _break(self, eq: str) -> None:
        cause, choices = pick_cause(self.rng)
        self._count += 1
        self.incidents[eq] = Incident(self._count, eq, cause, choices, self.now,
                                      datetime.now(timezone.utc).isoformat(timespec="seconds"))

    # ---------- 화면에 보내는 값 ----------

    def state(self, down=()) -> dict:
        out = {}
        for eq in EQUIPMENT_IDS:
            inc = self.incidents.get(eq)
            out[eq] = {"available": eq not in down, **{k: round(v, 1) for k, v in self.levels[eq].items()},
                       "incident": inc and {"id": inc.incident_id, "elapsed_sec": round(self.now - inc.started),
                                            "dropping": self.now - inc.started > self.grace, "inspected": inc.inspected}}
        return {"clock": round(self.now, 2), "equipment": out, "resolved": len(self.history)}

    def inspect(self, eq: str, down=()) -> dict:
        """설비 앞에서 본 센서값과 고를 수 있는 조치. 이상이 없으면 조치도 없다"""
        if eq not in EQUIPMENT_IDS:
            raise GameError(f"없는 설비입니다: {eq}")
        if eq in down:
            raise GameError("수리 중인 설비라 점검할 수 없습니다")
        inc = self.incidents.get(eq)
        if inc:
            inc.inspected = True
        return {"equipment_id": eq, "sensors": self._sensors(inc),
                "levels": [{"label": label, "value": round(self.levels[eq][k], 1), "state": "low" if self.levels[eq][k] < low else "ok"}
                           for k, (label, low) in LOW.items()],
                "incident_id": inc and inc.incident_id,
                "actions": [{"id": c, "text": CAUSES[c].action, "tried": c in inc.tried} for c in inc.choices] if inc else []}

    def _sensors(self, inc: Optional[Incident]) -> List[dict]:
        return read_sensors(self.rng, inc.cause, self.now - inc.started) if inc else read_sensors(self.rng)

    # ---------- 조치 ----------

    def act(self, incident_id, action) -> dict:
        inc = next((i for i in self.incidents.values() if i.incident_id == incident_id), None)
        if inc is None or isinstance(incident_id, bool):
            raise GameError("이미 끝났거나 없는 이상입니다")
        if not inc.inspected:
            raise GameError("먼저 설비를 점검해 주세요")
        if action not in inc.choices:
            raise GameError("고를 수 없는 조치입니다")
        if action in inc.tried:
            raise GameError("이미 해 본 조치입니다")
        inc.tried.append(action)
        level, eq = self.levels[inc.equipment_id], inc.equipment_id
        if action != inc.cause:
            level["availability"] = max(FLOOR["availability"], level["availability"] - self.wrong_penalty)
            return {"correct": False, "equipment_id": eq,
                    "message": f"조치했지만 센서값이 그대로입니다. 가동률이 {self.wrong_penalty:g}%p 떨어졌습니다."}
        del self.incidents[eq]
        cause = CAUSES[inc.cause]
        record = {"play_id": self.play_id, "incident_no": inc.incident_id, "equipment_id": eq, "started_at": inc.started_at, "cause": inc.cause,
                  "actions": list(inc.tried), "duration_sec": round(self.now - inc.started, 1),
                  "result": "first_try" if len(inc.tried) == 1 else "retried", "availability": round(level["availability"], 1),
                  "quality": round(level["quality"], 1)}
        self.history.append(record)
        return {"correct": True, "equipment_id": eq, "cause": cause.name, "message": cause.why,
                "duration_sec": record["duration_sec"], "attempts": len(inc.tried)}


def describe(item: dict) -> dict:
    """이력 1건을 화면에 보여 줄 말로 바꾼다"""
    def text(key: str, what: str) -> str:
        return getattr(CAUSES[key], what) if key in CAUSES else key      # 나중에 원인 목록이 바뀌어도 옛 이력을 볼 수 있게
    return {"incident_no": item["incident_no"], "equipment_id": item["equipment_id"], "started_at": item["started_at"],
            "cause": text(item["cause"], "name"), "actions": [text(a, "action") for a in item["actions"]],
            "duration_sec": item["duration_sec"], "result": item["result"]}
