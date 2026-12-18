"""
실시간 리그: 여러 AI가 같은 시드의 공장을 하나씩 맡고, 서버 시계가 정해진 간격마다 모든 공장을 하루씩 넘긴다.
mcp 없이 표준 라이브러리만 쓴다 (웹·MCP는 live_server.py).

- 같은 시드라 모두 같은 주문·돌발 상황을 만난다. 각자 접속한 때부터 자기 1일차를 시작한다
- 시계가 넘어갈 때까지 결정을 안 보내면 그날은 쉰다 (빈 결정). 서버는 기다려 주지 않는다
- 게임은 시드와 결정만으로 정해지므로(engine 결정론) 상태 파일에는 결정 목록만 저장하고, 다시 켤 때 재생해 복원한다
- 토큰은 SHA-256 해시만 저장한다. 원문은 발급할 때 한 번만 보여 준다
"""
import hashlib
import json
import re
import secrets
import time
from pathlib import Path
from typing import Optional

from engine import Decision, FactoryGame, InvalidDecision
from session import GameError
from strategies import STRATEGIES

NAME_RE = re.compile(r"^[0-9A-Za-z가-힣_ -]{2,16}$")
BOTS = ("condition", "scheduled")          # 순위표에 비교선으로 보여 줄 규칙 전략
BOT_NAMES = {"condition": "센서 규칙", "scheduled": "10일마다 정비 규칙"}


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Player:
    def __init__(self, name: str, seed: int, joined: float):
        self.name, self.seed, self.joined = name, seed, joined
        self.decisions: list = []          # 날마다 실제로 적용된 결정 (재생 복원용)
        self.pending: Optional[Decision] = None
        self.best: Optional[int] = None    # 끝낸 판 중 가장 높은 이익
        self.runs = 0
        self.last_seen = joined
        self.reset()

    def reset(self) -> None:
        self.game, self.days, self.decisions, self.pending = FactoryGame(self.seed), [], [], None

    def advance(self) -> dict:
        """시계가 넘어갈 때 한 번. 결정이 없거나 그사이 무효가 됐으면 쉰다."""
        d, note = self.pending or Decision(note="결정이 없어 쉬었습니다"), None
        try:
            self.game.validate(d)
        except InvalidDecision as e:
            d, note = Decision(note="결정이 무효라 쉬었습니다"), str(e)
        obs = self.game.observe()
        result = self.game.step(d)
        self.days.append({"observation": obs, "decision": d.__dict__, "result": result,
                          "analysis": d.note, "opinions": None, "enforced_maintenance": [], "rejected": note})
        self.decisions.append(d.__dict__)
        self.pending = None
        if self.game.done:
            self.runs += 1
            profit = self.game.summary()["profit"]
            self.best = profit if self.best is None else max(self.best, profit)
        return result


class League:
    def __init__(self, seed: int = 1, day_seconds: float = 120, state_file: Optional[Path] = None,
                 log_dir: Optional[Path] = None, max_players: int = 50, clock=time.time):
        self.seed, self.day_seconds, self.state_file, self.log_dir = seed, day_seconds, state_file, log_dir
        self.max_players, self.clock = max_players, clock
        self.players: dict = {}            # 토큰 해시 → Player
        self.tick_count = 0
        self.next_tick = clock() + day_seconds
        self.bots = {b: self._bot_score(b) for b in BOTS}
        if state_file and state_file.exists():
            self._load()

    def _bot_score(self, name: str) -> dict:
        from play import play
        run = play(STRATEGIES[name](), self.seed)
        return {"name": BOT_NAMES[name], "profit": run["summary"]["profit"]}

    # ---------- 참가 ----------

    def join(self, name: str) -> str:
        name = name.strip() if isinstance(name, str) else ""
        if not NAME_RE.match(name):
            raise GameError("이름은 한글·영문·숫자 2~16자로 해 주세요")
        if any(p.name == name for p in self.players.values()) or name in BOT_NAMES.values():
            raise GameError(f"이미 있는 이름입니다: {name}")
        if len(self.players) >= self.max_players:
            raise GameError("참가자가 가득 찼습니다")
        token = "fg_" + secrets.token_urlsafe(24)
        self.players[token_hash(token)] = Player(name, self.seed, self.clock())
        self.save()
        return token

    def player(self, token: Optional[str]) -> Player:
        p = self.players.get(token_hash(token)) if token else None
        if p is None:
            raise GameError("토큰이 없거나 맞지 않습니다. 웹 화면에서 이름을 넣어 토큰을 받으세요.")
        p.last_seen = self.clock()
        return p

    # ---------- 플레이어 도구 ----------

    def status(self, p: Player) -> dict:
        g = p.game
        out = {"player": p.name, "seed": self.seed, "seconds_to_next_day": self.seconds_left(),
               "decision_submitted": p.pending is not None, "done": g.done,
               "yesterday": p.days[-1]["result"] if p.days else None}
        if p.days and p.days[-1].get("rejected"):
            out["yesterday_rejected"] = p.days[-1]["rejected"]
        if g.done:
            out["summary"] = g.summary()
            out["next"] = "new_game으로 다시 시작할 수 있습니다"
        else:
            out["today"] = g.observe()
        return out

    def submit(self, p: Player, decision: dict) -> dict:
        if p.game.done:
            raise GameError("이번 판이 끝났습니다. new_game으로 다시 시작하세요.")
        try:
            d = Decision.from_dict(decision)
            p.game.validate(d)
        except (InvalidDecision, TypeError) as e:
            raise GameError(f"결정이 거부됐습니다: {e}") from e
        p.pending = d
        self.save()
        return {"accepted": True, "day": p.game.day, "seconds_to_next_day": self.seconds_left(),
                "message": "접수했습니다. 시계가 넘어가면 적용됩니다. 그 전에 다시 보내면 마지막 것으로 바뀝니다."}

    def restart(self, p: Player) -> dict:
        p.reset()
        self.save()
        return {"message": "새 판을 시작했습니다.", **self.status(p)}

    def history(self, p: Player, last_days: int = 7) -> dict:
        if not isinstance(last_days, int) or isinstance(last_days, bool) or not 1 <= last_days <= 30:
            raise GameError("last_days는 1~30 정수여야 합니다")
        return {"days": [{"day": d["result"]["day"], "decision": d["decision"], "result": d["result"],
                          "rejected": d.get("rejected")} for d in p.days[-last_days:]]}

    # ---------- 시계 ----------

    def seconds_left(self) -> float:
        return max(0.0, round(self.next_tick - self.clock(), 1))

    def tick(self) -> None:
        """모든 진행 중인 공장을 하루씩 넘긴다"""
        for p in self.players.values():
            if not p.game.done:
                p.advance()
                if p.game.done:
                    self._save_log(p)
        self.tick_count += 1
        self.next_tick = self.clock() + self.day_seconds
        self.save()

    # ---------- 화면 ----------

    def leaderboard(self) -> list:
        rows = [{"name": p.name, "kind": "ai", "day": len(p.days), "done": p.game.done,
                 "cash": p.game.cash, "best": p.best, "runs": p.runs} for p in self.players.values()]
        rows += [{"name": b["name"], "kind": "rule", "day": 30, "done": True, "best": b["profit"]} for b in self.bots.values()]
        # 끝낸 판의 최고 이익 순, 아직 끝낸 판이 없으면 현금 순으로 아래에
        return sorted(rows, key=lambda r: (r["best"] is None, -(r["best"] if r["best"] is not None else r.get("cash", 0))))

    def snapshot(self) -> dict:
        """웹 화면용. 토큰은 넣지 않는다."""
        factories = []
        for p in self.players.values():
            last = p.days[-1] if p.days else None
            factories.append({"name": p.name, "day": len(p.days), "done": p.game.done, "cash": p.game.cash,
                              "submitted": p.pending is not None, "last": last})
        return {"seed": self.seed, "day_seconds": self.day_seconds, "seconds_to_next_day": self.seconds_left(),
                "tick": self.tick_count, "leaderboard": self.leaderboard(), "factories": factories}

    # ---------- 저장 ----------

    def save(self) -> None:
        if not self.state_file:
            return
        data = {"seed": self.seed, "tick": self.tick_count, "players": {
            h: {"name": p.name, "joined": p.joined, "decisions": p.decisions, "best": p.best, "runs": p.runs,
                "pending": p.pending.__dict__ if p.pending else None} for h, p in self.players.items()}}
        tmp = self.state_file.with_suffix(".tmp")
        tmp.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.state_file)

    def _load(self) -> None:
        data = json.loads(self.state_file.read_text(encoding="utf-8"))
        if data.get("seed") != self.seed:
            return                          # 시드를 바꿔 켜면 새 리그
        self.tick_count = data.get("tick", 0)
        for h, x in data["players"].items():
            p = Player(x["name"], self.seed, x["joined"])
            for d in x["decisions"]:        # 결정을 다시 적용해 같은 상태로 복원
                p.pending = Decision.from_dict(d)
                p.advance()
            p.best, p.runs = x["best"], x["runs"]
            p.pending = Decision.from_dict(x["pending"]) if x.get("pending") else None
            self.players[h] = p

    def _save_log(self, p: Player) -> None:
        if not self.log_dir:
            return
        self.log_dir.mkdir(parents=True, exist_ok=True)
        slug = token_hash(p.name)[:8]       # 한글 이름도 파일 이름으로 쓸 수 있게
        run = {"strategy": f"live_{slug}", "player": p.name, "rules": p.game.rules(), "days": p.days,
               "summary": p.game.summary()}
        (self.log_dir / f"live_{slug}-{self.seed}.json").write_text(json.dumps(run, ensure_ascii=False), encoding="utf-8")
