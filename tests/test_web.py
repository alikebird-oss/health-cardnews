from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from cardnews.backgrounds import BackgroundPool
from cardnews.config import Settings
from cardnews.models import Card, Post
from cardnews.pipeline import StageTracker
from cardnews.renderer import render_post
from cardnews.store import Store
from cardnews.topics import TopicBank
from cardnews.web import app as webapp
from cardnews.web.app import Deps, create_app
from tests.helpers import make_image

KST = ZoneInfo("Asia/Seoul")
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=KST)


class Chain:
    def __init__(self, issues="[]"):
        self.issues = issues

    def generate(self, prompt, start=0):
        return '{"issues": %s}' % self.issues, "fake"


@pytest.fixture
def ctx(tmp_path):
    s = Settings(data_dir=tmp_path / "data", pool_dir=tmp_path / "bg")
    (tmp_path / "bg").mkdir()
    seed = tmp_path / "seed.yaml"
    seed.write_text("{}", encoding="utf-8")
    deps = Deps(settings=s, store=Store(s.data_dir / "posts.json"),
                bank=TopicBank(s.data_dir / "topics.json", seed),
                chain_factory=lambda: Chain(), pool=BackgroundPool(tmp_path / "bg", s.data_dir / "bg.json"),
                tracker=StageTracker(s.data_dir / "pipeline.json"), now=lambda: NOW)
    app = create_app(deps)
    app.config["TESTING"] = True
    return deps, app.test_client()


def add_post(deps, pid="p1", status="draft", warnings=None, scheduled_at=None):
    p = Post(id=pid, topic="낮잠", category="수면·스트레스·멘탈", title="낮잠 몇 분?", status=status,
             cards=[Card(f"포인트{i}", "설명입니다") for i in range(4)], caption="캡션",
             hashtags=["#a"] * 5, warnings=warnings or [], scheduled_at=scheduled_at)
    res = render_post(p, deps.pool, deps.settings, deps.settings.data_dir / "images" / pid)
    p.image_files = [str(f) for f in res.files]
    p.background = res.background
    deps.store.add(p)
    return p


def test_index_shows_pipeline_bar_and_posts(ctx):
    deps, c = ctx
    add_post(deps)
    html = c.get("/").get_data(as_text=True)
    for label in ("주제 선정", "글 작성", "안전 검사", "이미지", "승인", "업로드"):
        assert label in html
    assert "낮잠 몇 분?" in html


def test_approve_sets_status_and_scheduled_at(ctx):
    deps, c = ctx
    add_post(deps)
    r = c.post("/post/p1/approve", data={"scheduled_at": "2026-12-01T12:00"})
    assert r.status_code == 302
    p = deps.store.get("p1")
    assert p.status == "approved" and p.scheduled_at == "2026-12-01T12:00:00+09:00"


def test_approve_with_warnings_requires_confirm_flag(ctx):
    deps, c = ctx
    add_post(deps, warnings=["표현 주의 '완치'"])
    r = c.post("/post/p1/approve", data={"scheduled_at": "2026-12-01T12:00"})
    assert r.status_code == 400 and "경고" in r.get_data(as_text=True)
    assert deps.store.get("p1").status == "draft"
    r = c.post("/post/p1/approve", data={"scheduled_at": "2026-12-01T12:00", "confirm_warnings": "1"})
    assert deps.store.get("p1").status == "approved"


def test_approve_rejects_when_daily_cap_would_be_exceeded_with_korean_message(ctx):
    deps, c = ctx
    for i in range(8):
        add_post(deps, pid=f"x{i}", status="approved", scheduled_at=f"2026-12-01T{10 + i}:00:00+09:00")
    add_post(deps)
    r = c.post("/post/p1/approve", data={"scheduled_at": "2026-12-01T21:00"})
    assert r.status_code == 400 and "하루 최대 8개" in r.get_data(as_text=True)
    assert deps.store.get("p1").status == "draft"


def test_approve_without_time_uses_next_free_slot(ctx):
    deps, c = ctx
    add_post(deps, pid="x", status="approved", scheduled_at="2026-12-01T12:00:00+09:00")
    add_post(deps)
    c.post("/post/p1/approve", data={})
    assert deps.store.get("p1").scheduled_at == "2026-12-01T12:40:00+09:00"


def test_approve_without_time_moves_to_tomorrow_when_today_full(ctx):
    deps, c = ctx
    deps.now = lambda: datetime(2026, 12, 1, 22, 0, tzinfo=KST)
    add_post(deps)
    c.post("/post/p1/approve", data={})
    assert deps.store.get("p1").scheduled_at == "2026-12-02T07:30:00+09:00"


def test_edit_reruns_safety_and_rerenders(ctx):
    deps, c = ctx
    add_post(deps)
    form = {"title": "새 제목", "caption": "새 캡션", "heading_0": "완치되는 습관", "body_0": "본문",
            "heading_1": "b", "body_1": "b", "heading_2": "c", "body_2": "c", "heading_3": "d", "body_3": "d"}
    c.post("/post/p1/edit", data=form)
    p = deps.store.get("p1")
    assert p.title == "새 제목" and p.cards[0].heading == "완치되는 습관"
    assert any("완치" in w for w in p.warnings)
    assert p.caption.startswith("새 캡션")
    assert len(p.image_files) == 6


def test_edit_of_approved_post_returns_it_to_draft(ctx):
    deps, c = ctx
    add_post(deps, status="approved", scheduled_at="2026-12-01T12:00:00+09:00")
    c.post("/post/p1/edit", data={"title": "t", "caption": "c", **{f"heading_{i}": "h" for i in range(4)},
                                  **{f"body_{i}": "b" for i in range(4)}})
    assert deps.store.get("p1").status == "draft"


def test_reject_sets_status_rejected(ctx):
    deps, c = ctx
    add_post(deps)
    c.post("/post/p1/reject")
    assert deps.store.get("p1").status == "rejected"


def test_background_exclude_marks_pool_and_rerenders_with_other_image(ctx, tmp_path):
    deps, c = ctx
    make_image(tmp_path / "bg" / "a.png")
    add_post(deps)
    assert deps.store.get("p1").background == "a.png"
    make_image(tmp_path / "bg" / "b.png")
    c.post("/post/p1/background", data={"action": "exclude"})
    assert [p.name for p in deps.pool.list_images()] == ["b.png"]
    assert deps.store.get("p1").background == "b.png"


def test_background_template_uses_no_pool_image(ctx, tmp_path):
    deps, c = ctx
    make_image(tmp_path / "bg" / "a.png")
    add_post(deps)
    c.post("/post/p1/background", data={"action": "template"})
    assert deps.store.get("p1").background is None


def test_index_shows_pool_refill_notice_when_pool_is_nearly_empty(ctx):
    _, c = ctx
    assert "예비 배경이 부족해요" in c.get("/").get_data(as_text=True)


def test_image_route_serves_jpeg(ctx):
    deps, c = ctx
    add_post(deps)
    r = c.get("/images/p1/1")
    assert r.status_code == 200 and r.mimetype == "image/jpeg"
    assert c.get("/images/p1/99").status_code == 404


def test_generate_calls_pipeline_with_n(ctx, monkeypatch):
    deps, c = ctx
    calls = []
    monkeypatch.setattr(webapp, "generate_batch", lambda n, *a, **k: calls.append(n) or [])
    c.post("/generate", data={"n": "6"})
    assert calls == [6]


def test_generate_when_no_engine_shows_korean_error(ctx):
    deps, c = ctx
    from cardnews.engines import AllEnginesFailed

    def boom():
        raise AllEnginesFailed({})
    deps.chain_factory = boom
    r = c.post("/generate", data={"n": "5"}, follow_redirects=True)
    assert "글 엔진" in r.get_data(as_text=True)


def test_retry_moves_failed_post_back_to_approved(ctx):
    deps, c = ctx
    add_post(deps, status="failed", scheduled_at="2026-12-01T12:00:00+09:00")
    c.post("/post/p1/retry")
    assert deps.store.get("p1").status == "approved"


def test_sync_without_connection_shows_notice(ctx):
    _, c = ctx
    r = c.post("/sync", follow_redirects=True)
    assert "아직 GitHub" in r.get_data(as_text=True)


def test_setup_page_lists_each_check_and_hint(ctx, monkeypatch):
    from cardnews.setup_check import CheckResult
    from cardnews.web import setup_routes
    monkeypatch.setattr(setup_routes, "run_checks", lambda *a, **k: [CheckResult("Claude 로그인", False, "로그인 해 주세요"),
                                                                    CheckResult("git", True, "")])
    html = ctx[1].get("/setup").get_data(as_text=True)
    assert "Claude 로그인" in html and "로그인 해 주세요" in html and "git" in html


def test_index_shows_token_warning_banner_when_close_to_expiry(ctx):
    from datetime import timedelta
    from cardnews.tokens import TokenInfo, save_token_info
    deps, c = ctx
    save_token_info(deps.settings.data_dir / "token.json", TokenInfo(NOW - timedelta(days=55), NOW + timedelta(days=5)))
    html = c.get("/").get_data(as_text=True)
    assert "토큰" in html and "5일" in html


def test_index_lists_flagged_backgrounds_with_override_button(tmp_path):
    from cardnews.mark_check import MarkScreener, ScreenResult
    s = Settings(data_dir=tmp_path / "data", pool_dir=tmp_path / "bg")
    (tmp_path / "bg").mkdir()
    make_image(tmp_path / "bg" / "logo.png")
    scr = MarkScreener(tmp_path / "cache.json", ai=lambda p: ScreenResult(p.name, True, "ai", "로고가 보여요"))
    pool = BackgroundPool(tmp_path / "bg", s.data_dir / "bg.json", screener=scr)
    scr.screen_new(pool.pending())
    seed = tmp_path / "seed.yaml"
    seed.write_text("{}", encoding="utf-8")
    deps = Deps(settings=s, store=Store(s.data_dir / "posts.json"), bank=TopicBank(s.data_dir / "t.json", seed),
                chain_factory=lambda: Chain(), pool=pool, tracker=StageTracker(s.data_dir / "p.json"), now=lambda: NOW)
    c = create_app(deps).test_client()
    html = c.get("/").get_data(as_text=True)
    assert "마크 감지로 제외된 배경 1장" in html and "로고가 보여요" in html
    assert c.get("/backgrounds/logo.png/file").status_code == 200
    c.post("/backgrounds/logo.png/override", data={"has_mark": "0"})
    assert [p.name for p in pool.list_images()] == ["logo.png"]
    assert c.get("/backgrounds/..%2Fsecret/file").status_code == 404


def _write_status(deps, **data):
    import json
    p = deps.settings.publish_dir / "_token_status.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data), encoding="utf-8")


def test_banner_shows_days_left_from_status_file(ctx, tmp_path):
    from datetime import timedelta
    deps, c = ctx
    deps.settings.publish_dir = tmp_path / "publish"
    _write_status(deps, refreshed_at=NOW.isoformat(), expires_at=(NOW + timedelta(days=4)).isoformat(), ok=True, error=None)
    assert "4일" in c.get("/").get_data(as_text=True)


def test_banner_red_when_refresh_failed(ctx, tmp_path):
    from datetime import timedelta
    deps, c = ctx
    deps.settings.publish_dir = tmp_path / "publish"
    _write_status(deps, refreshed_at=NOW.isoformat(), expires_at=(NOW + timedelta(days=40)).isoformat(), ok=False,
                  error="Session has expired")
    html = c.get("/").get_data(as_text=True)
    assert "자동 갱신 실패" in html and "Session has expired" in html


def _sync_recorder(deps):
    calls = []
    deps.sync = lambda: calls.append(1) or "GitHub로 보냈습니다."
    return calls


def test_unapprove_of_approved_post_syncs_cloud_immediately(ctx):
    # 리뷰 #2: 승인 취소가 바로 클라우드에 반영되어야 한다
    deps, c = ctx
    calls = _sync_recorder(deps)
    add_post(deps, status="approved", scheduled_at="2026-12-01T12:00:00+09:00")
    c.post("/post/p1/unapprove")
    assert calls == [1]


def test_edit_reject_background_of_approved_post_sync_cloud(ctx):
    deps, c = ctx
    calls = _sync_recorder(deps)
    for i, (url, data) in enumerate([("edit", {"title": "t"}), ("background", {"action": "template"}),
                                     ("reject", {})]):
        add_post(deps, pid=f"a{i}", status="approved", scheduled_at="2026-12-01T12:00:00+09:00")
        c.post(f"/post/a{i}/{url}", data=data)
    assert len(calls) == 3


def test_editing_a_draft_does_not_sync(ctx):
    deps, c = ctx
    calls = _sync_recorder(deps)
    add_post(deps)
    c.post("/post/p1/edit", data={"title": "t"})
    assert calls == []


def test_withdraw_sync_failure_shows_red_warning(ctx):
    deps, c = ctx

    def boom():
        raise RuntimeError("인터넷 연결 없음")
    deps.sync = boom
    add_post(deps, status="approved", scheduled_at="2026-12-01T12:00:00+09:00")
    html = c.post("/post/p1/unapprove", follow_redirects=True).get_data(as_text=True)
    assert "클라우드" in html and "인터넷 연결 없음" in html


def test_banner_lists_posts_still_approved_in_cloud(ctx, tmp_path):
    import json
    deps, c = ctx
    deps.settings.publish_dir = tmp_path / "publish"
    add_post(deps)  # 로컬은 초안
    pj = tmp_path / "publish" / "p1" / "post.json"
    pj.parent.mkdir(parents=True)
    pj.write_text(json.dumps({"id": "p1", "status": "approved"}), encoding="utf-8")
    html = c.get("/").get_data(as_text=True)
    assert "클라우드에 아직 승인 상태" in html and "낮잠 몇 분?" in html


def test_approve_bumps_attempt_number(ctx):
    deps, c = ctx
    add_post(deps)
    c.post("/post/p1/approve", data={})
    assert deps.store.get("p1").attempts == 1


def test_reference_button_creates_draft_with_source_note(ctx, monkeypatch):
    import json as _json
    from cardnews.reference import ReferenceInsight
    deps, c = ctx
    refdir = deps.settings.data_dir / "references"
    refdir.mkdir(parents=True)
    make_image(refdir / "popular.png")
    ins = ReferenceInsight(source="popular.png", topic="아침 물 한 잔", category="음식·영양제", hook="질문",
                           structure="질문→이유", why="공감", source_text="원문 문장입니다")
    deps.reference_analyzer = lambda path: ins

    class WriteChain:
        def generate(self, prompt, start=0):
            if '"issues"' in prompt:
                return '{"issues": []}', "fake"
            return _json.dumps({"title": "아침 물, 왜 좋을까", "cards": [{"heading": "h", "body": "b"}] * 4,
                                "caption": "c", "hashtags": ["#a"] * 5, "sources": []}, ensure_ascii=False), "fake"
    deps.chain_factory = lambda: WriteChain()
    html = c.get("/").get_data(as_text=True)
    assert "참고 게시물" in html and "popular.png" in html
    c.post("/references/popular.png/create", data={"format": "single"})
    drafts = deps.store.list("draft")
    assert len(drafts) == 1 and drafts[0].reference == "popular.png" and drafts[0].format == "single"
    assert len(drafts[0].image_files) == 1
    assert not (refdir / "popular.png").exists() and (refdir / "used" / "popular.png").exists()
    assert c.post("/references/..%2F..%2Fx/create", data={"format": "single"}).status_code == 404


def _trend_ctx(deps, tmp_path):
    from cardnews.trends import TrendItem, TrendStore
    store = TrendStore(tmp_path / "trends.json")
    deps.trend_store = store
    ts = (NOW).strftime("%Y-%m-%dT%H:%M:%S%z")
    item = TrendItem(id="m1", source="@health_kr", caption="아침 공복 물 한 잔의 놀라운 효과 5가지", like_count=1200,
                     comments_count=40, media_type="IMAGE", media_url="https://cdn/m1.jpg",
                     permalink="https://instagram.com/p/m1", timestamp=ts)
    return store, item


def test_trends_section_shows_candidates_and_setup_hint(ctx, tmp_path):
    deps, c = ctx
    store, item = _trend_ctx(deps, tmp_path)
    deps.discovery_factory = lambda: None
    html = c.get("/").get_data(as_text=True)
    assert "인기 게시물 후보 (최근 7일)" in html and "검색 연결" in html
    store.merge([item])
    html = c.get("/").get_data(as_text=True)
    assert "@health_kr" in html and "1,200" in html and "https://instagram.com/p/m1" in html


def test_search_now_button_merges_results(ctx, tmp_path):
    deps, c = ctx
    store, item = _trend_ctx(deps, tmp_path)
    deps.settings.competitors = ["health_kr"]

    class Disc:
        def now(self):
            return NOW

        def business_discovery(self, name, limit=12):
            return [item]
    deps.discovery_factory = lambda: Disc()
    r = c.post("/trends/search", follow_redirects=True)
    assert "1개" in r.get_data(as_text=True)
    assert store.get("m1").source == "@health_kr"


def test_create_from_trend_makes_draft_and_marks_used(ctx, tmp_path):
    import json as _json
    deps, c = ctx
    store, item = _trend_ctx(deps, tmp_path)
    store.merge([item])

    class WriteChain:
        def generate(self, prompt, start=0):
            if '"issues"' in prompt:
                return '{"issues": []}', "fake"
            if "캡션을 읽고" in prompt:
                return _json.dumps({"topic": "아침 물 한 잔", "category": "음식·영양제", "hook": "숫자",
                                    "structure": "숫자 목록", "why": "실용적"}, ensure_ascii=False), "fake"
            return _json.dumps({"title": "아침 물, 왜 좋을까", "cards": [{"heading": "h", "body": "b"}] * 4,
                                "caption": "c", "hashtags": ["#a"] * 5, "sources": []}, ensure_ascii=False), "fake"
    deps.chain_factory = lambda: WriteChain()
    c.post("/trends/m1/create", data={"format": "carousel"})
    d = deps.store.list("draft")
    assert len(d) == 1 and d[0].reference == "@health_kr"
    assert store.get("m1").used is True
    assert c.post("/trends/nope/create", data={"format": "carousel"}).status_code == 404


def test_trend_settings_save_updates_lists(ctx, tmp_path, monkeypatch):
    from cardnews.config import load_settings
    deps, c = ctx
    _trend_ctx(deps, tmp_path)
    sp = tmp_path / "settings.yaml"
    sp.write_text('github_repo: ""\n', encoding="utf-8")
    deps.wizard.settings_path = sp
    c.post("/trends/settings", data={"competitors": "@health_kr, daily.health\nbad name", "hashtags": "#건강정보 건강상식"})
    s = load_settings(sp)
    assert s.competitors == ["health_kr", "daily.health"] and s.hashtags == ["건강정보", "건강상식"]
    assert deps.settings.competitors == ["health_kr", "daily.health"]


class FakeWorker:
    def __init__(self):
        self.queued = []

    def enqueue(self, pid):
        self.queued.append(pid)

    def progress(self, pid):
        return (0, 1) if pid == "busy" else None


def add_photo_post(deps, pid="p1", status="draft", state="done"):
    p = Post(id=pid, topic="채소", category="음식·영양제", title="채소 3가지", status=status,
             cover_photo_prompt="채소 모음", cover_photo="slot_00.png", cover_photo_source="codex",
             photos_state=state, caption="캡션", hashtags=["#a"] * 5,
             points=["**브로콜리** 먹기", "**마늘** 먹기", "**양배추** 먹기"])
    from cardnews.renderer import render
    res = render(p, None, deps.settings, deps.settings.data_dir / "images" / pid)
    p.image_files = [str(f) for f in res.files]
    deps.store.add(p)
    return p


def test_approve_blocked_while_photos_pending(ctx):
    deps, c = ctx
    add_photo_post(deps, state="running")
    r = c.post("/post/p1/approve", data={"scheduled_at": "2026-12-01T12:00"})
    assert r.status_code == 400 and "사진을 만드는 중" in r.get_data(as_text=True)
    assert deps.store.get("p1").status == "draft"


def test_edit_saves_points_and_keeps_cover_photo(ctx):
    deps, c = ctx
    add_photo_post(deps)
    form = {"title": "채소 4가지", "caption": "캡션", "point_0": "새 **문장**", "point_1": "둘",
            "point_2": "", "point_3": "셋", "point_4": "넷", "point_5": " "}
    c.post("/post/p1/edit", data=form)
    p = deps.store.get("p1")
    assert p.points == ["새 **문장**", "둘", "셋", "넷"] and p.title == "채소 4가지"
    assert p.cover_photo == "slot_00.png" and p.cover_photo_source == "codex" and p.status == "draft"
    assert len(p.image_files) == 2


def test_edit_rejects_too_few_points(ctx):
    deps, c = ctx
    add_photo_post(deps)
    r = c.post("/post/p1/edit", data={"title": "t", "caption": "c", "point_0": "하나", "point_1": "둘"})
    assert r.status_code == 400 and "3~6" in r.get_data(as_text=True)
    assert deps.store.get("p1").points[0] == "**브로콜리** 먹기"


def test_regenerate_cover_resets_and_enqueues(ctx):
    deps, c = ctx
    deps.photo_worker = FakeWorker()
    add_photo_post(deps, status="approved")
    p = deps.store.get("p1")
    p.scheduled_at = "2026-12-01T12:00:00+09:00"
    deps.store.update(p)
    c.post("/post/p1/photo/1")
    p = deps.store.get("p1")
    assert p.photos_state == "pending" and p.status == "draft" and p.cover_photo == ""
    assert deps.photo_worker.queued == ["p1"]


def test_regenerate_rejects_non_cover(ctx):
    deps, c = ctx
    deps.photo_worker = FakeWorker()
    add_photo_post(deps)
    r = c.post("/post/p1/photo/2")
    assert r.status_code == 400 and "표지 사진만" in r.get_data(as_text=True)
    assert deps.photo_worker.queued == []


def test_index_shows_cover_progress_and_regen(ctx):
    deps, c = ctx
    deps.photo_worker = FakeWorker()
    add_photo_post(deps, pid="busy", state="running")
    p = add_photo_post(deps, pid="p2")
    p.cover_photo_source = "fallback"
    deps.store.update(p)
    html = c.get("/").get_data(as_text=True)
    assert "표지 사진을 만들고 검사하는 중" in html and "대체 사진" in html
    assert html.count("다시 만들기") == 2 and 'name="point_0"' in html


def test_index_shows_title_options_as_buttons(ctx):
    deps, c = ctx
    p = add_photo_post(deps)
    p.title_options = ["다른 제목 하나", "다른 제목 둘"]
    deps.store.update(p)
    html = c.get("/").get_data(as_text=True)
    assert "다른 제목 하나" in html and 'name="title" value="다른 제목 둘"' in html


def test_pick_title_option_swaps_and_rerenders(ctx):
    deps, c = ctx
    p = add_photo_post(deps)
    p.title_options = ["다른 제목 하나", "다른 제목 둘"]
    deps.store.update(p)
    c.post("/post/p1/edit", data={"title": "다른 제목 하나"})
    p = deps.store.get("p1")
    assert p.title == "다른 제목 하나" and p.title_options == ["채소 3가지", "다른 제목 둘"]
    assert p.points[0] == "**브로콜리** 먹기" and p.caption.startswith("캡션")


def test_index_shows_title_without_marks_but_edit_box_keeps_them(ctx):
    deps, c = ctx
    p = add_photo_post(deps)
    p.title = "채소 **3가지**의 비밀"
    deps.store.update(p)
    html = c.get("/").get_data(as_text=True)
    assert "채소 3가지의 비밀</b>" in html and 'value="채소 **3가지**의 비밀"' in html


def _write_chain():
    import json as _json

    class WriteChain:
        def __init__(self):
            self.prompts = []

        def generate(self, prompt, start=0):
            self.prompts.append(prompt)
            if '"issues"' in prompt:
                return '{"issues": []}', "fake"
            if "캡션을 읽고" in prompt:
                return _json.dumps({"topic": "아침 물 한 잔", "category": "음식·영양제", "hook": "숫자",
                                    "structure": "숫자 목록", "why": "실용적"}, ensure_ascii=False), "fake"
            return _json.dumps({"title": "아침 물, 왜 좋을까", "cards": [{"heading": "h", "body": "b"}] * 4,
                                "caption": "c", "hashtags": ["#a"] * 5, "sources": []}, ensure_ascii=False), "fake"
    return WriteChain()


def test_trend_without_caption_reads_post_on_click(ctx, tmp_path):
    deps, c = ctx
    store, item = _trend_ctx(deps, tmp_path)
    item.caption = ""
    store.merge([item])
    assert "글 읽기부터" in c.get("/").get_data(as_text=True)
    chain = _write_chain()
    deps.chain_factory = lambda: chain
    asked = []
    deps.post_reader = lambda link: asked.append(link) or {"caption": "공복 물 효과 정리", "image": "", "stopped": None}
    c.post("/trends/m1/create", data={"format": "carousel"})
    assert asked == ["https://instagram.com/p/m1"]
    assert store.get("m1").caption == "공복 물 효과 정리" and store.get("m1").used
    assert any("공복 물 효과 정리" in p for p in chain.prompts)
    assert len(deps.store.list("draft")) == 1


def test_trend_without_caption_falls_back_to_cover_image(ctx, tmp_path):
    from cardnews.reference import ReferenceInsight
    deps, c = ctx
    store, item = _trend_ctx(deps, tmp_path)
    item.caption = ""
    store.merge([item])
    deps.chain_factory = lambda: _write_chain()
    deps.post_reader = lambda link: {"caption": "", "image": "https://cdn/og.jpg", "stopped": None}
    fetched = []

    def fetch(url, dest):
        fetched.append(url)
        dest.parent.mkdir(parents=True, exist_ok=True)
        make_image(dest)
        return dest
    deps.image_fetcher = fetch
    seen = []
    deps.reference_analyzer = lambda path: seen.append(path) or ReferenceInsight(
        source=path.name, topic="아침 물 한 잔", category="음식·영양제", hook="질문", structure="질문→이유", why="공감")
    c.post("/trends/m1/create", data={"format": "single"})
    assert fetched == ["https://cdn/og.jpg"] and seen
    d = deps.store.list("draft")
    assert len(d) == 1 and d[0].reference == "@health_kr" and d[0].format == "single"


def test_trend_reader_failure_uses_thumbnail_then_explains(ctx, tmp_path):
    deps, c = ctx
    store, item = _trend_ctx(deps, tmp_path)
    item.caption = ""
    store.merge([item])
    deps.chain_factory = lambda: _write_chain()

    def broken(link):
        raise RuntimeError("ego 없음")
    deps.post_reader = broken
    fetched = []
    deps.image_fetcher = lambda url, dest: fetched.append(url) or None
    r = c.post("/trends/m1/create", data={"format": "carousel"}, follow_redirects=True)
    assert fetched == ["https://cdn/m1.jpg"]
    assert "읽지 못했어요" in r.get_data(as_text=True)
    assert deps.store.list("draft") == [] and not store.get("m1").used


def test_autofix_button_fixes_warnings_and_returns_to_draft(ctx):
    import json as _json
    deps, c = ctx
    add_post(deps, status="draft", warnings=["AI 점검: 과장된 표현"])
    assert "경고 자동으로 고치기" in c.get("/").get_data(as_text=True)

    class FixChain:
        def generate(self, prompt, start=0):
            if '"issues"' in prompt:
                return '{"issues": []}', "fake"
            return _json.dumps({"title": "낮잠 20분이 딱", "caption": "고친 캡션",
                                "cards": [{"heading": f"H{i}", "body": "설명"} for i in range(4)]},
                               ensure_ascii=False), "fake"
    deps.chain_factory = lambda: FixChain()
    c.post("/post/p1/autofix")
    c.application.config["TEXT_FIXER"].join()
    r = c.get("/")
    p = deps.store.get("p1")
    assert p.title == "낮잠 20분이 딱" and p.warnings == [] and p.status == "draft"
    assert "경고를 모두 고쳤" in r.get_data(as_text=True)
    assert c.post("/post/nope/autofix").status_code == 404
