import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from cardnews.ego_runner import EgoError, build_script, run_collect
from cardnews.trends import TrendStore

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 10, 22, 0, tzinfo=KST)


def test_build_script_fills_config_and_filters_bad_names(tmp_path):
    script, out = build_script(["@health_kr", "bad name", "ok.one"], tmp_path, NOW)
    text = script.read_text(encoding="utf-8")
    assert "__CONFIG__" not in text
    assert '"channels": ["health_kr", "ok.one"]' in text
    assert out == tmp_path / "ego_results.json" and "ego_results.json" in text


def test_build_script_requires_a_valid_channel(tmp_path):
    with pytest.raises(EgoError):
        build_script(["bad name"], tmp_path, NOW)


def test_build_script_caps_channel_count(tmp_path):
    script, _ = build_script([f"ch{i}" for i in range(30)], tmp_path, NOW)
    cfg = json.loads(script.read_text(encoding="utf-8").split("const CONFIG = ")[1].split(";\n")[0])
    assert len(cfg["channels"]) == 10


def _fake_run(payload):
    def run(cmd, **kw):
        script = cmd[-1].split("'")[1]
        # 스크립트가 결과를 쓴 것처럼 흉내
        text = open(script.replace("file:///", ""), encoding="utf-8").read()
        path = text.split('"out_path": "')[1].split('"')[0]
        open(path, "w", encoding="utf-8").write(json.dumps(payload))
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    return run


def test_run_collect_imports_results(tmp_path):
    store = TrendStore(tmp_path / "trends.json")
    payload = {"scraped_at": NOW.isoformat(), "stopped": None, "notes": [{"channel": "mealog__"}],
               "results": [{"channel": "health_kr", "href": "/health_kr/p/AbC/", "alt": "", "date": "2026-12-10",
                            "likes": "100", "comments": "5", "caption": "물 마시기"}]}
    new, msg = run_collect(["health_kr"], tmp_path, store, NOW, runner=_fake_run(payload), ego_path="ego")
    assert new == 1 and "mealog__" in msg
    assert store.get("ego-AbC").caption == "물 마시기"


def test_run_collect_reports_stop_and_missing_output(tmp_path):
    store = TrendStore(tmp_path / "trends.json")
    payload = {"scraped_at": NOW.isoformat(), "stopped": {"channel": "x", "url": "u"}, "notes": [], "results": []}
    _, msg = run_collect(["x"], tmp_path, store, NOW, runner=_fake_run(payload), ego_path="ego")
    assert "멈췄" in msg
    never = lambda cmd, **kw: SimpleNamespace(returncode=1, stdout="", stderr="boom")
    with pytest.raises(EgoError):
        run_collect(["x"], tmp_path, store, NOW, runner=never, ego_path="ego")
