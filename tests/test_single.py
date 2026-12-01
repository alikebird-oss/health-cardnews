import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

from cardnews.backgrounds import BackgroundPool
from cardnews.config import Settings
from cardnews.models import Card, Post
from cardnews.publish_job import run
from cardnews.publisher import InstagramClient, PublishError
from cardnews.renderer import render, render_single, single_card_lines
from cardnews.safety import DISCLAIMER
from tests.test_publisher import Http
from tests.test_publish_job import Client, read, write
from tests.test_web import add_post, ctx  # noqa: F401  (fixture)

KST = ZoneInfo("Asia/Seoul")
S = Settings()


def post(fmt="single"):
    return Post(id="s1", topic="t", category="수면·스트레스·멘탈", title="낮잠은 20분이 딱 좋아요", format=fmt,
                cards=[Card(f"포인트 {i}", "설명") for i in range(5)], caption="c")


def test_render_single_outputs_one_1080x1350_jpeg_with_disclaimer(tmp_path):
    pool = BackgroundPool(tmp_path / "bg", tmp_path / "h.json")
    res = render_single(post(), pool, S, tmp_path / "out")
    assert [f.name for f in res.files] == ["card_01.jpg"]
    with Image.open(res.files[0]) as im:
        assert im.size == (1080, 1350) and im.format == "JPEG"
    lines = single_card_lines(post())
    assert DISCLAIMER in lines and "포인트 0" in " ".join(lines) and "포인트 3" not in " ".join(lines)


def test_render_dispatches_by_format(tmp_path):
    pool = BackgroundPool(tmp_path / "bg", tmp_path / "h.json")
    assert len(render(post("single"), pool, S, tmp_path / "a").files) == 1
    assert len(render(post("carousel"), pool, S, tmp_path / "b").files) == 7


def test_switching_format_removes_old_card_files(tmp_path):
    pool = BackgroundPool(tmp_path / "bg", tmp_path / "h.json")
    render(post("carousel"), pool, S, tmp_path / "o")
    render(post("single"), pool, S, tmp_path / "o")
    assert [p.name for p in (tmp_path / "o").glob("card_*.jpg")] == ["card_01.jpg"]


def test_publish_single_calls_media_then_publish_without_children():
    http = Http()
    client = InstagramClient("IGID", "TOK", "v27.0", http=http, sleep=lambda s: None)
    assert client.publish_single("https://x/publish/s1/card_01.jpg", "캡션") == "MEDIA1"
    posts = [c for c in http.calls if c[0] == "POST"]
    assert posts[0][2] == {"image_url": "https://x/publish/s1/card_01.jpg", "caption": "캡션"}
    assert posts[1][1].endswith("/IGID/media_publish") and posts[1][2] == {"creation_id": "C1"}
    assert len(posts) == 2


def test_validate_single_requires_exactly_one_jpeg():
    client = InstagramClient("IGID", "TOK", "v27.0", http=Http(), sleep=lambda s: None)
    with pytest.raises(PublishError):
        client.publish_single("https://x/a.png", "c")
    with pytest.raises(PublishError):
        client.publish_single("https://x/a.jpg", "가" * 2201)


def test_publish_job_uses_single_path_for_single_format(tmp_path):
    write(tmp_path, "s", format="single", image_urls=["https://x/card_01.jpg"])

    class SingleClient(Client):
        def publish_single(self, url, caption):
            self.calls.append(("single", url))
            return "S1"
    c = SingleClient()
    run(tmp_path, c, datetime(2026, 12, 1, 13, 0, tzinfo=KST), daily_cap=8)
    assert c.calls == [("single", "https://x/card_01.jpg")]
    assert read(tmp_path, "s")["media_id"] == "S1"


def test_format_toggle_rerenders_and_returns_to_draft(ctx):  # noqa: F811
    deps, c = ctx
    add_post(deps, status="approved", scheduled_at="2026-12-01T12:00:00+09:00")
    c.post("/post/p1/format", data={"format": "single"})
    p = deps.store.get("p1")
    assert p.format == "single" and len(p.image_files) == 1 and p.status == "draft"
    c.post("/post/p1/format", data={"format": "carousel"})
    assert len(deps.store.get("p1").image_files) == 6
    assert c.post("/post/p1/format", data={"format": "weird"}).status_code == 400


def test_single_bullets_use_glyph_available_in_malgun_gothic():
    # 맑은 고딕에는 ✓ 글리프가 없어 네모(□)로 나온다. 마무리 카드와 같은 가운뎃점을 쓴다.
    points = single_card_lines(post())[1:-1]
    assert all(p.startswith("· ") for p in points)
