"""
사람이 웹에서 혼자 하는 게임 (web/play.html). mcp 없이 표준 라이브러리만 쓴다 (HTTP는 live_server.py).

- 엔진과 규칙은 AI가 하는 게임과 같다. 숨은 마모도는 여기서도 보내지 않는다
- 라이벌은 같은 시드를 센서 규칙(condition)으로 운영한 기록. 미래를 알려 주지 않도록 지나간 날의 현금만 보낸다
- 현장 모드(field.py)의 이상 이벤트는 판마다 따로 두고, 30일 게임의 결과를 바꾸지 않는다
- 판은 메모리에만 둔다. 서버를 다시 켜면 사라지고, max_games를 넘으면 가장 오래 쉬던 판부터 지운다
"""
import secrets
import time
import unicodedata
from collections import OrderedDict
from functools import lru_cache
from typing import Dict, Optional

from field import FieldShift
from field_store import FieldStore
from live import NAME_RE
from play import play
from rush import RushShift
from rush import rules as rush_rules
from session import DEV_SEEDS, GameError, GameSession
from strategies import STRATEGIES

RIVAL = "condition"


@lru_cache(maxsize=len(DEV_SEEDS))
def rival_run(seed: int) -> tuple:
    """(날마다 하루가 끝났을 때의 현금, 최종 이익)"""
    run = play(STRATEGIES[RIVAL](), seed)
    return tuple(d["result"]["cash"] for d in run["days"]), run["summary"]["profit"]


class SoloGames:
    def __init__(self, max_games: int = 300, clock=time.monotonic, store: Optional[FieldStore] = None):
        self.max_games, self.clock, self.store = max_games, clock, store or FieldStore()
        self.games: "OrderedDict[str, GameSession]" = OrderedDict()
        self.shifts: Dict[str, FieldShift] = {}
        self.rushes: Dict[str, RushShift] = {}          # 3분 출동. 현장 모드의 이상과 따로 움직인다

    def new(self, seed) -> dict:
        session = GameSession()
        session.new_game(seed)             # 시드가 잘못되면 여기서 GameError
        game_id = secrets.token_urlsafe(16)
        self.games[game_id] = session
        while len(self.games) > self.max_games:
            old, _ = self.games.popitem(last=False)
            self.shifts.pop(old, None)
            self.rushes.pop(old, None)
        return self.state(game_id)

    def _get(self, game_id: str) -> GameSession:
        session = self.games.get(game_id)
        if session is None:
            raise KeyError(game_id)
        self.games.move_to_end(game_id)
        return session

    def state(self, game_id: str) -> dict:
        """화면을 처음 그리거나 이어할 때 필요한 전부"""
        s = self._get(game_id)
        out = {"id": game_id, "seed": s.game.seed, "rules": s.game.rules(), "done": s.game.done,
               "history": [{"decision": d["decision"], "result": d["result"]} for d in s.days],
               "rival_cash": self._rival_cash(s)}
        return self._finish(s, out)

    def decide(self, game_id: str, decision: dict) -> dict:
        s = self._get(game_id)
        out = s.decide_day(decision)
        return self._finish(s, {"result": out["result"], "done": out["done"], "rival_cash": self._rival_cash(s)})

    # ---------- 현장 모드 ----------

    def _shift(self, game_id: str, rush: bool = False) -> tuple:
        """시계를 지금까지 보낸 현장과, 30일 게임에서 수리 중인 설비"""
        s = self._get(game_id)
        if s.game.done:
            raise GameError("끝난 판에서는 현장에 나갈 수 없습니다")
        down = [eq for eq, e in s.game.observe()["equipment"].items() if not e["available"]]
        if rush:
            if game_id not in self.rushes:
                raise GameError("먼저 출동을 시작해 주세요")
            shift = self.rushes[game_id]
        else:
            shift = self.shifts.setdefault(game_id, FieldShift(clock=self.clock))
        shift.sync(down)
        return shift, down

    def field(self, game_id: str, inspect: Optional[str] = None, rush: bool = False) -> dict:
        shift, down = self._shift(game_id, rush)
        view = shift.inspect(inspect, down) if inspect else None
        return {**shift.state(down), "inspection": view}

    def field_act(self, game_id: str, incident_id, action, rush: bool = False) -> dict:
        shift, down = self._shift(game_id, rush)
        result = shift.act(incident_id, action)
        if result["correct"] and not rush:
            self.store.add(shift.history[-1])
        return {**shift.state(down), "result": result, "inspection": shift.inspect(result["equipment_id"], down)}

    def rush_start(self, game_id: str) -> dict:
        """3분 출동을 처음부터 시작한다. 하던 출동이 있으면 버린다"""
        s = self._get(game_id)
        if s.game.done:
            raise GameError("끝난 판에서는 현장에 나갈 수 없습니다")
        self.rushes[game_id] = RushShift(clock=self.clock)
        return {**self.field(game_id, rush=True), "rules": rush_rules()}

    def rush_record(self, game_id: str, name) -> dict:
        """끝난 출동을 순위표에 올릴 값. 점수는 여기 있는 것만 쓰고 화면에서는 이름만 받는다"""
        self._get(game_id)
        # 맥에서는 한글 자모가 풀려서 올 수 있어 합친다
        name = " ".join(unicodedata.normalize("NFC", name).split()) if isinstance(name, str) else ""
        if not NAME_RE.match(name):
            raise GameError("이름은 2~16자의 한글, 영문, 숫자, 공백, _, - 로 정해 주세요")
        if game_id not in self.rushes:
            raise GameError("등록할 출동 기록이 없습니다")
        return self.rushes[game_id].record(name)

    def rush_id(self, game_id: str) -> str:
        """순위표에서 내 순위를 찾을 번호. 아직 출동하지 않았으면 이번 판 번호 (등록된 것이 없으니 순위도 없다)"""
        self._get(game_id)
        shift = self.rushes.get(game_id)
        return shift.play_id if shift else self.field_records(game_id)[0]

    def field_records(self, game_id: str) -> tuple:
        """이력을 찾을 번호와 이번 판의 이력 (메모리)"""
        self._get(game_id)
        shift = self.shifts.setdefault(game_id, FieldShift(clock=self.clock))
        return shift.play_id, list(shift.history)

    @staticmethod
    def _rival_cash(s: GameSession) -> list:
        return list(rival_run(s.game.seed)[0][:len(s.days)])

    @staticmethod
    def _finish(s: GameSession, out: dict) -> dict:
        if s.game.done:
            out["summary"], out["rival_profit"] = s.game.summary(), rival_run(s.game.seed)[1]
        else:
            out["today"] = s.game.observe()
        return out


__all__ = ["GameError", "SoloGames", "rival_run"]
