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


def _fake_post_run(payload, seen=None):
    def run(cmd, **kw):
        script = cmd[-1].split("'")[1]
        text = open(script.replace("file:///", ""), encoding="utf-8").read()
        if seen is not None:
            seen.append(text)
        path = text.split('"out_path": "')[1].split('"')[0]
        open(path, "w", encoding="utf-8").write(json.dumps(payload))
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    return run


def test_read_post_returns_caption_and_image(tmp_path):
    from cardnews.ego_runner import read_post
    seen = []
    run = _fake_post_run({"caption": "물 마시기 팁", "image": "https://cdn/x.jpg", "stopped": None}, seen)
    info = read_post("https://www.instagram.com/health_kr/p/AbC/", tmp_path, NOW, runner=run, ego_path="ego")
    assert info == {"caption": "물 마시기 팁", "image": "https://cdn/x.jpg", "stopped": None}
    assert '"href": "/health_kr/p/AbC/"' in seen[0] and "__CONFIG__" not in seen[0]


def test_read_post_rejects_non_instagram_links_and_missing_output(tmp_path):
    from cardnews.ego_runner import read_post
    with pytest.raises(EgoError):
        read_post("https://evil.example/p/AbC/", tmp_path, NOW, runner=_fake_post_run({}), ego_path="ego")
    never = lambda cmd, **kw: SimpleNamespace(returncode=1, stdout="", stderr="boom")
    with pytest.raises(EgoError):
        read_post("https://www.instagram.com/p/AbC/", tmp_path, NOW, runner=never, ego_path="ego")


def test_download_image_saves_valid_image_only(tmp_path):
    import io
    from PIL import Image
    from cardnews.ego_runner import download_image
    buf = io.BytesIO()
    Image.new("RGB", (40, 50), "red").save(buf, "PNG")

    class Http:
        def __init__(self, status, content):
            self.status, self.content = status, content

        def get(self, url, **kw):
            return SimpleNamespace(status_code=self.status, content=self.content)
    dest = tmp_path / "t" / "a.jpg"
    assert download_image("https://cdn/a", dest, http=Http(200, buf.getvalue())) == dest
    assert Image.open(dest).size == (40, 50)
    assert download_image("https://cdn/a", tmp_path / "b.jpg", http=Http(200, b"not image")) is None
    assert download_image("https://cdn/a", tmp_path / "c.jpg", http=Http(403, b"")) is None
    assert download_image("", tmp_path / "d.jpg", http=Http(200, buf.getvalue())) is None
