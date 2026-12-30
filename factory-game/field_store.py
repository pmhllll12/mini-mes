"""
현장 모드의 조치 이력을 mini-mes API에 저장한다 (표준 라이브러리만. DB에 직접 연결하지 않는다).

- MES_API_URL이 없으면 저장하지 않고, 화면에는 이번 판의 이력만 메모리에서 보여 준다
- api가 꺼져 있으면 메모리에 두었다가 다시 보낸다. 게임 서버를 다시 켜면 보내지 못한 것은 사라진다
- 함수는 응답을 기다리므로 이벤트 루프에서 바로 부르지 말고 스레드에서 부른다 (live_server.py)
"""
import json
import logging
import threading
import urllib.error
import urllib.request
from collections import deque
from typing import List, Optional

TIMEOUT = 3
MAX_PENDING = 1000                     # 넘으면 오래된 것부터 버린다
KEEP_ON = (408, 425, 429)              # 다시 보내면 될 수 있는 4xx
logger = logging.getLogger("factory-game-live")


class FieldStore:
    def __init__(self, url: str = ""):
        self.url = url.strip().rstrip("/")
        self.pending: deque = deque(maxlen=MAX_PENDING)
        self._sending = threading.Lock()

    def add(self, record: dict) -> None:
        if self.url:
            self.pending.append(record)

    def _call(self, path: str, body: Optional[dict] = None) -> dict:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.url + path, data=data, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return json.load(response)

    def flush(self) -> bool:
        """밀린 이력을 순서대로 보낸다. api에 닿지 못하면 남겨 두고 False"""
        with self._sending:
            while self.pending:
                record = self.pending[0]
                try:
                    self._call("/field-incidents", record)
                except urllib.error.HTTPError as e:
                    if e.code >= 500 or e.code in KEEP_ON:
                        logger.warning("조치 이력 저장 실패, 다시 보냅니다: HTTP %s", e.code)
                        return False
                    logger.error("조치 이력을 api가 거부해 버립니다: HTTP %s", e.code)   # 다시 보내도 같으므로 뒤의 것을 막지 않는다
                except (OSError, ValueError) as e:
                    logger.warning("조치 이력 저장 실패, 다시 보냅니다: %s", type(e).__name__)
                    return False
                if self.pending and self.pending[0] is record:
                    self.pending.popleft()
        return True

    def history(self, play_id: str, limit: int, local: List[dict]) -> dict:
        """{saved, items, play, all}. 저장소에서 읽지 못하면 이번 판의 메모리 이력(local)으로 대신한다"""
        if self.url and self.flush():
            try:
                return {"saved": True, **self._call(f"/field-incidents?play_id={play_id}&limit={limit}")}
            except (OSError, ValueError) as e:
                logger.warning("조치 이력 조회 실패: %s", type(e).__name__)
        times = [r["duration_sec"] for r in local]
        return {"saved": False, "items": local[::-1][:limit], "all": None,
                "play": {"count": len(times), "mttr_sec": round(sum(times) / len(times), 1) if times else None}}
