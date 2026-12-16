"""
Claude Code 헤드리스 모드(`claude -p`)로 LLM을 부른다. API 크레딧이 아니라 로그인된 구독 사용량을 쓴다.

- 도구·설정 파일·MCP·슬래시 명령을 끄고 빈 폴더에서 실행한다 (프로젝트 CLAUDE.md가 섞이지 않게)
- 자식 프로세스 환경에서 API 키를 지워 구독 로그인으로 인증되게 한다
- 같은 요청의 응답은 cache_dir에 저장해, 중간에 끊긴 게임을 다시 돌려도 이미 받은 날은 다시 부르지 않는다
"""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

WORKDIR = Path(tempfile.gettempdir()) / "factory_game_cli"
TIMEOUT_SEC = 300
ATTEMPTS = 3


class LLMError(RuntimeError):
    pass


class ClaudeCLI:
    def __init__(self, model: str, effort: str, cache_dir: Path):
        self.model, self.effort, self.cache_dir = model, effort, Path(cache_dir)

    def __call__(self, system: str, user: str, schema: dict) -> tuple[dict, dict]:
        """(구조화 출력, 사용량). 사용량의 seconds·cost_usd는 처음 호출했을 때의 값이다."""
        key = json.dumps([self.model, self.effort, system, user, schema], ensure_ascii=False)
        path = self.cache_dir / f"{hashlib.sha256(key.encode()).hexdigest()[:24]}.json"
        if path.exists():
            saved = json.loads(path.read_text(encoding="utf-8"))
            return saved["data"], saved["usage"]
        for attempt in range(1, ATTEMPTS + 1):
            try:
                data, usage = self._run(system, user, schema)
                break
            except (LLMError, subprocess.TimeoutExpired) as e:
                if attempt == ATTEMPTS:
                    raise LLMError(f"{ATTEMPTS}번 실패: {e}") from e
                time.sleep(5 * attempt)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"data": data, "usage": usage}, ensure_ascii=False), encoding="utf-8")
        return data, usage

    def _run(self, system: str, user: str, schema: dict) -> tuple[dict, dict]:
        exe = shutil.which("claude")
        if not exe:
            raise LLMError("claude CLI를 찾을 수 없습니다 (Claude Code 설치·로그인 필요)")
        env = {k: v for k, v in os.environ.items()
               if k not in ("ANTHROPIC_API_KEY", "CLAUDE_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        WORKDIR.mkdir(exist_ok=True)
        started = time.perf_counter()
        proc = subprocess.run(
            [exe, "-p", "--model", self.model, "--effort", self.effort, "--system-prompt", system,
             "--json-schema", json.dumps(schema, ensure_ascii=False), "--tools", "", "--setting-sources", "",
             "--disable-slash-commands", "--strict-mcp-config", "--no-session-persistence", "--output-format", "json"],
            input=user, capture_output=True, text=True, encoding="utf-8", cwd=WORKDIR, env=env, timeout=TIMEOUT_SEC)
        try:
            out = json.loads(proc.stdout)
        except json.JSONDecodeError:
            detail = (proc.stderr or proc.stdout or "").strip()[:300]
            raise LLMError(f"출력 해석 실패 (exit {proc.returncode}): {detail}") from None
        if out.get("is_error") or not isinstance(out.get("structured_output"), dict):
            raise LLMError(f"{out.get('subtype')}: {str(out.get('result', ''))[:300]}")
        u = out.get("usage", {})
        return out["structured_output"], {
            "calls": 1,
            "seconds": round(time.perf_counter() - started, 1),
            "input_tokens": sum(u.get(k, 0) for k in ("input_tokens", "cache_read_input_tokens",
                                                      "cache_creation_input_tokens")),
            "output_tokens": u.get("output_tokens", 0),
            "cost_usd": out.get("total_cost_usd", 0),   # API 정가로 환산한 값 (구독에서는 청구되지 않음)
        }
