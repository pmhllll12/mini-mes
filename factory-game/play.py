"""
전략을 여러 시드로 돌려 비교한다.

  python play.py                                  # 기준 전략 3개를 연습용 시드 30개로 비교
  python play.py --strategy condition --seed 7 --verbose
  python play.py --log-dir logs                   # 날짜별 관측·결정·결과를 JSON으로 저장 (재생 화면용)
  python play.py --strategy single --seed 1 --log-dir logs   # LLM 에이전트 (Claude 구독 사용량을 씀, 하루 1회 이상 호출)

연습용(dev)과 최종 평가용(test) 시드를 나눈다. 전략을 고치는 동안에는 dev만 쓰고 test는 마지막에 한 번만 쓴다.
"""
import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import mean, stdev

from agents import AGENTS
from claude_cli import ClaudeCLI
from engine import FactoryGame
from strategies import STRATEGIES

SEED_SETS = {"dev": range(1, 31), "test": range(1001, 1031)}


def play(strategy, seed: int) -> dict:
    game, days = FactoryGame(seed), []
    rules, is_llm = game.rules(), hasattr(strategy, "record")
    while not game.done:
        obs = game.observe()
        if is_llm:
            decision = strategy.decide(obs, rules, game.validate)
        else:
            decision = strategy.decide(obs, rules)
        result = game.step(decision)
        days.append({"observation": obs, "decision": decision.__dict__, "result": result})
        if is_llm:
            days[-1]["analysis"], days[-1]["opinions"] = strategy.last_analysis, strategy.last_opinions
            days[-1]["enforced_maintenance"] = strategy.last_enforced
            strategy.record(obs, decision, result)
    run = {"strategy": strategy.name, "rules": rules, "days": days, "summary": game.summary()}
    if is_llm:
        run["llm"] = strategy.stats()
    return run


def save(game: dict, log_dir) -> None:
    if log_dir:
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / f"{game['strategy']}-{game['summary']['seed']}.json"
        path.write_text(json.dumps(game, ensure_ascii=False, indent=1), encoding="utf-8")


def compare(runs: dict) -> list:
    """전략별 요약. 첫 전략을 기준으로 같은 시드끼리 이익 차이를 낸다."""
    base = [r["summary"]["profit"] for r in next(iter(runs.values()))]
    rows = []
    for name, games in runs.items():
        s = [g["summary"] for g in games]
        profits = [x["profit"] for x in s]
        done = sum(x["orders_on_time"] + x["orders_late"] for x in s)
        rows.append({
            "strategy": name, "games": len(s), "profit_mean": round(mean(profits)),
            "profit_stdev": round(stdev(profits)) if len(s) > 1 else 0,
            "profit_min": min(profits), "profit_max": max(profits),
            "wins_vs_first": sum(p > b for p, b in zip(profits, base)),
            "bankrupt": sum(x["bankrupt"] for x in s),
            "on_time_rate": round(sum(x["orders_on_time"] for x in s) / done, 3) if done else None,
            "breakdowns_mean": round(mean(x["breakdowns"] for x in s), 1),
            "maintenances_mean": round(mean(x["maintenances"] for x in s), 1),
        })
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--strategy", choices=["all", *STRATEGIES, *AGENTS], default="all",
                        help="all은 LLM 없는 기준 전략만")
    parser.add_argument("--seeds", choices=list(SEED_SETS), default="dev")
    parser.add_argument("--seed", type=int, nargs="+", help="지정한 시드만 실행")
    parser.add_argument("--workers", type=int, default=1, help="LLM 게임을 동시에 돌리는 수")
    parser.add_argument("--log-dir", type=Path)
    parser.add_argument("--model", default="claude-sonnet-5-5", help="LLM 에이전트가 쓸 모델")
    parser.add_argument("--effort", default="medium")
    parser.add_argument("--verbose", action="store_true", help="날짜별 진행을 출력")
    args = parser.parse_args()

    seeds = args.seed if args.seed else SEED_SETS[args.seeds]
    names = list(STRATEGIES) if args.strategy == "all" else [args.strategy]
    if args.strategy in AGENTS:
        llm = ClaudeCLI(args.model, args.effort, Path(__file__).parent / "logs" / "cache")

        def run(seed: int) -> dict:
            game = play(AGENTS[args.strategy](llm, lambda t: print(f"[시드 {seed}] {t}", flush=True)), seed)
            save(game, args.log_dir)   # 다른 판이 실패해도 끝난 판은 남긴다
            return game

        with ThreadPoolExecutor(args.workers) as pool:
            runs = {args.strategy: list(pool.map(run, seeds))}
    else:
        runs = {name: [play(STRATEGIES[name](), seed) for seed in seeds] for name in names}

    for name, games in runs.items():
        for game in games:
            save(game, args.log_dir)
            if "llm" in game:
                print(f"[{name}] 시드 {game['summary']['seed']} {args.model}/{args.effort}: {game['llm']}")
            if args.verbose:
                print(f"\n[{name}] 시드 {game['summary']['seed']}")
                for d in game["days"]:
                    r = d["result"]
                    events = ", ".join(" ".join(str(v) for v in e.values()) for e in r["events"])
                    print(f"{r['day']:>2}일 생산 {sum(r['produced'].values()):>3} 출하 {r['shipped']:>3} "
                          f"손익 {r['day_profit']:>11,} 현금 {r['cash']:>11,}  {events}")

    print(f"\n{'전략':<11}{'평균 이익':>12}{'표준편차':>12}{'최저':>12}{'최고':>12}{'첫 전략에 승':>9}{'파산':>5}"
          f"{'납기 준수':>7}{'고장':>6}{'정비':>6}")
    for r in compare(runs):
        on_time = f"{r['on_time_rate']:.1%}" if r["on_time_rate"] is not None else "-"
        print(f"{r['strategy']:<13}{r['profit_mean']:>14,}{r['profit_stdev']:>14,}{r['profit_min']:>14,}"
              f"{r['profit_max']:>14,}{r['wins_vs_first']:>9}/{r['games']}{r['bankrupt']:>6}{on_time:>10}"
              f"{r['breakdowns_mean']:>7}{r['maintenances_mean']:>7}")


if __name__ == "__main__":
    main()
