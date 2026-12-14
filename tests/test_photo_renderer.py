from PIL import Image

from cardnews import photo_renderer, renderer
from cardnews.config import Settings
from cardnews.imagegen import photo_dir
from cardnews.models import Card, Post
from cardnews.photo_renderer import _split_digits, render_photo_post
from tests.helpers import make_image


def photo_post(n=3, **card_over):
    cards = []
    for i in range(n):
        c = Card(f"채소 {i + 1}", "약 70만 명 연구에서 많이 먹은 집단은 위험이 낮은 경향이 있었어요.",
                 key_term="설포라판", tip="잘게 썰어 충분히 씹기", photo_prompt="채소",
                 photo=f"slot_{i + 1:02d}.png", photo_source="codex")
        for k, v in card_over.items():
            setattr(c, k, v)
        cards.append(c)
    return Post(id="p1", topic="t", category="음식·영양제", title="암세포가 싫어하는 채소 3가지",
                cover_photo_prompt="채소 모음", cover_photo="slot_00.png", cover_photo_source="codex",
                cards=cards, sources=["국가암정보센터"])


def with_photos(tmp_path, post):
    s = Settings(data_dir=tmp_path / "data")
    d = photo_dir(s, post.id)
    d.mkdir(parents=True)
    for name in [post.cover_photo] + [c.photo for c in post.cards]:
        if name:
            make_image(d / name, size=(900, 1125))
    return s


def test_photo_post_renders_cover_items_closing(tmp_path):
    post = photo_post(3)
    s = with_photos(tmp_path, post)
    res = render_photo_post(post, None, s, tmp_path / "out")
    assert [f.name for f in res.files] == [f"card_{i:02d}.jpg" for i in range(1, 6)]
    for f in res.files:
        with Image.open(f) as im:
            assert im.size == (1080, 1350)
    assert res.background is None and res.used_fallback is False


def test_missing_photo_uses_pool_then_solid(tmp_path):
    post = photo_post(3, photo="", photo_source="fallback")
    post.cover_photo = ""
    s = Settings(data_dir=tmp_path / "data")
    res = render_photo_post(post, None, s, tmp_path / "out")
    assert len(res.files) == 5


def test_empty_tip_and_key_term_skip_blocks(tmp_path):
    post = photo_post(5, tip="", key_term="")
    s = with_photos(tmp_path, post)
    assert len(render_photo_post(post, None, s, tmp_path / "out").files) == 7


def test_render_dispatch(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(renderer, "render_photo_post", lambda *a: calls.append("photo"))
    monkeypatch.setattr(renderer, "render_post", lambda *a: calls.append("old"))
    monkeypatch.setattr(renderer, "render_single", lambda *a: calls.append("single"))
    old = Post(id="o", topic="t", category="c", cards=[Card("h", "b")])
    single = photo_post(3)
    single.format = "single"
    for p in (photo_post(3), old, single):
        renderer.render(p, None, Settings(), tmp_path)
    assert calls == ["photo", "old", "single"]


def test_title_number_split():
    assert _split_digits("채소 3가지") == [("채소 ", False), ("3", True), ("가지", False)]
    assert _split_digits("숫자 없음") == [("숫자 없음", False)]


def test_labels_depend_on_category():
    from cardnews.photo_renderer import _labels
    food = photo_post(3)
    assert _labels(food) == ("핵심 성분", "섭취 TIP")
    food.category = "수면·스트레스·멘탈"
    assert _labels(food) == ("핵심 키워드", "실천 TIP")
