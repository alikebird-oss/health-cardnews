from PIL import Image

from cardnews import renderer
from cardnews.config import Settings
from cardnews.imagegen import photo_dir
from cardnews.models import Card, Post
from cardnews.photo_renderer import (BODY, MIN_BODY, TRUNCATED, footer_lines, post_points, render_photo_post,
                                     split_points)
from cardnews.safety import DISCLAIMER
from tests.helpers import make_image

SHORT = ["낮잠은 **20분** 이내가 좋아요", "**오후 3시** 전에 자요", "깨면 **햇빛**을 보세요"]
PHONE = ["화면의 **블루라이트**가 멜라토닌 분비를 늦출 수 있어요", "자극적인 영상은 **뇌 각성**을 높여 잠들기 어렵게 해요",
         "한 번 보기 시작하면 **수면 시간**이 줄어들기 쉬워요", "밤중 알림은 **얕은 잠**과 잦은 깸으로 이어질 수 있어요",
         "잠들기 30~60분 전 **화면 끄기**를 권해요", "폰은 침대에서 먼 곳에 두고 **충전**해 보세요"]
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
    post = photo_post(LONG + LONG[:3])
    res = render_photo_post(post, None, with_photo(tmp_path, post), tmp_path / "out")
    assert len(res.files) == 3 and TRUNCATED not in post.warnings


def test_too_long_truncates_and_warns(tmp_path):
    s = Settings()
    groups, cut, size = split_points(LONG * 4, s)
    assert len(groups) == 2 and cut is True and size == BODY
    post = photo_post(LONG * 4)
    res = render_photo_post(post, None, with_photo(tmp_path, post), tmp_path / "out")
    render_photo_post(post, None, Settings(data_dir=tmp_path / "data"), tmp_path / "out")
    assert len(res.files) == 3 and post.warnings.count(TRUNCATED) == 1


def test_split_keeps_order_and_short_fits_one():
    groups, cut, size = split_points(SHORT, Settings())
    assert groups == [SHORT] and cut is False and size == BODY
    groups, _, _ = split_points(LONG, Settings())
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


def test_title_marks_highlight_claude_chosen_phrase():
    from cardnews.photo_renderer import _title_marks
    plain, marks = _title_marks("출근길 **2층 계단**, 별 효과 없을까요?")
    assert plain == "출근길 2층 계단, 별 효과 없을까요?"
    assert "".join(plain[i] for i in sorted(marks)) == "2층 계단"


def test_title_marks_fall_back_to_digits_without_markers():
    from cardnews.photo_renderer import _title_marks
    plain, marks = _title_marks("채소 3가지")
    assert plain == "채소 3가지" and marks == {3}


def test_slight_overflow_shrinks_text_into_one_card(tmp_path):
    groups, cut, size = split_points(PHONE, Settings())
    assert groups == [PHONE] and cut is False and MIN_BODY <= size < BODY
    post = photo_post(PHONE)
    assert len(render_photo_post(post, None, with_photo(tmp_path, post), tmp_path / "out").files) == 2


def test_big_overflow_keeps_full_size_and_splits():
    groups, _, size = split_points(LONG * 2, Settings())
    assert len(groups) == 2 and size == BODY


def test_text_card_has_no_white_panel(tmp_path):
    # 사용자 요청(2026-12-15): 흰 패널 없이 흐린 사진 위에 바로 글씨
    post = photo_post()
    res = render_photo_post(post, None, with_photo(tmp_path, post), tmp_path / "out")
    with Image.open(res.files[1]) as im:
        r, g, b = im.convert("RGB").getpixel((540, 1000))  # 글 없는 빈 자리
    assert (r + g + b) / 3 < 140


def test_cover_title_breaks_after_comma_and_balances():
    from cardnews.photo_renderer import balance_lines
    from cardnews.renderer import _font
    f = _font(Settings().font_bold, 96)
    assert balance_lines("출근길 2층 계단, 별 효과 없을까요?", f, 952, 2) == ["출근길 2층 계단,", "별 효과 없을까요?"]
    lines = balance_lines("밥은 잘 드시는데 왜 다리 힘은 빠질까요", f, 952, 2)
    assert len(lines) == 2 and abs(len(lines[0]) - len(lines[1])) <= 3
    assert balance_lines("짧은 제목", f, 952, 1) == ["짧은 제목"]
    for line in balance_lines("우리 몸 세포, 7년마다 전부 바뀔까요?", f, 952, 2):
        assert f.getlength(line) <= 952


def test_marked_title_renders_and_single_card_strips_marks(tmp_path):
    post = photo_post()
    post.title = "낮잠 **30분** 넘기면 생기는 일"
    assert len(render_photo_post(post, None, with_photo(tmp_path, post), tmp_path / "out").files) == 2
    assert renderer.single_card_lines(post)[0] == "낮잠 30분 넘기면 생기는 일"


def test_cover_title_keeps_highlight_on_one_line():
    from cardnews.photo_renderer import _mark_gaps, _title_marks, balance_lines
    from cardnews.renderer import _font
    f = _font(Settings().font_bold, 96)
    plain, marks = _title_marks("자연분만이 기본? 요즘 출산 **10건 중 7건**은 수술이에요")
    gaps = _mark_gaps(plain, marks)
    assert gaps == {5, 6}  # '10건|중', '중|7건' 사이
    from cardnews.photo_renderer import cover_title_lines
    lines, font = cover_title_lines(plain, marks, Settings().font_bold, 952, 405)
    assert len(lines) == 3 and any("10건 중 7건" in x for x in lines)
    assert lines[0] == "자연분만이 기본?"  # 물음표 뒤에서 끊기도 지킨다
    assert all(font.getlength(x) <= 952 for x in lines) and font.size >= 80
    # 강조가 없으면 글자를 줄이지 않는다
    from cardnews.renderer import fit_text
    _, font2 = cover_title_lines(plain, set(), Settings().font_bold, 952, 405)
    assert font2.size == fit_text(plain, Settings().font_bold, 952, 405, 96, 60)[1].size
    # 강조를 안 끊고는 못 나누면 그래도 나눈다(글이 넘치는 것보다 낫다)
    assert balance_lines("가나다라 마바사아", f, 952, 2, nobreak={1}) == ["가나다라", "마바사아"]


def test_cover_title_lines_are_close_and_channel_name_sits_just_above(tmp_path):
    """표지 제목은 줄 사이가 좁고, 채널 이름은 제목 바로 위에 붙는다."""
    from types import SimpleNamespace
    from cardnews.photo_renderer import WHITE, _cover
    post = SimpleNamespace(title="하품은 왜 옮을까요? 피곤해서만은 아니에요", topic="하품", cover_photo="", background="", id="p1")
    img = _cover(post, None, Settings(), 2).convert("RGB")
    left = img.crop((0, 200, img.width, img.height))
    rows = [bytes(WHITE) in left.crop((0, y, left.width, y + 1)).tobytes() for y in range(left.height)]
    bands, start = [], None  # 흰 글씨가 있는 줄 묶음: 채널 이름, 제목 첫 줄, 제목 둘째 줄
    for y, on in enumerate(rows + [False]):
        if on and start is None:
            start = y
        elif not on and start is not None:
            bands.append((start, y))
            start = None
    name, first, second = [b for b in bands if b[1] - b[0] > 10]
    assert second[0] - first[0] <= 125  # 96pt 글자의 줄 사이(전에는 139)
    assert 15 <= first[0] - name[1] <= 45


def test_cover_title_stays_above_instagram_view_count():
    """프로필 목록에서 인스타가 카드 높이 91.5% 아래 왼쪽에 조회수를 얹는다."""
    from types import SimpleNamespace

    from cardnews.photo_renderer import _cover
    for title in ("하품은 왜 옮을까요?", "체중은 그대로인데 **허리 90cm**를 넘었다면?",
                  "목욕 뒤 쪼글쪼글한 손가락, **물에 불어서**만은 아니에요"):
        post = SimpleNamespace(title=title, topic="t", cover_photo="", background="", id="p1")
        img = _cover(post, None, Settings(), 2).convert("L")
        low = img.crop((0, int(img.height * 0.91), img.width, img.height))
        assert max(low.getdata()) < 100, title


def test_six_two_line_points_fit_on_one_card_with_smaller_text(tmp_path):
    """마지막 한 문장 때문에 셋째 장이 생기지 않는다(2026-12-31 위암 글)."""
    points = ["위암은 짠 음식만의 문제가 아니라 **헬리코박터균**도 큰 위험 요인이에요", "WHO 산하 국제암연구소는 이 균을 **1군 발암 요인**으로 분류해요",
              "부모·형제가 위암이면 위험이 **2~3배** 높다는 연구가 있어요", "균은 주로 **어린 시절** 가족 사이에서 옮는 것으로 알려져 있어요",
              "찌개는 **개인 접시**에 덜어 먹는 습관이 도움이 될 수 있어요", "가족력이 있다면 **40세** 전이라도 검사 시기를 의사와 상의해요"]
    groups, cut, size = split_points(points, Settings(data_dir=tmp_path))
    assert groups == [points] and not cut and size >= 36
