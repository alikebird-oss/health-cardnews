"""쓰기 편하게 고친 것들: 되돌리기, 저장 안 한 수정 지키기, 후보 정리, 화면 순서, 표지 강조 줄바꿈."""
import json
from datetime import timedelta

from cardnews.config import Settings
from cardnews.engines import AllEnginesFailed
from cardnews.photo_renderer import cover_title_lines, _title_marks
from tests.test_web import NOW, _trend_ctx, add_post, ctx  # noqa: F401  (fixture)


def test_rejected_post_can_be_restored_as_draft(ctx):
    deps, c = ctx
    add_post(deps, status="rejected", scheduled_at="2026-11-01T12:00:00+09:00")
    html = c.get("/").get_data(as_text=True)
    assert "버린 글 (1)" in html and "초안으로 되돌리기" in html
    c.post("/post/p1/restore")
    p = deps.store.get("p1")
    assert p.status == "draft" and p.scheduled_at is None


def test_only_rejected_posts_can_be_restored(ctx):
    deps, c = ctx
    add_post(deps, status="published")
    assert c.post("/post/p1/restore").status_code == 400
    assert deps.store.get("p1").status == "published"


class FixChain:
    def __init__(self, fail=False):
        self.fail, self.prompts = fail, []

    def generate(self, prompt, start=0):
        self.prompts.append(prompt)
        if self.fail:
            raise AllEnginesFailed({})
        if '"issues"' in prompt:
            return '{"issues": []}', "fake"
        return json.dumps({"title": "", "caption": ""}), "fake"  # 아무것도 바꾸지 않음


def test_autofix_keeps_text_typed_but_not_saved(ctx):
    deps, c = ctx
    add_post(deps, warnings=["AI 점검: 과장"])
    chain = FixChain()
    deps.chain_factory = lambda: chain
    c.post("/post/p1/autofix", data={"title": "내가 고친 제목", "caption": "내가 고친 캡션", "body_0": "내가 고친 본문"})
    c.application.config["TEXT_FIXER"].join()
    p = deps.store.get("p1")
    assert p.title == "내가 고친 제목" and p.caption.startswith("내가 고친 캡션")
    assert p.cards[0].body == "내가 고친 본문" and "내가 고친 제목" in chain.prompts[0]


def test_autofix_saves_typed_text_even_if_ai_does_not_answer(ctx):
    deps, c = ctx
    add_post(deps, warnings=["AI 점검: 과장"])
    deps.chain_factory = lambda: FixChain(fail=True)
    c.post("/post/p1/autofix", data={"title": "내가 고친 제목"})
    c.application.config["TEXT_FIXER"].join()
    html = c.get("/").get_data(as_text=True)
    p = deps.store.get("p1")
    assert p.title == "내가 고친 제목" and p.warnings  # 점검을 못 했으니 경고는 남긴다
    assert "AI가 응답하지 않아" in html


def test_drafts_come_before_trend_candidates(ctx, tmp_path):
    deps, c = ctx
    add_post(deps)
    html = c.get("/").get_data(as_text=True)
    assert html.index("승인 기다리는 초안") < html.index("예약됨 (") < html.index('id="trends"')


def test_trend_older_than_a_week_is_not_shown_and_can_be_hidden(ctx, tmp_path):
    deps, c = ctx
    store, item = _trend_ctx(deps, tmp_path)
    store.merge([item])
    assert [t.id for t in store.ranked(NOW + timedelta(days=6))] == ["m1"]
    assert store.ranked(NOW + timedelta(days=8)) == []
    assert "@health_kr" in c.get("/").get_data(as_text=True)
    assert c.post("/trends/m1/hide").status_code == 302
    assert store.ranked(NOW) == [] and deps.store.list("draft") == []
    assert c.post("/trends/nope/hide").status_code == 404


def test_cover_title_uses_one_more_line_rather_than_split_highlight():
    plain, marks = _title_marks("말차 다음은 **레몬 한 방울**에 보라색 되는 차")
    lines, font = cover_title_lines(plain, marks, Settings().font_bold, 952, 405)
    assert any("레몬 한 방울" in x for x in lines) and " ".join(lines) == plain
    assert all(font.getlength(x) <= 952 for x in lines) and len(lines) == 3 and font.size >= 80


def test_checked_posts_are_rejected_together(ctx):
    deps, c = ctx
    for pid, status in (("a", "draft"), ("b", "failed"), ("c", "draft"), ("d", "approved")):
        add_post(deps, pid=pid, status=status)
    html = c.get("/").get_data(as_text=True)
    assert all(f'name="ids" value="{x}"' in html for x in "abc") and 'name="ids" value="d"' not in html
    # 예약된 글과 없는 글이 섞여 와도 초안과 실패한 글만 버린다
    r = c.post("/posts/reject", data={"ids": ["a", "b", "d", "nope"]}, follow_redirects=True)
    assert "2개를 버렸습니다" in r.get_data(as_text=True)
    assert [deps.store.get(x).status for x in "abcd"] == ["rejected", "rejected", "draft", "approved"]


def test_bulk_reject_without_any_check_says_so(ctx):
    deps, c = ctx
    add_post(deps)
    r = c.post("/posts/reject")
    assert r.status_code == 400 and "체크한 글이 없습니다" in r.get_data(as_text=True)
    assert deps.store.get("p1").status == "draft"


def test_second_start_stops_with_a_message(monkeypatch, capsys):
    """이미 켜져 있으면 아무것도 시작하지 않고 알려만 준다(옛 화면이 계속 나오는 일을 막는다)."""
    import socket
    from cardnews.web import app as webapp
    monkeypatch.setattr(webapp, "build_deps", lambda: (_ for _ in ()).throw(AssertionError("시작하면 안 된다")))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        monkeypatch.setattr(webapp, "PORT", s.getsockname()[1])
        assert webapp.already_running(webapp.PORT)
        webapp.main()
    assert "이미 켜져 있어요" in capsys.readouterr().out
    assert not webapp.already_running(webapp.PORT)  # 닫히면 다시 켤 수 있다


def test_cover_photo_rules_allow_people_for_body_topics():
    from cardnews import imagegen, writer
    from pathlib import Path
    rule = next(x for x in Path(writer.__file__).read_text(encoding="utf-8").splitlines() if x.startswith("- cover_photo_prompt"))
    for text in (rule, imagegen.PHOTO_SUFFIX):
        assert "사람 얼굴은 넣지 마" not in text and "사람 얼굴 없음" not in text
        assert "로고" in text
    assert "표정" in rule and "유명인" in rule and "의사" in rule and "음식" in rule
    assert "유명인" in imagegen.PHOTO_SUFFIX and "15%" in imagegen.PHOTO_SUFFIX and "크게" in imagegen.PHOTO_SUFFIX


def test_published_posts_leave_the_screen_after_a_day_but_stay_in_the_record(ctx):
    deps, c = ctx
    add_post(deps, pid="old", status="published", scheduled_at=(NOW - timedelta(hours=25)).isoformat())
    add_post(deps, pid="new", status="published", scheduled_at=(NOW - timedelta(hours=23)).isoformat())
    html = c.get("/").get_data(as_text=True)
    assert 'id="post-new"' in html and 'id="post-old"' not in html
    assert deps.store.get("old").status == "published"


def test_published_posts_can_be_removed_from_the_screen_by_hand(ctx):
    deps, c = ctx
    at = (NOW - timedelta(hours=1)).isoformat()
    for pid in "abc":
        add_post(deps, pid=pid, status="published", scheduled_at=at)
    add_post(deps, pid="d", status="draft")
    html = c.get("/").get_data(as_text=True)
    assert html.count('form="bulk-hide" name="ids"') == 3 and html.count('form="bulk" name="ids"') == 1
    # 초안이 섞여 와도 올라간 글만 치운다
    r = c.post("/posts/hide", data={"ids": ["a", "d"]}, follow_redirects=True).get_data(as_text=True)
    assert "1개를 화면에서 지웠습니다" in r
    assert 'id="post-a"' not in r and all(f'id="post-{x}"' in r for x in "bcd")
    assert deps.store.get("a").status == "published" and not deps.store.get("d").hidden
    r = c.post("/posts/hide", data={"ids": ["b", "c"]}, follow_redirects=True).get_data(as_text=True)
    assert "최근 올라간 게시물" not in r
    assert c.post("/posts/hide").status_code == 400
