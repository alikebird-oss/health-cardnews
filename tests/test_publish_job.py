import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from cardnews.publish_job import due_posts, load_queue, run
from cardnews.publisher import PublishError

KST = ZoneInfo("Asia/Seoul")
NOW = datetime(2026, 12, 1, 12, 5, tzinfo=KST)


def write(pdir, pid, status="approved", at="2026-12-01T12:00:00+09:00", **extra):
    d = pdir / pid
    d.mkdir(parents=True, exist_ok=True)
    data = {"id": pid, "status": status, "scheduled_at": at, "caption": "c",
            "image_urls": ["https://x/card_01.jpg", "https://x/card_02.jpg"], "media_id": None,
            "published_at": None, "container_ids": [], "error": None, **extra}
    (d / "post.json").write_text(json.dumps(data), encoding="utf-8")


def read(pdir, pid):
    return json.loads((pdir / pid / "post.json").read_text(encoding="utf-8"))


class Client:
    def __init__(self, errors=None, on_call=None):
        self.calls = []
        self.errors = list(errors or [])
        self.on_call = on_call

    def publish_carousel(self, urls, caption):
        self.calls.append(urls)
        if self.on_call:
            self.on_call()
        if self.errors:
            raise self.errors.pop(0)
        return f"M{len(self.calls)}"


def test_only_approved_and_due_posts_are_published(tmp_path):
    write(tmp_path, "due")
    write(tmp_path, "later", at="2026-12-01T19:00:00+09:00")
    c = Client()
    run(tmp_path, c, NOW, daily_cap=8)
    assert read(tmp_path, "due")["status"] == "published" and read(tmp_path, "due")["media_id"] == "M1"
    assert read(tmp_path, "later")["status"] == "approved"
    assert len(c.calls) == 1


def test_unapproved_post_never_published_even_if_due(tmp_path):
    for st in ("draft", "cancelled", "rejected"):
        write(tmp_path, st, status=st)
    c = Client()
    run(tmp_path, c, NOW, daily_cap=8)
    assert c.calls == []


def test_marks_publishing_and_checkpoints_before_calling_api(tmp_path):
    write(tmp_path, "p")
    seen = []
    checkpoints = []
    c = Client(on_call=lambda: seen.append(read(tmp_path, "p")["status"]))
    run(tmp_path, c, NOW, daily_cap=8, checkpoint=lambda m: checkpoints.append((m, read(tmp_path, "p")["status"])))
    assert seen == ["publishing"]
    assert checkpoints[0][1] == "publishing"


def test_second_run_does_not_republish_published_post(tmp_path):
    write(tmp_path, "p")
    c = Client()
    run(tmp_path, c, NOW, daily_cap=8)
    run(tmp_path, c, NOW + timedelta(minutes=15), daily_cap=8)
    assert len(c.calls) == 1


def test_overlapping_run_skips_post_already_publishing(tmp_path):
    write(tmp_path, "p", status="publishing", publishing_since=(NOW - timedelta(minutes=5)).isoformat())
    c = Client()
    run(tmp_path, c, NOW, daily_cap=8)
    assert c.calls == [] and read(tmp_path, "p")["status"] == "publishing"


def test_stale_publishing_marked_failed_needs_check_and_not_republished(tmp_path):
    write(tmp_path, "p", status="publishing", publishing_since=(NOW - timedelta(minutes=45)).isoformat())
    c = Client()
    run(tmp_path, c, NOW, daily_cap=8)
    d = read(tmp_path, "p")
    assert c.calls == [] and d["status"] == "failed" and "확인 필요" in d["error"]


def test_daily_cap_stops_at_8_counting_today_kst(tmp_path):
    for i in range(6):
        write(tmp_path, f"done{i}", status="published", published_at=f"2026-12-01T0{i}:30:00+09:00")
    write(tmp_path, "yday", status="published", published_at="2026-11-30T23:30:00+09:00")
    for i in range(3):
        write(tmp_path, f"new{i}", at=f"2026-12-01T1{i}:00:00+09:00")
    c = Client()
    run(tmp_path, c, NOW, daily_cap=8)
    assert len(c.calls) == 2
    assert read(tmp_path, "new2")["status"] == "approved"


def test_retryable_error_retried_once_then_failed_with_error(tmp_path):
    write(tmp_path, "p")
    c = Client(errors=[PublishError("item", "일시 오류", True), PublishError("item", "또 오류", True)])
    run(tmp_path, c, NOW, daily_cap=8)
    d = read(tmp_path, "p")
    assert len(c.calls) == 2 and d["status"] == "failed" and "또 오류" in d["error"]


def test_retryable_error_then_success_publishes(tmp_path):
    write(tmp_path, "p")
    c = Client(errors=[PublishError("item", "일시 오류", True)])
    run(tmp_path, c, NOW, daily_cap=8)
    assert read(tmp_path, "p")["status"] == "published"


def test_error_at_publish_stage_is_not_retried_to_avoid_duplicates(tmp_path):
    write(tmp_path, "p")
    c = Client(errors=[PublishError("publish", "서버 오류", True)])
    run(tmp_path, c, NOW, daily_cap=8)
    d = read(tmp_path, "p")
    assert len(c.calls) == 1 and d["status"] == "failed" and "확인 필요" in d["error"]


def test_dry_run_calls_no_api_and_changes_no_status(tmp_path):
    write(tmp_path, "p")
    c = Client()
    results = run(tmp_path, c, NOW, daily_cap=8, dry_run=True)
    assert c.calls == [] and read(tmp_path, "p")["status"] == "approved"
    assert results[0]["action"] == "would_publish"


def test_late_cron_still_publishes_overdue_post_in_order(tmp_path):
    write(tmp_path, "b", at="2026-12-01T08:30:00+09:00")
    write(tmp_path, "a", at="2026-12-01T07:30:00+09:00")
    c = Client()
    run(tmp_path, c, NOW, daily_cap=8)
    assert [r for r in (read(tmp_path, "a")["media_id"], read(tmp_path, "b")["media_id"])] == ["M1", "M2"]


def test_due_posts_ignores_token_status_file_and_bad_json(tmp_path):
    write(tmp_path, "p")
    (tmp_path / "_token_status.json").write_text("{}")
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "post.json").write_text("{oops")
    q = load_queue(tmp_path)
    assert [x.data["id"] for x in due_posts(q, NOW)] == ["p"]
