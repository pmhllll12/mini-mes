"""
저장된 게임 기록(logs/*.json)을 날짜별로 넘겨 보는 HTML 한 개로 만든다. LLM을 부르지 않는다.

  python play.py --strategy condition --seed 1 2 3 --log-dir logs   # 비교선으로 쓸 센서 규칙 기록
  python replay.py                                                  # logs/replay.html 생성
"""
import argparse
import json
from pathlib import Path

HERE = Path(__file__).parent


def load_runs(log_dir: Path) -> list:
    runs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(log_dir.glob("*-*.json"))]
    return [r for r in runs if r.get("days") and "summary" in r]


def render(runs: list) -> str:
    # "<"를 바꿔 두면 기록 안의 문자열이 script 태그를 닫을 수 없다
    data = json.dumps(runs, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    page = (HERE / "replay_template.html").read_text(encoding="utf-8")
    # 그림 코드는 실시간 화면과 같이 쓰는 web/scene.js를 넣는다. 기록은 맨 나중에 넣어 그 안의 글자가 바뀌지 않게 한다
    page = page.replace("__SCENE__", (HERE / "web" / "scene.js").read_text(encoding="utf-8"))
    return page.replace("__RUNS__", data)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--log-dir", type=Path, default=HERE / "logs")
    parser.add_argument("--out", type=Path, default=HERE / "logs" / "replay.html")
    args = parser.parse_args()
    runs = load_runs(args.log_dir)
    if not runs:
        parser.error(f"{args.log_dir}에 게임 기록이 없습니다. play.py를 --log-dir와 함께 먼저 실행하세요.")
    args.out.write_text(render(runs), encoding="utf-8")
    print(f"{len(runs)}판 → {args.out}")


if __name__ == "__main__":
    main()
