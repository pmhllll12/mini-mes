from play import play
from replay import load_runs, render
from strategies import STRATEGIES


def test_render_embeds_runs_without_closing_script():
    run = play(STRATEGIES["condition"](), 1)
    run["days"][0]["decision"]["note"] = "</script><b>"
    html = render([run])
    assert "__RUNS__" not in html
    assert "</script><b>" not in html


def test_load_runs_skips_files_that_are_not_games(tmp_path):
    (tmp_path / "other-1.json").write_text("{}", encoding="utf-8")
    assert load_runs(tmp_path) == []
