"""
3분 출동: 현장 모드의 이상을 정해진 시간 동안 최대한 많이, 빨리 해결하는 도전 (표준 라이브러리만).

- 이상 발생, 센서값, 조치 판정은 field.py와 같다. 여기서는 간격·하락 속도·점수·끝나는 조건만 정한다
- 30일 게임의 결과를 바꾸지 않고, 조치 이력(MTTR)에도 저장하지 않는다 (서두른 기록이 평균을 흐리지 않게)
- 끝난 출동은 이름을 넣으면 순위표에 올릴 수 있다 (record()). 점수에 영향을 주는 값을 바꾸면 RULES_VERSION을 1 올린다
- 숫자는 tests/test_rush.py의 가상 플레이어로 맞춘 것이다. 실제 사람의 기록으로 확인한 값이 아니다
"""
from engine import EQUIPMENT_IDS
from field import CAUSES, FieldShift
from session import GameError

RULES_VERSION = 1                      # 순위는 같은 번호끼리만 낸다
DURATION = 180.0
FAIL_AT = 60.0                         # 설비 3대의 평균 가동률이 이 값까지 떨어지면 끝난다 (%)
SECOND_AT = 60.0                       # 이 시각부터 두 대가 함께 고장 날 수 있다 (초)
FIRST_WAIT = 3.0
WAIT_START, WAIT_END = (9, 12), (4, 6)             # 이상 사이 간격. 처음 값에서 끝 값으로 점점 짧아진다 (초)
IDLE_WAIT = 2.0                        # 다 고치면 이만큼 뒤에 다음 이상이 난다 (빠를수록 더 많이 만난다)
GRACE_START, GRACE_END = 10.0, 6.0     # 하락이 시작되기까지. 점점 짧아진다 (초)

BASE_POINTS = 100
SPEED_POINTS, SPEED_LIMIT = 100, 20.0  # 바로 고치면 +100, 20초가 걸리면 +0
RETRY_POINTS = 50                      # 틀린 뒤에 맞히면 이것만
COMBO_STEP, COMBO_MAX = 0.1, 2.0       # 한 번에 맞힐 때마다 배수 +0.1, 최대 2배
FINISH_POINTS = 5                      # 끝까지 버티면 남은 평균 가동률 1%마다
STARS = (2500, 5000)                   # 끝까지 버티면 별 1개, 이 점수를 넘을 때마다 1개씩 더


class RushShift(FieldShift):
    max_active = 1
    drop = {"availability": 1.8, "quality": 0.5}
    recover = {"availability": 2.0, "quality": 1.0}
    wrong_penalty = 15.0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.score = self.combo = self.best_combo = 0
        self.result = None

    def _progress(self) -> float:
        return min(1.0, self.now / DURATION)

    @property
    def grace(self) -> float:
        return GRACE_START + (GRACE_END - GRACE_START) * self._progress()

    def _first_wait(self) -> float:
        return FIRST_WAIT

    def _wait(self) -> float:
        low, high = (a + (b - a) * self._progress() for a, b in zip(WAIT_START, WAIT_END))
        return self.rng.uniform(low, high)

    def plant(self) -> float:
        """공장 가동률: 설비 3대의 평균"""
        return sum(self.levels[eq]["availability"] for eq in EQUIPMENT_IDS) / len(EQUIPMENT_IDS)

    def multiplier(self) -> float:
        return round(min(COMBO_MAX, 1 + COMBO_STEP * max(0, self.combo - 1)), 1)

    def sync(self, down=()) -> None:
        """30일 게임에서 수리 중인 설비(down)는 보지 않는다. 언제 도전해도 조건이 같아야 하므로"""
        if self.result:
            return
        self.max_active = 2 if self.now >= SECOND_AT else 1
        super().sync()
        if self.plant() <= FAIL_AT:
            self._finish("down")
        elif self.now >= DURATION:
            self._finish("time")

    def act(self, incident_id, action) -> dict:
        if self.result:
            raise GameError("출동이 끝났습니다")
        out = super().act(incident_id, action)
        if not out["correct"]:
            self.combo = 0
            if self.plant() <= FAIL_AT:
                self._finish("down")
            return out
        if out["attempts"] == 1:
            self.combo += 1
            self.best_combo = max(self.best_combo, self.combo)
            speed = SPEED_POINTS * max(0.0, 1 - out["duration_sec"] / SPEED_LIMIT)
            points = round((BASE_POINTS + speed) * self.multiplier())
        else:
            points = RETRY_POINTS
        self.score += points
        if not self.incidents:
            self._next = min(self._next, self.now + IDLE_WAIT)
        return {**out, "points": points, "combo": self.combo}

    def _finish(self, reason: str) -> None:
        bonus = round(self.plant() * FINISH_POINTS) if reason == "time" else 0
        self.score += bonus
        stars = 1 + sum(self.score >= s for s in STARS) if reason == "time" else 0
        slowest = max(self.history, key=lambda r: r["duration_sec"], default=None)
        times = [r["duration_sec"] for r in self.history]
        self.incidents.clear()
        self.result = {
            "reason": reason, "score": self.score, "stars": stars, "bonus": bonus, "best_combo": self.best_combo,
            "solved": len(times), "first_try": sum(r["result"] == "first_try" for r in self.history),
            "mttr_sec": round(sum(times) / len(times), 1) if times else None, "plant": round(self.plant(), 1),
            "slowest": slowest and {"equipment_id": slowest["equipment_id"], "cause": CAUSES[slowest["cause"]].name,
                                    "duration_sec": slowest["duration_sec"]}}

    def record(self, nickname: str) -> dict:
        """순위표에 저장할 값 (끝난 출동만)"""
        if not self.result:
            raise GameError("출동이 끝난 뒤에 등록할 수 있습니다")
        keys = ("score", "stars", "solved", "first_try", "best_combo", "mttr_sec")
        return {"rush_id": self.play_id, "nickname": nickname, **{k: self.result[k] for k in keys},
                "end_reason": self.result["reason"], "rules_version": RULES_VERSION}

    def state(self, down=()) -> dict:
        return {**super().state(), "rush": {
            "left_sec": round(max(0.0, DURATION - self.now), 1), "plant": round(self.plant(), 1), "fail_at": FAIL_AT,
            "score": self.score, "combo": self.combo, "multiplier": self.multiplier(), "result": self.result}}

    def inspect(self, eq: str, down=()) -> dict:
        return super().inspect(eq)


def rules() -> dict:
    """시작 화면에 보여 줄 값"""
    return {"duration_sec": DURATION, "fail_at": FAIL_AT, "stars": list(STARS)}
