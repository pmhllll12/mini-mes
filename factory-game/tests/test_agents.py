"""LLM 에이전트의 프롬프트·재시도·기록 검증. 가짜 LLM을 써서 실제 호출은 하지 않는다."""
import json

from agents import SingleAgent
from claude_cli import ClaudeCLI
from play import play

USAGE = {"calls": 1, "seconds": 2.0, "input_tokens": 100, "output_tokens": 10, "cost_usd": 0.01}


def answer(**changes):
    return {"analysis": "근거", "production": {"EQ-001": 0, "EQ-002": 0, "EQ-003": 0}, "maintenance": [],
            "inspection": "none", "accept_orders": [], "buy_material": 0, "note": "쉼", **changes}


class FakeLLM:
    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    def __call__(self, system, user, schema):
        self.prompts.append((system, user))
        return (self.answers.pop(0) if self.answers else answer()), USAGE


def test_single_agent_plays_a_game_and_counts_usage():
    llm = FakeLLM()
    run = play(SingleAgent(llm), 1)
    days = len(run["days"])
    assert run["llm"]["calls"] == days == len(llm.prompts)
    assert run["llm"]["cost_usd"] == round(0.01 * days, 4) and run["days"][0]["analysis"] == "근거"
    json.dumps(run)


def test_invalid_decision_is_retried_with_reasons():
    llm = FakeLLM(answer(production={"EQ-001": 999, "EQ-002": 0, "EQ-003": 0}))
    run = play(SingleAgent(llm), 1)
    assert "거부된 이유" not in llm.prompts[0][1] and "0~100 정수" in llm.prompts[1][1]
    assert run["llm"]["invalid_decisions"] == 1 and run["llm"]["fallbacks"] == 0


def test_gives_up_after_repeated_invalid_decisions():
    llm = FakeLLM(*[answer(buy_material=-1)] * 3)
    run = play(SingleAgent(llm), 1)
    assert run["llm"]["fallbacks"] == 1 and "하루 쉼" in run["days"][0]["decision"]["note"]


def test_prompt_shows_history_but_not_hidden_state():
    work = answer(production={"EQ-001": 100, "EQ-002": 100, "EQ-003": 0}, inspection="sample")
    llm = FakeLLM(work, work)
    play(SingleAgent(llm), 1)
    system, third_day = llm.prompts[2]
    assert "{" not in system                       # 규칙 값이 모두 채워졌다
    assert third_day.count('"vibration"') >= 4     # 이틀치 센서 기록
    assert '"day_profit"' in third_day
    for hidden in ('"wear"', "spike", "seed", "4.5"):
        assert hidden not in system
    for hidden in ('"wear"', "spike", "seed"):
        assert hidden not in third_day


def test_cached_answer_is_not_requested_again(tmp_path, monkeypatch):
    llm = ClaudeCLI("m", "low", tmp_path)
    calls = []
    monkeypatch.setattr(llm, "_run", lambda *a: calls.append(a) or ({"x": 1}, USAGE))
    assert llm("s", "u", {}) == llm("s", "u", {}) == ({"x": 1}, USAGE)
    llm("s", "다른 질문", {})
    assert len(calls) == 2
