import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from cardnews.backgrounds import BackgroundPool
from cardnews.config import Settings
from cardnews.models import Post
from cardnews.pipeline import STAGES, StageTracker, assign_slots, generate_batch, pipeline_status
from cardnews.safety import DISCLAIMER
from cardnews.store import Store
from cardnews.topics import CATEGORIES, TopicBank

KST = ZoneInfo("Asia/Seoul")
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=KST)


def post_json(title="제목"):
    return json.dumps({
        "title": title,
        "cards": [{"heading": f"포인트 {i}", "body": "정확한 설명"} for i in range(4)],
        "caption": "캡션", "hashtags": ["#a", "#b", "#c", "#d", "#e"], "sources": ["출처"],
    }, ensure_ascii=False)


class Chain:
    """글 작성 요청에는 JSON, 안전 점검 요청에는 issues 빈 목록을 준다. bad 집합의 주제는 엉망으로."""

    def __init__(self, bad_topics=()):
        self.bad = set(bad_topics)

    def generate(self, prompt, start=0):
        if '"issues"' in prompt:
            return '{"issues": []}', "fake"
        if any(t in prompt for t in self.bad):
            return "엉망인 응답", "fake"
        return post_json(), "fake"


@pytest.fixture
def env(tmp_path):
    s = Settings(data_dir=tmp_path / "data", pool_dir=tmp_path / "bg")
    seed = tmp_path / "seed.yaml"
    seed.write_text("\n".join(f"{c}:\n  - {c} 첫째 주제\n  - {c} 둘째 이야기" for c in CATEGORIES), encoding="utf-8")
    return dict(settings=s, store=Store(tmp_path / "data/posts.json"),
                bank=TopicBank(tmp_path / "data/topics.json", seed),
                pool=BackgroundPool(tmp_path / "bg", tmp_path / "data/bg.json"),
                tracker=StageTracker(tmp_path / "data/pipeline.json"))


def run(env, n, chain=None):
    return generate_batch(n, env["settings"], env["store"], env["bank"], chain or Chain(), env["pool"],
                          env["tracker"], NOW)


def test_generate_batch_returns_n_drafts_in_distinct_categories(env):
    posts = run(env, 5)
    assert len(posts) == 5
    assert {p.category for p in posts} == set(CATEGORIES)
    assert all(p.status == "draft" for p in env["store"].list())


def test_one_writer_failure_keeps_other_posts_and_marks_write_failed(env):
    posts = run(env, 3, Chain(bad_topics=[f"{CATEGORIES[1]} 첫째 주제"]))
    assert len(posts) == 2
    st = env["tracker"].get()["write"]
    assert st["state"] == "failed" and CATEGORIES[1] in st["message"]
    assert env["tracker"].get()["image"]["state"] == "done"


def test_engine_returns_garbage_for_one_post_does_not_abort_batch(env):
    posts = run(env, 5, Chain(bad_topics=[f"{CATEGORIES[0]} 첫째 주제"]))
    assert len(posts) == 4


def test_posts_have_image_files_and_disclaimer_in_caption(env):
    p = run(env, 1)[0]
    assert len(p.image_files) == 6
    assert all((env["settings"].data_dir / "images" / p.id).exists() for _ in [0])
    assert p.caption.endswith(DISCLAIMER)


def test_used_topics_are_not_reused_next_batch(env):
    first = {p.topic for p in run(env, 5)}
    second = {p.topic for p in run(env, 5)}
    assert not first & second


def test_assign_slots_uses_settings_order_with_kst_offset():
    got = assign_slots(3, date(2026, 12, 1), Settings())
    assert got == ["2026-12-01T07:30:00+09:00", "2026-12-01T08:30:00+09:00", "2026-12-01T12:00:00+09:00"]


def test_assign_slots_beyond_slot_list_adds_30_minutes_after_last():
    got = assign_slots(8, date(2026, 12, 1), Settings())
    assert got[-2:] == ["2026-12-01T20:30:00+09:00", "2026-12-01T21:00:00+09:00"]


def test_assign_slots_over_daily_cap_raises():
    with pytest.raises(ValueError):
        assign_slots(9, date(2026, 12, 1), Settings())


def test_pipeline_status_marks_upload_failed_when_any_post_failed(env):
    env["store"].add(Post(id="a", topic="t", category="c", status="failed"))
    env["store"].add(Post(id="b", topic="t", category="c", status="published"))
    st = pipeline_status(env["store"], env["tracker"])
    assert set(st) == set(STAGES)
    assert st["upload"] == "failed"
    assert st["approval"] == "done"


def test_pipeline_status_approval_waiting_when_drafts_exist(env):
    env["store"].add(Post(id="a", topic="t", category="c", status="draft"))
    assert pipeline_status(env["store"], env["tracker"])["approval"] == "running"


def test_unexpected_exception_in_writer_fails_only_that_post(env, monkeypatch):
    import cardnews.pipeline as pl
    real = pl.generate_post
    calls = {"n": 0}

    def flaky(chain, topic, index):
        calls["n"] += 1
        if calls["n"] == 1:
            raise AttributeError("'str' object has no attribute 'get'")
        return real(chain, topic, index)
    monkeypatch.setattr(pl, "generate_post", flaky)
    posts = run(env, 3)
    assert len(posts) == 2
    assert env["tracker"].get()["write"]["state"] == "failed"


class PhotoChain(Chain):
    def generate(self, prompt, start=0):
        if '"issues"' in prompt:
            return '{"issues": []}', "fake"
        d = json.loads(post_json("채소 4가지"))
        d["cover_photo_prompt"] = "채소 모음"
        d["points"] = ["**브로콜리** 먹기", "**마늘** 먹기", "**양배추** 먹기", "**당근** 먹기"]
        del d["cards"]
        return json.dumps(d, ensure_ascii=False), "fake"


def test_photo_posts_saved_pending_and_rendered_now(env):
    made = run(env, 1, chain=PhotoChain())
    p = env["store"].get(made[0].id)
    assert p.is_photo_post and p.photos_state == "pending"
    assert len(p.image_files) == 2 and p.cards == []  # 사진 전에도 미리보기 카드가 있다
