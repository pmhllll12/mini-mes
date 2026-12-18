"""
MCP 서버가 쓰는 게임 한 판의 상태. mcp 패키지 없이 표준 라이브러리만 써서 따로 테스트한다.

외부 AI(MCP 클라이언트)가 하루씩 결정을 보내면 엔진으로 진행하고, 끝난 판은 play.py와 같은 모양의
기록(logs/<플레이어>-<시드>.json)으로 남겨 replay.py가 그대로 보여 준다.
"""
import json
import re
from pathlib import Path
from typing import Optional

from engine import Decision, FactoryGame, InvalidDecision

# 평가용 시드(1001~)는 전략을 다 고친 뒤 한 번만 쓰므로, 접속한 AI가 연습하다 미리 보지 않게 막는다
DEV_SEEDS = range(1, 31)
PLAYER_RE = re.compile(r"^[a-z0-9_]{1,20}$")


class GameError(ValueError):
    """플레이어가 고칠 수 있는 잘못 (메시지를 그대로 AI에게 돌려준다)"""


class GameSession:
    def __init__(self, log_dir: Optional[Path] = None):
        self.log_dir = log_dir
        self.game: Optional[FactoryGame] = None
        self.days: list = []
        self.player = "mcp"
        self.saved: Optional[Path] = None

    # ---------- 도구 ----------

    def new_game(self, seed: int = 1, player: str = "") -> dict:
        if not isinstance(seed, int) or isinstance(seed, bool) or seed not in DEV_SEEDS:
            raise GameError(f"seed는 연습용 {DEV_SEEDS.start}~{DEV_SEEDS.stop - 1} 중 하나여야 합니다: {seed}")
        if player and not PLAYER_RE.match(player):
            raise GameError("player는 영어 소문자, 숫자, _로 20자 이내여야 합니다")
        # 기록 파일 이름이 기존 전략(team2-1.json 등)과 겹치지 않게 항상 mcp로 시작한다
        self.player = f"mcp_{player}" if player else "mcp"
        self.game, self.days, self.saved = FactoryGame(seed), [], None
        return {"message": f"새 게임을 시작했습니다 (시드 {seed}, {self.game.config.days}일).",
                "rules": self.game.rules(), "today": self.game.observe()}

    def get_status(self) -> dict:
        g = self._game()
        status = {"done": g.done, "yesterday": self.days[-1]["result"] if self.days else None}
        if g.done:
            status["summary"] = g.summary()
        else:
            status["today"] = g.observe()
        return status

    def get_rules(self) -> dict:
        return self._game().rules()

    def get_history(self, last_days: int = 7) -> dict:
        self._game()
        if not isinstance(last_days, int) or isinstance(last_days, bool) or not 1 <= last_days <= 30:
            raise GameError("last_days는 1~30 정수여야 합니다")
        return {"days": [{"day": d["result"]["day"], "decision": d["decision"], "result": d["result"]}
                         for d in self.days[-last_days:]]}

    def decide_day(self, decision: dict) -> dict:
        g = self._game()
        if g.done:
            raise GameError("이미 끝난 게임입니다. new_game으로 새로 시작하세요.")
        try:
            d = Decision.from_dict(decision)
            obs = g.observe()
            result = g.step(d)   # 규칙에 어긋나면 상태를 바꾸지 않고 InvalidDecision
        except (InvalidDecision, TypeError) as e:
            raise GameError(f"결정이 거부됐습니다 (게임 상태는 그대로입니다): {e}") from e
        # replay.py는 analysis가 있으면 AI가 운영한 판으로 그린다. 외부 AI의 판단 근거는 note에 있다
        self.days.append({"observation": obs, "decision": d.__dict__, "result": result,
                          "analysis": d.note, "opinions": None, "enforced_maintenance": []})
        out = {"result": result, "done": g.done}
        if g.done:
            out["summary"] = g.summary()
            self.saved = self._save()
            if self.saved:
                out["log"] = str(self.saved)
        else:
            out["today"] = g.observe()
        return out

    # ---------- 내부 ----------

    def _game(self) -> FactoryGame:
        if self.game is None:
            raise GameError("진행 중인 게임이 없습니다. new_game을 먼저 부르세요.")
        return self.game

    def record(self) -> dict:
        g = self._game()
        return {"strategy": self.player, "rules": g.rules(), "days": self.days, "summary": g.summary()}

    def _save(self) -> Optional[Path]:
        if not self.log_dir:
            return None
        self.log_dir.mkdir(parents=True, exist_ok=True)
        path = self.log_dir / f"{self.player}-{self.game.seed}.json"
        path.write_text(json.dumps(self.record(), ensure_ascii=False, indent=1), encoding="utf-8")
        return path
