from PIL import Image, ImageFont

from cardnews.backgrounds import BackgroundPool
from cardnews.config import Settings
from cardnews.models import Card, Post
from cardnews.renderer import fit_text, last_card_lines, render_post, wrap_text
from cardnews.safety import DISCLAIMER
from tests.helpers import make_image

S = Settings()


def post(n=5, body="비타민 D는 햇빛을 받으면 피부에서 만들어지는 영양소예요."):
    return Post(id="p1", topic="t", category="음식·영양제", title="햇빛과 비타민 D, 얼마나 필요할까",
                cards=[Card(f"포인트 {i + 1}", body) for i in range(n)], caption="c", sources=["질병관리청"])


def empty_pool(tmp_path):
    d = tmp_path / "bg"
    d.mkdir(exist_ok=True)
    return BackgroundPool(d, tmp_path / "h.json")


def test_wrap_text_every_line_within_max_width():
    font = ImageFont.truetype(S.font_regular, 48)
    text = "아침 공복에 마시는 물 한 잔이 몸에 주는 변화와 흔히 알려진 오해들을 함께 정리했어요" * 2
    lines = wrap_text(text, font, 600)
    assert len(lines) > 2
    assert all(font.getlength(l) <= 600 for l in lines)
    assert "".join(lines).replace(" ", "") == text.replace(" ", "")


def test_fit_text_shrinks_then_ellipsizes_overflow():
    short_lines, short_font = fit_text("짧은 문장", S.font_regular, 800, 400, 60, 30)
    assert short_font.size == 60
    long_lines, long_font = fit_text("아주 긴 문장입니다 " * 80, S.font_regular, 800, 300, 60, 30)
    assert long_font.size == 30
    assert long_lines[-1].endswith("…")
    assert len(long_lines) * 30 * 1.45 <= 300 + 1


def test_render_outputs_6_to_8_jpegs_of_1080x1350(tmp_path):
    for n in (4, 6):
        out = tmp_path / f"out{n}"
        res = render_post(post(n), empty_pool(tmp_path), S, out)
        assert len(res.files) == n + 2
        assert [f.name for f in res.files][0] == "card_01.jpg"
        for f in res.files:
            with Image.open(f) as im:
                assert im.size == (1080, 1350) and im.format == "JPEG"


def test_render_uses_pool_image_when_available(tmp_path):
    p = empty_pool(tmp_path)
    make_image(tmp_path / "bg" / "a.png")
    res = render_post(post(), p, S, tmp_path / "out")
    assert res.background == "a.png" and res.used_fallback is False


def test_render_empty_pool_uses_gradient_and_sets_used_fallback(tmp_path):
    res = render_post(post(), empty_pool(tmp_path), S, tmp_path / "out")
    assert res.used_fallback is True and res.background is None


def test_render_corrupt_background_does_not_raise(tmp_path):
    p = empty_pool(tmp_path)
    make_image(tmp_path / "bg" / "a.png")
    (tmp_path / "bg" / "a.png").write_bytes(b"corrupted after listing")
    p.list_images = lambda: [tmp_path / "bg" / "a.png"]
    res = render_post(post(), p, S, tmp_path / "out")
    assert res.used_fallback is True and len(res.files) == 7


def test_render_output_has_no_exif_and_no_c2pa_marker(tmp_path):
    p = empty_pool(tmp_path)
    make_image(tmp_path / "bg" / "a.jpg", exif=True)
    res = render_post(post(), p, S, tmp_path / "out")
    for f in res.files:
        data = f.read_bytes()
        assert b"c2pa" not in data and b"Exif" not in data


def test_long_korean_text_does_not_crash_and_stays_in_card(tmp_path):
    res = render_post(post(body="가나다라마바사 " * 40), empty_pool(tmp_path), S, tmp_path / "out")
    assert len(res.files) == 7


def test_last_card_contains_disclaimer_text():
    lines = last_card_lines(post())
    assert DISCLAIMER in lines
    assert any("질병관리청" in l for l in lines)


def test_drawable_removes_glyphs_missing_from_font():
    # 맑은 고딕에 없는 이모지(✅ 등)는 카드에 네모(□)로 찍히므로 그리기 전에 뺀다
    from cardnews.renderer import drawable
    font = ImageFont.truetype(S.font_bold, 60)
    assert drawable("✅ 연구가 말하는 걸음 수", font) == "연구가 말하는 걸음 수"
    assert drawable("💡팁: 물 한 잔 🥛", font) == "팁: 물 한 잔"
    assert drawable("옆으로 넘겨 보세요 → ※ · …", font) == "옆으로 넘겨 보세요 → ※ · …"


def test_rendered_lines_contain_no_missing_glyphs(tmp_path):
    from cardnews.renderer import fit_text
    lines, font = fit_text("✅ 연구가 말하는 걸음 수", S.font_bold, 800, 300, 76, 48)
    assert "✅" not in "".join(lines)
