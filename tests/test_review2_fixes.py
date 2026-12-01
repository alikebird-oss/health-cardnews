"""두 번째 최종 리뷰에서 나온 문제를 고정하는 테스트."""
import json
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from cardnews.config import Settings
from cardnews.engines import ClaudeCliEngine, CodexCliEngine
from cardnews.reference import ReferenceInsight
from cardnews.store import Store
from cardnews.sync import sync_all
from cardnews.tokens import TokenInfo, save_token_info
from cardnews.trends import DiscoveryError, TrendStore, search_all
from tests.helpers import make_image
from tests.test_sync import clone, git, make_post, repos  # noqa: F401  (fixture)
from tests.test_web import NOW, add_post, ctx  # noqa: F401  (fixture)

COPIED = "아침에 물 한 잔 마시면 하루 종일 몸이 가벼워집니다"


def _ref_post(deps, c):
    refdir = deps.settings.data_dir / "references"
    refdir.mkdir(parents=True)
    make_image(refdir / "pop.png")
    deps.reference_analyzer = lambda path: ReferenceInsight(source="pop.png", topic="아침 물", category="음식·영양제",
                                                            hook="질문", structure="이유 3가지", why="공감",
                                                            source_text=COPIED)

    class WriteChain:
        def generate(self, prompt, start=0):
            if '"issues"' in prompt:
                return '{"issues": []}', "fake"
            return json.dumps({"title": "아침 물, 왜 좋을까", "cards": [{"heading": "수분", "body": "밤새 잃은 물"}] * 4,
                               "caption": "오늘부터", "hashtags": ["#a"] * 5, "sources": []}, ensure_ascii=False), "fake"
    deps.chain_factory = lambda: WriteChain()
    c.post("/references/pop.png/create", data={"format": "carousel"})
    return deps.store.list("draft")[0]


def test_edit_of_reference_post_rechecks_similarity(ctx):  # noqa: F811
    deps, c = ctx
    post = _ref_post(deps, c)
    assert not any("참고 게시물" in w for w in post.warnings)
    form = {"title": "아침 물", "caption": COPIED, **{f"heading_{i}": "h" for i in range(4)},
            **{f"body_{i}": "b" for i in range(4)}}
    c.post(f"/post/{post.id}/edit", data=form)
    assert any("참고 게시물" in w for w in deps.store.get(post.id).warnings)


def test_reference_source_text_is_kept_out_of_posts_json_and_publish(ctx):  # noqa: F811
    deps, c = ctx
    _ref_post(deps, c)
    assert COPIED not in (deps.settings.data_dir / "posts.json").read_text(encoding="utf-8")


def test_search_all_all_failed_keeps_last_search_and_records_error(tmp_path):
    store = TrendStore(tmp_path / "t.json")

    class Failing:
        def now(self):
            return NOW

        def business_discovery(self, name, limit=12):
            raise DiscoveryError("검색 실패: Error validating access token: Session has expired")
    new, errors = search_all(Failing(), Settings(competitors=["a", "b"]), store)
    assert new == 0 and len(errors) == 2
    assert store.last_search() is None
    assert "Session has expired" in store.last_error()


def test_successful_search_clears_last_error(tmp_path):
    store = TrendStore(tmp_path / "t.json")
    store.set_error("옛 오류")

    class Ok:
        def now(self):
            return NOW

        def business_discovery(self, name, limit=12):
            return []
    search_all(Ok(), Settings(competitors=["a"]), store)
    assert store.last_error() is None and store.last_search() == NOW


def test_trends_card_shows_last_error_and_fb_token_expiry(ctx, tmp_path):  # noqa: F811
    deps, c = ctx
    deps.trend_store = TrendStore(tmp_path / "trends.json")
    deps.trend_store.set_error("검색 실패: Session has expired")
    save_token_info(deps.settings.data_dir / "fb_token.json", TokenInfo(NOW - timedelta(days=55), NOW + timedelta(days=5)))
    html = c.get("/").get_data(as_text=True)
    assert "Session has expired" in html
    assert "검색 토큰" in html and "5일" in html


def test_banner_uses_remote_state_when_push_failed(repos, tmp_path, monkeypatch):  # noqa: F811
    from cardnews.web.app import Deps, create_app
    from cardnews.backgrounds import BackgroundPool
    from cardnews.pipeline import StageTracker
    from cardnews.topics import TopicBank
    remote, laptop, cloud = repos
    s = Settings(github_repo="me/repo", publish_dir=laptop / "publish", data_dir=tmp_path / "data",
                 pool_dir=tmp_path / "bg")
    store = Store(tmp_path / "posts.json")
    store.add(make_post(tmp_path))
    sync_all(laptop, s, store)  # 클라우드에 approved로 올라감
    # 승인 취소 → 로컬 커밋은 cancelled 이지만 push가 실패한 상황
    store.transition("p1", "draft")
    pj = laptop / "publish/p1/post.json"
    d = json.loads(pj.read_text(encoding="utf-8"))
    d["status"] = "cancelled"
    pj.write_text(json.dumps(d), encoding="utf-8")
    git(laptop, "commit", "-qam", "cancel (not pushed)")
    seed = tmp_path / "seed.yaml"
    seed.write_text("{}", encoding="utf-8")
    (tmp_path / "bg").mkdir()
    deps = Deps(settings=s, store=store, bank=TopicBank(tmp_path / "t.json", seed), chain_factory=lambda: None,
                pool=BackgroundPool(tmp_path / "bg", tmp_path / "bgh.json"), tracker=StageTracker(tmp_path / "p.json"),
                now=lambda: NOW)
    html = create_app(deps).test_client().get("/").get_data(as_text=True)
    assert "클라우드에 아직 승인 상태" in html


def test_background_change_of_failed_post_returns_to_draft(ctx):  # noqa: F811
    deps, c = ctx
    add_post(deps, status="failed", scheduled_at="2026-12-01T12:00:00+09:00")
    c.post("/post/p1/background", data={"action": "template"})
    assert deps.store.get("p1").status == "draft"


def test_cli_engines_run_in_isolated_empty_dir():
    seen = []

    def runner(cmd, **kw):
        seen.append(kw.get("cwd"))
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")
    for eng in (ClaudeCliEngine(runner=runner, exe="claude"), CodexCliEngine(runner=runner, exe="codex")):
        eng.generate("p")
    for cwd in seen:
        assert cwd and Path(cwd).is_dir() and list(Path(cwd).iterdir()) == []
        assert Path(cwd).resolve() != Path.cwd().resolve()
