"""
공장 짓기 모드의 생산 계산 (표준 라이브러리만). 칸 위에 설비와 컨베이어를 놓으면 원자재가 실제로 흘러간다.

- 30일 게임(engine.py)과 따로 움직인다. 여기의 결과는 이익·기록·실제 설비 통계에 영향을 주지 않는다
- 한 틱(0.2초)씩 정수로 계산해 같은 배치와 같은 틱 수면 결과가 항상 같다
- 시계는 화면이 상태를 물을 때만 간다. 한 번에 MAX_GAP초까지만 흐르므로 창을 닫으면 멈춘다
- 납품 목표(LEVELS)를 하나 채울 때마다 새 설비가 열린다. 열리지 않은 설비는 놓을 수 없다
- 판은 메모리에만 둔다. 서버를 다시 켜면 화면이 기억한 저장(배치, 단계, 출하 수)으로 새로 연다.
  혼자 하는 모드이고 순위가 없어 저장 내용은 형식만 확인한다
"""
import secrets
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from session import GameError

WIDTH, HEIGHT = 12, 8
DIRS = ((1, 0), (0, 1), (-1, 0), (0, -1))          # 0 오른쪽, 1 아래, 2 왼쪽, 3 위. 설비의 방향은 나가는 쪽이다
TICK = 0.2                                         # 초
MAX_GAP = 3.0
CELL, STEP, SPACE = 10, 2, 5                       # 칸 길이, 한 틱에 가는 거리(1초에 한 칸), 물건 사이 간격
MAX_OPS = 100                                      # 한 번에 보낼 수 있는 놓기·철거 수
RATE_WINDOW = 60.0                                 # 분당 출하량을 세는 시간 (초)

ITEMS = {"plate": "철판", "part": "부품", "product": "제품", "copper": "구리", "wire": "전선", "controller": "제어기"}


@dataclass(frozen=True)
class Kind:
    name: str
    seconds: float = 0.0                           # 1개를 만드는 시간
    needs: tuple = ()                              # ((재료, 개수), ...)
    makes: str = ""
    fixed: bool = False                            # 처음부터 있고 옮기거나 철거할 수 없다
    group: str = ""                                # 같은 묶음끼리는 철거하지 않고 바꿔 놓을 수 있다 (고속 가공기로 올리기)


KINDS = {
    "belt": Kind("컨베이어"),
    "press": Kind("가공기", 3.0, (("plate", 1),), "part", group="press"),
    "press2": Kind("고속 가공기", 1.6, (("plate", 1),), "part", group="press"),
    "assembler": Kind("조립기", 4.0, (("plate", 1), ("part", 2)), "product"),
    "source": Kind("원자재 투입구", 2.0, (), "plate", True),
    "splitter": Kind("분배기"),                    # 뒤에서 받아 앞·양옆으로 번갈아 내보낸다
    "winder": Kind("전선기", 2.0, (("copper", 1),), "wire"),
    "maker": Kind("제어기 조립기", 5.0, (("product", 1), ("wire", 2)), "controller"),
    "copper": Kind("구리 투입구", 2.0, (), "copper", True),
    "ship": Kind("출하구", fixed=True),
}
FIXED = (("source", 0, 1, 0), ("source", 0, 3, 0), ("copper", 0, 6, 0), ("ship", 11, 4, 2))


@dataclass(frozen=True)
class Level:
    item: str
    need: int
    text: str
    opens: tuple = ()                              # 채우면 열리는 설비
    rate: bool = False                             # True면 모은 개수가 아니라 최근 1분의 출하량을 본다


LEVELS = (
    Level("plate", 3, "투입구와 출하구를 컨베이어로 이어 철판 3개를 납품하세요", ("press",)),
    Level("part", 5, "중간에 가공기를 놓아 부품 5개를 납품하세요", ("assembler",)),
    Level("product", 5, "조립기에 철판과 부품을 함께 넣어 제품 5개를 납품하세요", ("splitter",)),
    Level("product", 15, "제품 15개를 더 납품하세요", ("press2",)),
    Level("product", 12, "느린 곳을 찾아 1분에 제품 12개를 납품하세요", ("copper", "winder", "maker"), rate=True),
    Level("controller", 5, "구리로 전선을 만들고 제품과 합쳐 제어기 5개를 납품하세요"),
    Level("controller", 10, "1분에 제어기 10개를 납품하세요", rate=True),
)
START = ("belt", "source", "ship")


@dataclass
class Item:
    item_id: int
    kind: str
    pos: int = 0                                   # 칸에서 간 거리 (0~CELL)
    side: int = 2                                  # 들어온 쪽 (DIRS의 번호)
    entered: int = 0                               # 이 칸에 들어온 틱. 같은 틱에 두 번 움직이지 않게 한다


@dataclass
class Unit:
    kind: str
    x: int
    y: int
    dir: int
    items: List[Item] = field(default_factory=list)            # 컨베이어 위의 물건 (앞에 있는 것부터)
    stock: Dict[str, int] = field(default_factory=dict)        # 설비 안의 재료
    left: int = 0                                              # 만드는 중이면 남은 틱
    ready: bool = False                                        # 다 만들었지만 아직 내보내지 못함
    turn: int = 0                                              # 분배기가 다음에 내보낼 쪽


def _ticks(seconds: float) -> int:
    return round(seconds / TICK)


class Plant:
    """공장 하나. apply()로 짓고 sync()로 시계를 보낸다."""

    def __init__(self, layout=None, clock=time.monotonic, progress=None):
        self._clock, self._last, self._rest = clock, None, 0.0
        self.tick, self._ids = 0, 0
        self.shipped = {k: 0 for k in ITEMS}
        self._recent: deque = deque()              # (틱, 물건)
        self.grid: Dict[Tuple[int, int], Unit] = {(x, y): Unit(k, x, y, d) for k, x, y, d in FIXED}
        self.level, self.got = 0, 0                # 지금 목표의 번호와 그 목표에서 납품한 수
        if progress is not None:
            self._restore(progress)
        if layout:
            ops = [{**u, "op": "place"} for u in layout if isinstance(u, dict)]
            # 이미 지은 설비가 잠겨 있지 않도록, 배치에 쓰인 것이 모두 열리는 단계부터 시작한다
            used = {u.get("kind") for u in ops if isinstance(u.get("kind"), str)}
            while self.level < len(LEVELS) and any(k in lv.opens for lv in LEVELS[self.level:] for k in used):
                self.level, self.got = self.level + 1, 0
            self.apply(ops if len(ops) == len(layout) else layout)

    def _restore(self, progress) -> None:
        """화면이 기억한 단계와 출하 수. 모르는 값이 있으면 거절한다"""
        def count(value, top: int = 10 ** 9) -> int:
            if type(value) is not int or not 0 <= value <= top:
                raise GameError("저장한 진행 상황을 읽을 수 없습니다")
            return value
        if not isinstance(progress, dict) or not isinstance(progress.get("shipped", {}), dict):
            raise GameError("저장한 진행 상황을 읽을 수 없습니다")
        self.level, self.got = count(progress.get("level", 0), len(LEVELS)), count(progress.get("got", 0))
        for k in ITEMS:
            self.shipped[k] = count(progress.get("shipped", {}).get(k, 0))

    def unlocked(self) -> set:
        return {*START, *(k for lv in LEVELS[:self.level] for k in lv.opens)}

    # ---------- 짓기 ----------

    def apply(self, ops) -> None:
        """놓기·철거를 순서대로 한다. 하나라도 잘못되면 아무것도 바꾸지 않는다"""
        if not isinstance(ops, list) or not 1 <= len(ops) <= MAX_OPS or not all(isinstance(o, dict) for o in ops):
            raise GameError(f"한 번에 1~{MAX_OPS}칸까지 바꿀 수 있습니다")
        grid = dict(self.grid)
        for op in ops:
            x, y = op.get("x"), op.get("y")
            if type(x) is not int or type(y) is not int or not (0 <= x < WIDTH and 0 <= y < HEIGHT):
                raise GameError("공장 밖입니다")
            old = grid.get((x, y))
            if old and KINDS[old.kind].fixed:
                raise GameError(f"{KINDS[old.kind].name}는 옮기거나 철거할 수 없습니다")
            if op.get("op") == "remove":
                grid.pop((x, y), None)
            elif op.get("op") == "place":
                kind, d = op.get("kind"), op.get("dir")
                if not isinstance(kind, str) or kind not in KINDS or KINDS[kind].fixed:
                    raise GameError("지을 수 없는 설비입니다")
                if kind not in self.unlocked():
                    raise GameError(f"{KINDS[kind].name}는 아직 열리지 않았습니다. 납품 목표를 먼저 채워 주세요")
                if type(d) is not int or not 0 <= d < 4:
                    raise GameError("방향이 잘못되었습니다")
                same = old and (old.kind == kind or KINDS[kind].group and KINDS[kind].group == KINDS[old.kind].group)
                if old and not same:
                    raise GameError("이미 다른 설비가 있습니다. 먼저 철거해 주세요")
                # 같은 설비면 방향만 바꾼다. 안에 있던 것은 남고, 더 빠른 설비로 바꾸면 남은 시간도 줄어든다
                grid[(x, y)] = Unit(kind, x, y, d, old.items, old.stock, min(old.left, _ticks(KINDS[kind].seconds)), old.ready, old.turn) if old \
                    else Unit(kind, x, y, d)
            else:
                raise GameError("할 수 없는 일입니다")
        self.grid = grid

    def layout(self) -> List[dict]:
        """다시 열 때 쓰는 배치 (처음부터 있는 것은 뺀다)"""
        return [{"kind": u.kind, "x": u.x, "y": u.y, "dir": u.dir} for u in self.grid.values() if not KINDS[u.kind].fixed]

    # ---------- 시간 ----------

    def sync(self) -> None:
        t = self._clock()
        if self._last is not None:
            self._rest += min(max(t - self._last, 0.0), MAX_GAP)
        self._last = t
        while self._rest >= TICK - 1e-9:
            self._rest -= TICK
            self.step()

    def step(self) -> None:
        """한 틱. 두 줄이 합쳐지는 곳에서 한쪽만 계속 들어가지 않도록 차례를 번갈아 뒤집는다"""
        self.tick += 1
        units = list(self.grid.values())
        for u in units if self.tick % 2 else reversed(units):
            if u.kind == "belt":
                self._move(u)
            elif u.kind == "splitter":
                self._split(u)
            elif KINDS[u.kind].makes:
                self._work(u)
        while self._recent and (self.tick - self._recent[0][0]) * TICK > RATE_WINDOW:
            self._recent.popleft()
        if self.level < len(LEVELS) and self._have() >= LEVELS[self.level].need:
            self.level, self.got = self.level + 1, 0

    def _have(self) -> int:
        lv = LEVELS[self.level]
        return sum(k == lv.item for _, k in self._recent) if lv.rate else self.got

    def _split(self, u: Unit) -> None:
        """받을 수 있는 쪽으로 번갈아 내보낸다. 한쪽이 막히면 나머지로 간다"""
        if not u.items or u.items[0].entered == self.tick:
            return
        for i in range(3):
            turn = (u.turn + i) % 3
            heading = (u.dir + (3, 0, 1)[turn]) % 4
            ahead = self._ahead(u, heading)
            if ahead and self._accept(ahead, u.items[0].kind, heading, u.items[0].item_id):
                u.items.pop()
                u.turn = (turn + 1) % 3
                return

    def _ahead(self, u: Unit, heading: Optional[int] = None) -> Optional[Unit]:
        dx, dy = DIRS[u.dir if heading is None else heading]
        return self.grid.get((u.x + dx, u.y + dy))

    def _move(self, u: Unit) -> None:
        ahead = self._ahead(u)
        limit = CELL
        if ahead and ahead.kind == "belt" and ahead.items and self._open(ahead, u.dir):
            limit = min(CELL, CELL + ahead.items[-1].pos - SPACE)      # 다음 칸 물건과도 간격을 지킨다
        for i, item in enumerate(u.items):
            if item.entered != self.tick:
                item.pos = max(item.pos, min(item.pos + STEP, limit))
            limit = item.pos - SPACE
        if u.items and u.items[0].pos >= CELL and ahead and self._accept(ahead, u.items[0].kind, u.dir, u.items[0].item_id):
            u.items.pop(0)

    def _work(self, u: Unit) -> None:
        kind = KINDS[u.kind]
        if kind.fixed and u.kind not in self.unlocked():
            return
        if u.left:
            u.left -= 1
            u.ready = u.left == 0
        if u.ready:
            ahead = self._ahead(u)
            if ahead and self._accept(ahead, kind.makes, u.dir):
                u.ready = False
        if not u.left and not u.ready and all(u.stock.get(k, 0) >= n for k, n in kind.needs):
            for k, n in kind.needs:
                u.stock[k] -= n
            u.left = _ticks(kind.seconds)

    @staticmethod
    def _open(u: Unit, heading: int) -> bool:
        """heading 쪽으로 온 물건이 들어갈 수 있는 면인가. 나가는 면으로는 들어가지 못한다"""
        if u.kind == "splitter":
            return heading == u.dir                # 분배기는 뒤에서만 받는다
        return u.kind == "ship" or (heading + 2) % 4 != u.dir

    def _accept(self, u: Unit, item: str, heading: int, item_id: Optional[int] = None) -> bool:
        """물건을 u에 넣는다. 자리가 없거나 받지 않는 것이면 False"""
        if not self._open(u, heading):
            return False
        if u.kind == "ship":
            self.shipped[item] += 1
            self._recent.append((self.tick, item))
            if self.level < len(LEVELS) and LEVELS[self.level].item == item:
                self.got += 1
            return True
        if u.kind == "splitter":
            if u.items:
                return False
            u.items.append(Item(self._new_id(item_id), item, CELL // 2, (heading + 2) % 4, self.tick))
            return True
        if u.kind == "belt":
            if u.items and u.items[-1].pos < SPACE:
                return False
            u.items.append(Item(self._new_id(item_id), item, 0, (heading + 2) % 4, self.tick))
            return True
        need = dict(KINDS[u.kind].needs).get(item, 0)
        if u.stock.get(item, 0) >= need * 2:       # 재료는 두 번 만들 만큼만 쌓아 둔다
            return False
        u.stock[item] = u.stock.get(item, 0) + 1
        return True

    def _new_id(self, item_id: Optional[int]) -> int:
        if item_id is None:
            self._ids += 1
        return item_id or self._ids

    # ---------- 화면에 보내는 값 ----------

    def _status(self, u: Unit) -> str:
        if not KINDS[u.kind].makes:
            return "ok"
        if KINDS[u.kind].fixed and u.kind not in self.unlocked():
            return "closed"
        return "blocked" if u.ready else "working" if u.left else "waiting"

    def _units(self) -> List[dict]:
        out = []
        for u in self.grid.values():
            one = {"kind": u.kind, "x": u.x, "y": u.y, "dir": u.dir}
            if u.kind != "belt":
                one["status"] = self._status(u)
                if KINDS[u.kind].needs:
                    one["stock"] = [[k, u.stock.get(k, 0), n] for k, n in KINDS[u.kind].needs]
                    one["progress"] = round(1 - u.left / _ticks(KINDS[u.kind].seconds), 2) if u.left else float(u.ready)
            out.append(one)
        return out

    def _items(self) -> List[list]:
        """[번호, 종류, x, y]. 들어온 면에서 가운데로, 가운데에서 나가는 면으로 간 자리를 칸 좌표로 준다"""
        out = []
        for u in self.grid.values():
            for i in u.items:
                half = CELL / 2
                dx, dy = DIRS[i.side if i.pos < half else u.dir]
                far = abs(i.pos - half) / CELL
                out.append([i.item_id, i.kind, round(u.x + dx * far, 2), round(u.y + dy * far, 2)])
        return out

    def state(self) -> dict:
        recent = {k: 0 for k in ITEMS}
        for _, k in self._recent:
            recent[k] += 1
        goal = None
        if self.level < len(LEVELS):
            lv = LEVELS[self.level]
            goal = {"text": lv.text, "item": lv.item, "have": min(self._have(), lv.need), "need": lv.need, "rate": lv.rate, "opens": list(lv.opens)}
        return {"tick": self.tick, "units": self._units(), "items": self._items(), "shipped": dict(self.shipped), "per_minute": recent,
                "goal": goal, "level": self.level, "got": self.got, "unlocked": [k for k in KINDS if k in self.unlocked()]}


def rules() -> dict:
    """화면이 처음 한 번 받는 값"""
    return {"width": WIDTH, "height": HEIGHT, "tick_seconds": TICK, "items": ITEMS, "max_ops": MAX_OPS, "levels": len(LEVELS),
            "kinds": {k: {"name": v.name, "seconds": v.seconds, "needs": [list(n) for n in v.needs], "makes": v.makes, "fixed": v.fixed, "group": v.group}
                      for k, v in KINDS.items()}}


class BuildGames:
    def __init__(self, max_games: int = 300, clock=time.monotonic):
        self.max_games, self.clock = max_games, clock
        self.plants: "OrderedDict[str, Plant]" = OrderedDict()

    def new(self, layout=None, progress=None) -> dict:
        if layout is not None and not isinstance(layout, list):
            raise GameError("배치가 잘못되었습니다")
        plant = Plant(layout, self.clock, progress)          # 배치가 잘못되면 여기서 GameError
        plant.sync()
        game_id = secrets.token_urlsafe(16)
        self.plants[game_id] = plant
        while len(self.plants) > self.max_games:
            self.plants.popitem(last=False)
        return {"id": game_id, "rules": rules(), **plant.state()}

    def _get(self, game_id: str) -> Plant:
        plant = self.plants.get(game_id)
        if plant is None:
            raise KeyError(game_id)
        self.plants.move_to_end(game_id)
        plant.sync()
        return plant

    def state(self, game_id: str) -> dict:
        return self._get(game_id).state()

    def apply(self, game_id: str, ops) -> dict:
        plant = self._get(game_id)
        plant.apply(ops)
        return plant.state()
