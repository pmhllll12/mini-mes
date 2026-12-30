"""
공장 짓기 모드의 생산 계산 (표준 라이브러리만). 칸 위에 설비와 컨베이어를 놓으면 원자재가 실제로 흘러간다.

- 30일 게임(engine.py)과 따로 움직인다. 여기의 결과는 이익·기록·실제 설비 통계에 영향을 주지 않는다
- 한 틱(0.2초)씩 정수로 계산해 같은 배치, 같은 틱 수, 같은 seed면 결과가 항상 같다
- 시계는 화면이 상태를 물을 때만 간다. 한 번에 MAX_GAP초까지만 흐르므로 창을 닫으면 멈춘다
- 납품 목표(LEVELS)를 하나 채울 때마다 새 설비가 열린다. 열리지 않은 설비는 놓을 수 없다
- WEAR_LEVEL부터 설비가 일한 만큼 닳고, 다 닳으면 고장으로 멈춘다. 원인과 센서값은 현장 모드(field.py)의 것을 쓴다.
  원인은 고치기 전까지 화면에 보내지 않는다. 미리 정비하면 잠깐 멈추는 대신 고장이 나지 않는다
- 판은 메모리에만 둔다. 서버를 다시 켜면 화면이 기억한 저장(배치, 단계, 출하 수)으로 새로 연다.
  혼자 하는 모드이고 순위가 없어 저장 내용은 형식만 확인한다
"""
import random
import secrets
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field, replace
from typing import Dict, List, Optional, Tuple

from field import CAUSES, pick_cause, read_sensors
from session import GameError

WIDTH, HEIGHT = 12, 8
DIRS = ((1, 0), (0, 1), (-1, 0), (0, -1))          # 0 오른쪽, 1 아래, 2 왼쪽, 3 위. 설비의 방향은 나가는 쪽이다
TICK = 0.2                                         # 초
MAX_GAP = 3.0
CELL, STEP, SPACE = 10, 2, 5                       # 칸 길이, 한 틱에 가는 거리(1초에 한 칸), 물건 사이 간격
MAX_OPS = 100                                      # 한 번에 보낼 수 있는 놓기·철거 수
RATE_WINDOW = 60.0                                 # 분당 출하량을 세는 시간 (초)

WEAR_LEVEL = 5                                     # 이 단계부터 설비가 닳는다
LIFE, LIFE_MIN = 300.0, 210.0                      # 일한 시간이 이 사이의 어느 때에 고장 난다 (초)
CARE_AT = 0.6                                      # LIFE의 이만큼 닳으면 정비할 때라고 알린다. 고장은 0.7부터 난다
CARE_SECONDS, WRONG_SECONDS = 6.0, 5.0             # 미리 정비하는 동안, 틀린 조치 뒤에 멈춰 있는 시간
BUSY = 0.9                                         # 일한 시간이 이 비율을 넘으면 더 빨라질 수 없는 설비로 본다
MIN_LOG = 30.0                                     # 이만큼은 지켜본 뒤에 느린 곳을 정한다 (초)

def _ticks(seconds: float) -> int:
    return round(seconds / TICK)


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
    clean: bool = False                            # True면 고장이 날 때마다 처음부터 다시 센다


LEVELS = (
    Level("plate", 3, "투입구와 출하구를 컨베이어로 이어 철판 3개를 납품하세요", ("press",)),
    Level("part", 5, "중간에 가공기를 놓아 부품 5개를 납품하세요", ("assembler",)),
    Level("product", 5, "조립기에 철판과 부품을 함께 넣어 제품 5개를 납품하세요", ("splitter",)),
    Level("product", 15, "제품 15개를 더 납품하세요", ("press2",)),
    Level("product", 12, "느린 곳을 찾아 1분에 제품 12개를 납품하세요", ("copper", "winder", "maker"), rate=True),
    Level("controller", 5, "구리로 전선을 만들고 제품과 합쳐 제어기 5개를 납품하세요"),
    Level("controller", 10, "1분에 제어기 10개를 납품하세요", rate=True),
    Level("controller", 50, "미리 정비해 고장 없이 제어기 50개를 이어서 납품하세요", clean=True),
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
class Fault:
    fault_id: int
    cause: str
    choices: List[str]
    started: int                                   # 고장 난 틱
    tried: List[str] = field(default_factory=list)


@dataclass
class Condition:
    """설비 한 대의 상태. 철거하면 창고에 남고, 같은 설비를 다시 놓으면 그대로 돌아온다 (다시 놓아 고치는 것을 막는다)"""
    limit: int                                     # 여기까지 닳으면 고장 난다 (틱)
    wear: int = 0                                  # 일한 틱
    rest: int = 0                                  # 정비하거나 틀린 조치를 되돌리느라 멈춰 있을 남은 틱
    fault: Optional[Fault] = None


def _new_log() -> deque:
    return deque(maxlen=_ticks(RATE_WINDOW))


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
    log: deque = field(default_factory=_new_log)               # 최근 1분의 상태 (틱마다 하나)
    cond: Optional[Condition] = None                           # 닳는 설비만


class Plant:
    """공장 하나. apply()로 짓고 sync()로 시계를 보낸다."""

    def __init__(self, layout=None, clock=time.monotonic, progress=None, seed: Optional[int] = None):
        self._rng, self._noise = random.Random(seed), random.Random()      # 센서 흔들림은 묻는 횟수만큼 쓰므로 고장과 따로 뽑는다
        self._faults, self.cared, self.repairs = 0, 0, []                  # 고장 수, 미리 정비한 수, 조치에 걸린 시간들 (초)
        self._store: Dict[str, List[Condition]] = {}                       # 철거한 설비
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
            for u in layout:                       # 새로고침이 공짜 정비가 되지 않도록 닳은 정도도 이어 간다
                cond, wear = self.grid[(u["x"], u["y"])].cond, u.get("wear", 0)
                if type(wear) is not int or not 0 <= wear <= LIFE:
                    raise GameError("저장한 진행 상황을 읽을 수 없습니다")
                if cond:
                    cond.wear = _ticks(wear)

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
        grid, store = dict(self.grid), {k: list(v) for k, v in self._store.items()}
        for op in ops:
            x, y = op.get("x"), op.get("y")
            if type(x) is not int or type(y) is not int or not (0 <= x < WIDTH and 0 <= y < HEIGHT):
                raise GameError("공장 밖입니다")
            old = grid.get((x, y))
            if old and KINDS[old.kind].fixed:
                raise GameError(f"{KINDS[old.kind].name}는 옮기거나 철거할 수 없습니다")
            if op.get("op") == "remove":
                grid.pop((x, y), None)
                if old and old.cond:
                    store.setdefault(KINDS[old.kind].group or old.kind, []).append(old.cond)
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
                if old:
                    grid[(x, y)] = replace(old, kind=kind, dir=d, left=min(old.left, _ticks(KINDS[kind].seconds)),
                                           log=old.log if old.kind == kind else _new_log())
                else:
                    kept = store.get(KINDS[kind].group or kind)
                    grid[(x, y)] = Unit(kind, x, y, d, cond=(kept.pop() if kept else Condition(self._life())) if KINDS[kind].needs else None)
            else:
                raise GameError("할 수 없는 일입니다")
        self.grid, self._store = grid, store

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
                u.log.append(self._status(u))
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
        if u.cond and self._stopped(u.cond):
            return
        if u.left:
            u.left -= 1
            if u.cond and self.wearing():
                u.cond.wear += 1
            u.ready = u.left == 0
        if u.ready:
            ahead = self._ahead(u)
            if ahead and self._accept(ahead, kind.makes, u.dir):
                u.ready = False
        if not u.left and not u.ready and all(u.stock.get(k, 0) >= n for k, n in kind.needs):
            for k, n in kind.needs:
                u.stock[k] -= n
            u.left = _ticks(kind.seconds)

    # ---------- 마모와 고장 ----------

    def wearing(self) -> bool:
        return self.level >= WEAR_LEVEL

    def _life(self) -> int:
        return _ticks(self._rng.uniform(LIFE_MIN, LIFE))

    def _stopped(self, c: Condition) -> bool:
        """이번 틱에 멈춰 있는가. 다 닳았으면 여기서 고장 난다"""
        if c.rest:
            c.rest -= 1
            return True
        if c.fault is None and self.wearing() and c.wear >= c.limit:
            self._faults += 1
            c.fault = Fault(self._faults, *pick_cause(self._rng), self.tick)
            if self.level < len(LEVELS) and LEVELS[self.level].clean:
                self.got = 0
        return c.fault is not None

    def _machine(self, target) -> Unit:
        x, y = (target.get("x"), target.get("y")) if isinstance(target, dict) else (None, None)
        u = self.grid.get((x, y)) if type(x) is int and type(y) is int else None
        if u is None or u.cond is None:
            raise GameError("고치거나 정비할 설비가 없습니다")
        return u

    def care(self, target) -> dict:
        """미리 정비한다. 잠깐 멈추고 새것처럼 된다"""
        c = self._machine(target).cond
        if not self.wearing():
            raise GameError("아직 정비할 필요가 없습니다")
        if c.fault:
            raise GameError("이미 고장 났습니다. 센서값을 보고 조치해 주세요")
        if c.rest:
            raise GameError("이미 정비하고 있습니다")
        c.wear, c.rest, c.limit = 0, _ticks(CARE_SECONDS), self._life()
        self.cared += 1
        return {"message": f"{CARE_SECONDS:g}초 동안 정비합니다"}

    def fix(self, target) -> dict:
        """고장 난 설비에 조치 하나를 해 본다 {x, y, id, action}"""
        c = self._machine(target).cond
        fault, action = c.fault, target.get("action")
        if fault is None or type(target.get("id")) is not int or target["id"] != fault.fault_id:
            raise GameError("이미 끝났거나 없는 고장입니다")
        if c.rest:
            raise GameError("앞의 조치를 되돌리고 있습니다. 잠시 뒤 다시 해 주세요")
        if action not in fault.choices:
            raise GameError("고를 수 없는 조치입니다")
        if action in fault.tried:
            raise GameError("이미 해 본 조치입니다")
        fault.tried.append(action)
        if action != fault.cause:
            c.rest = _ticks(WRONG_SECONDS)
            return {"correct": False, "message": f"센서값이 그대로입니다. {WRONG_SECONDS:g}초 뒤에 다른 조치를 할 수 있습니다."}
        seconds, cause = round((self.tick - fault.started) * TICK, 1), CAUSES[fault.cause]
        self.repairs.append(seconds)
        c.fault, c.wear, c.limit = None, 0, self._life()
        return {"correct": True, "cause": cause.name, "message": cause.why, "seconds": seconds}

    # ---------- 가동률과 느린 곳 ----------

    @staticmethod
    def _share(u: Unit) -> Optional[dict]:
        """최근 1분을 일함·기다림·막힘·멈춤으로 나눈 비율 (%). 합은 반올림 때문에 100과 1~2 다를 수 있다"""
        if not u.log:
            return None
        def part(*names: str) -> int:
            return round(100 * sum(s in names for s in u.log) / len(u.log))
        return {"working": part("working"), "waiting": part("waiting"), "blocked": part("blocked"), "stopped": part("broken", "care")}

    def bottleneck(self) -> Optional[list]:
        """공장이 더 빨라지지 못하게 하는 곳 [x, y]. 쉬지 않고 일하는데도 모자란 설비를 고르고, 없으면 다 내보내고 있는 투입구를 고른다"""
        if not self._recent:                       # 출하가 없으면 느린 것이 아니라 아직 이어지지 않은 것이다
            return None
        busy = []
        for u in self.grid.values():
            if KINDS[u.kind].makes and len(u.log) >= _ticks(MIN_LOG):
                share = sum(s == "working" for s in u.log) / len(u.log)
                if share >= BUSY:
                    busy.append((u.cond is not None, share, u))
        if not busy:
            return None
        u = max(busy, key=lambda b: b[:2])[2]
        return [u.x, u.y]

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
        if u.cond and (u.cond.fault or u.cond.rest):
            return "broken" if u.cond.fault else "care"
        return "blocked" if u.ready else "working" if u.left else "waiting"

    def _units(self) -> List[dict]:
        out = []
        for u in self.grid.values():
            one = {"kind": u.kind, "x": u.x, "y": u.y, "dir": u.dir}
            if u.kind != "belt":
                one["status"] = self._status(u)
                if KINDS[u.kind].makes:
                    one["share"] = self._share(u)
                if u.cond and self.wearing():
                    c = u.cond
                    one["wear"] = int(LIFE if c.fault else min(c.wear * TICK, LIFE))
                    if c.rest:
                        one["rest"] = round(c.rest * TICK, 1)
                    if c.fault:
                        seconds = (self.tick - c.fault.started) * TICK
                        one["fault"] = {"id": c.fault.fault_id, "seconds": round(seconds), "sensors": read_sensors(self._noise, c.fault.cause, seconds),
                                        "actions": [{"id": a, "text": CAUSES[a].action, "tried": a in c.fault.tried} for a in c.fault.choices]}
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
                "goal": goal, "bottleneck": self.bottleneck(), "wearing": self.wearing(),
                "upkeep": {"faults": self._faults, "cared": self.cared,
                           "mttr_sec": round(sum(self.repairs) / len(self.repairs), 1) if self.repairs else None},
                "level": self.level, "got": self.got, "unlocked": [k for k in KINDS if k in self.unlocked()]}


def rules() -> dict:
    """화면이 처음 한 번 받는 값"""
    return {"width": WIDTH, "height": HEIGHT, "tick_seconds": TICK, "items": ITEMS, "max_ops": MAX_OPS, "levels": len(LEVELS),
            "life": LIFE, "care_at": CARE_AT, "care_seconds": CARE_SECONDS,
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

    def upkeep(self, game_id: str, what: str, target) -> dict:
        """what: fix(고장 조치) 또는 care(미리 정비)"""
        plant = self._get(game_id)
        result = plant.fix(target) if what == "fix" else plant.care(target)
        return {**plant.state(), "result": result}
