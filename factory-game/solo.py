"""
사람이 웹에서 혼자 하는 게임 (web/play.html). mcp 없이 표준 라이브러리만 쓴다 (HTTP는 live_server.py).

- 엔진과 규칙은 AI가 하는 게임과 같다. 숨은 마모도는 여기서도 보내지 않는다
- 라이벌은 같은 시드를 센서 규칙(condition)으로 운영한 기록. 미래를 알려 주지 않도록 지나간 날의 현금만 보낸다
- 판은 메모리에만 둔다. 서버를 다시 켜면 사라지고, max_games를 넘으면 가장 오래 쉬던 판부터 지운다
"""
import secrets
from collections import OrderedDict
from functools import lru_cache

from play import play
from session import DEV_SEEDS, GameError, GameSession
from strategies import STRATEGIES

RIVAL = "condition"


@lru_cache(maxsize=len(DEV_SEEDS))
def rival_run(seed: int) -> tuple:
    """(날마다 하루가 끝났을 때의 현금, 최종 이익)"""
    run = play(STRATEGIES[RIVAL](), seed)
    return tuple(d["result"]["cash"] for d in run["days"]), run["summary"]["profit"]


class SoloGames:
    def __init__(self, max_games: int = 300):
        self.max_games = max_games
        self.games: "OrderedDict[str, GameSession]" = OrderedDict()

    def new(self, seed) -> dict:
        session = GameSession()
        session.new_game(seed)             # 시드가 잘못되면 여기서 GameError
        game_id = secrets.token_urlsafe(16)
        self.games[game_id] = session
        while len(self.games) > self.max_games:
            self.games.popitem(last=False)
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
