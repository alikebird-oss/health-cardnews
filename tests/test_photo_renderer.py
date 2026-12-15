from PIL import Image

from cardnews import renderer
from cardnews.config import Settings
from cardnews.imagegen import photo_dir
from cardnews.models import Card, Post
from cardnews.photo_renderer import (TRUNCATED, _split_digits, footer_lines, post_points, render_photo_post,
                                     split_points)
from cardnews.safety import DISCLAIMER
from tests.helpers import make_image

SHORT = ["낮잠은 **20분** 이내가 좋아요", "**오후 3시** 전에 자요", "깨면 **햇빛**을 보세요"]
LONG = [f"{i}번째 문장은 **핵심어**를 담아 사십 자 가까이 길게 써 봅니다 정말로요" for i in range(6)]


def photo_post(points=SHORT, cover="slot_00.png"):
    return Post(id="p1", topic="t", category="수면·스트레스·멘탈", title="낮잠은 몇 분? 꼭 알아둘 3가지",
                cover_photo_prompt="소파", cover_photo=cover, cover_photo_source="codex",
                points=list(points), sources=["대한수면학회"])


def with_photo(tmp_path, post):
    s = Settings(data_dir=tmp_path / "data")
    d = photo_dir(s, post.id)
    d.mkdir(parents=True, exist_ok=True)
    if post.cover_photo:
        make_image(d / post.cover_photo, size=(900, 1125))
    return s


def test_short_points_make_two_cards(tmp_path):
    post = photo_post()
    res = render_photo_post(post, None, with_photo(tmp_path, post), tmp_path / "out")
    assert [f.name for f in res.files] == ["card_01.jpg", "card_02.jpg"]
    for f in res.files:
        with Image.open(f) as im:
            assert im.size == (1080, 1350)
    assert res.background is None and res.used_fallback is False and post.warnings == []


def test_long_points_make_three_cards(tmp_path):
    post = photo_post(LONG)
    res = render_photo_post(post, None, with_photo(tmp_path, post), tmp_path / "out")
    assert len(res.files) == 3 and TRUNCATED not in post.warnings


def test_too_long_truncates_and_warns(tmp_path):
    s = Settings()
    groups, cut = split_points(LONG * 4, s)
    assert len(groups) == 2 and cut is True
    post = photo_post(LONG * 4)
    res = render_photo_post(post, None, with_photo(tmp_path, post), tmp_path / "out")
    render_photo_post(post, None, Settings(data_dir=tmp_path / "data"), tmp_path / "out")
    assert len(res.files) == 3 and post.warnings.count(TRUNCATED) == 1


def test_split_keeps_order_and_short_fits_one():
    groups, cut = split_points(SHORT, Settings())
    assert groups == [SHORT] and cut is False
    groups, _ = split_points(LONG, Settings())
    assert [p for g in groups for p in g] == LONG


def test_old_photo_post_without_points_uses_cards(tmp_path):
    post = photo_post([])
    post.cards = [Card("채소 1", "근거 문장"), Card("채소 2", "근거 문장")]
    assert post_points(post) == ["**채소 1** 근거 문장", "**채소 2** 근거 문장"]
    res = render_photo_post(post, None, with_photo(tmp_path, post), tmp_path / "out")
    assert len(res.files) == 2


def test_no_cover_photo_uses_dark_solid(tmp_path):
    post = photo_post(cover="")
    res = render_photo_post(post, None, Settings(data_dir=tmp_path / "data"), tmp_path / "out")
    assert len(res.files) == 2


def test_rerender_two_after_three_removes_card_03(tmp_path):
    post = photo_post(LONG)
    s = with_photo(tmp_path, post)
    render_photo_post(post, None, s, tmp_path / "out")
    post.points = list(SHORT)
    render_photo_post(post, None, s, tmp_path / "out")
    assert not (tmp_path / "out" / "card_03.jpg").exists()


def test_last_card_footer_lines():
    assert footer_lines() == ["도움이 되셨다면 저장하고 공유해 주세요 · 팔로우하고 건강 소식 받아보세요", DISCLAIMER]


def test_render_dispatch(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(renderer, "render_photo_post", lambda *a: calls.append("photo"))
    monkeypatch.setattr(renderer, "render_post", lambda *a: calls.append("old"))
    monkeypatch.setattr(renderer, "render_single", lambda *a: calls.append("single"))
    old = Post(id="o", topic="t", category="c", cards=[Card("h", "b")])
    single = photo_post()
    single.format = "single"
    for p in (photo_post(), old, single):
        renderer.render(p, None, Settings(), tmp_path)
    assert calls == ["photo", "old", "single"]


def test_single_card_uses_points_without_bold_marks():
    post = photo_post()
    assert renderer.single_card_lines(post)[1] == "· 낮잠은 20분 이내가 좋아요"


def test_title_number_split():
    assert _split_digits("채소 3가지") == [("채소 ", False), ("3", True), ("가지", False)]
    assert _split_digits("숫자 없음") == [("숫자 없음", False)]
