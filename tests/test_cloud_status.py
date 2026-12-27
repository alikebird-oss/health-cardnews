"""게시 결과 자동 받기, 승인하면 바로 보내기, 지난 날짜 막기."""
import json
from pathlib import Path

from cardnews.store import Store
from cardnews.sync import refresh_statuses, sync_all
from tests.test_sync import clone, git, make_post, repos, settings_for  # noqa: F401  (fixture)
from tests.test_web import add_post, ctx  # noqa: F401  (fixture)

PAST = "2026-12-01T07:30:00+09:00"
FUTURE = "2026-12-01T12:00:00+09:00"


def _cloud_result(cloud, **kw):
    git(cloud, "pull", "-q")
    pj = Path(cloud) / "publish" / "p1" / "post.json"
    data = {**json.loads(pj.read_text(encoding="utf-8")), **kw}
    pj.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    git(cloud, "commit", "-qam", "result")
    git(cloud, "push", "-q")


def test_refresh_statuses_reads_remote_without_touching_working_files(repos, tmp_path):
    _, laptop, cloud = repos
    store = Store(tmp_path / "posts.json")
    store.add(make_post(tmp_path))
    sync_all(laptop, settings_for(laptop), store)
    head = git(laptop, "rev-parse", "HEAD")
    _cloud_result(cloud, status="published", media_id="m9")
    assert refresh_statuses(laptop, store) == 1
    assert store.get("p1").status == "published" and store.get("p1").media_id == "m9"
    assert git(laptop, "rev-parse", "HEAD") == head and git(laptop, "status", "--porcelain") == ""
    assert refresh_statuses(laptop, store) == 0


def test_refresh_statuses_brings_failure_but_not_an_older_attempt(repos, tmp_path):
    _, laptop, cloud = repos
    store = Store(tmp_path / "posts.json")
    store.add(make_post(tmp_path))
    sync_all(laptop, settings_for(laptop), store)
    _cloud_result(cloud, status="failed", error="토큰 문제")
    p = store.get("p1")
    p.attempts += 1  # 이미 다시 승인한 글은 예전 실패로 되돌리지 않는다
    store.update(p)
    assert refresh_statuses(laptop, store) == 0
    p.attempts -= 1
    store.update(p)
    assert refresh_statuses(laptop, store) == 1
    assert store.get("p1").status == "failed" and store.get("p1").error == "토큰 문제"


def _publish_on_refresh(deps, calls):
    def refresh():
        calls.append(1)
        p = deps.store.get("p1")
        p.status = "published"
        deps.store.update(p)
        return 1
    deps.refresh = refresh


def test_index_refreshes_results_once_in_a_while(ctx):
    deps, c = ctx
    add_post(deps, status="approved", scheduled_at=PAST)
    calls = []
    _publish_on_refresh(deps, calls)
    html = c.get("/").get_data(as_text=True)
    assert "최근 올라간 게시물" in html and "예약됨 (0)" in html
    c.get("/")
    assert calls == [1]  # 새로고침할 때마다 GitHub에 묻지 않는다


def test_index_survives_refresh_failure(ctx):
    deps, c = ctx
    add_post(deps, status="approved", scheduled_at=FUTURE)

    def boom():
        raise RuntimeError("인터넷 없음")
    deps.refresh = boom
    r = c.get("/")
    assert r.status_code == 200 and "게시 결과를 받아 오지 못했습니다" in r.get_data(as_text=True)


def test_post_already_published_in_cloud_cannot_be_changed(ctx):
    deps, c = ctx
    add_post(deps, status="approved", scheduled_at=PAST)
    calls, synced = [], []
    _publish_on_refresh(deps, calls)
    deps.sync = lambda: synced.append(1) or "ok"
    r = c.post("/post/p1/unapprove")
    assert r.status_code == 400 and "이미 인스타그램에 올라간" in r.get_data(as_text=True)
    assert deps.store.get("p1").status == "published" and synced == []


def test_approve_sends_to_github_right_away(ctx):
    deps, c = ctx
    add_post(deps)
    seen = []
    deps.sync = lambda: seen.append(deps.store.get("p1").status) or "ok"
    html = c.post("/post/p1/approve", data={"scheduled_at": "2026-12-01T12:00"},
                  follow_redirects=True).get_data(as_text=True)
    assert seen == ["approved"]
    assert "GitHub로도 보냈습니다" in html and "2026-12-01 12:00" in html


def test_approve_keeps_approval_and_warns_when_sending_fails(ctx):
    deps, c = ctx
    add_post(deps)

    def boom():
        raise RuntimeError("인터넷 없음")
    deps.sync = boom
    html = c.post("/post/p1/approve", data={}, follow_redirects=True).get_data(as_text=True)
    assert deps.store.get("p1").status == "approved"
    assert "아직 GitHub로 보내지 못했습니다" in html and "보냈습니다" not in html
    assert '<div class="danger">승인했습니다' in html  # 실패 안내는 빨간색


def test_retry_sends_to_github_right_away(ctx):
    deps, c = ctx
    add_post(deps, status="failed", scheduled_at=PAST)
    seen = []
    deps.sync = lambda: seen.append(1) or "ok"
    c.post("/post/p1/retry")
    assert seen == [1] and deps.store.get("p1").status == "approved"


def test_approved_post_shows_whether_it_was_sent(ctx, monkeypatch):
    deps, c = ctx
    add_post(deps, status="approved", scheduled_at=FUTURE)
    remote = {}
    monkeypatch.setattr("cardnews.sync.read_remote_post_jsons", lambda repo, ids: remote)
    assert "아직 GitHub로 안 보냄" in c.get("/").get_data(as_text=True)
    remote["p1"] = {"status": "approved", "attempt": deps.store.get("p1").attempts, "scheduled_at": FUTURE}
    html = c.get("/").get_data(as_text=True)
    assert "GitHub로 보냄" in html and "아직 GitHub로 안 보냄" not in html


def test_past_time_is_refused(ctx):
    deps, c = ctx
    add_post(deps)
    r = c.post("/post/p1/approve", data={"scheduled_at": "2026-12-01T08:59"})
    assert r.status_code == 400 and "이미 지난 시각" in r.get_data(as_text=True)
    assert deps.store.get("p1").status == "draft"


def test_background_buttons_hidden_for_ai_cover_posts(ctx):
    deps, c = ctx
    add_post(deps, status="approved", scheduled_at=FUTURE)
    assert "배경 바꾸기" in c.get("/").get_data(as_text=True)  # 예전 방식 카드는 그대로
    p = deps.store.get("p1")
    p.cover_photo_prompt, p.cover_photo = "water", "slot_00.jpg"
    deps.store.update(p)
    html = c.get("/").get_data(as_text=True)
    assert "배경 바꾸기" not in html and "기본 배경</button>" not in html
    r = c.post("/post/p1/background", data={"action": "regen"})
    assert r.status_code == 400 and "다시 만들기" in r.get_data(as_text=True)
    assert deps.store.get("p1").status == "approved"  # 승인이 풀리지 않는다
