import json
from datetime import datetime, timedelta, timezone

from cardnews.ego_import import import_ego_file, items_from_results, parse_count
from cardnews.trends import TrendStore

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 10, 22, 0, tzinfo=KST)


def entry(**kw):
    base = {"channel": "health_kr", "href": "/health_kr/p/AbC_1/", "alt": "Photo by 헬스 on December 10, 2026.",
            "date": "2026-12-10", "likes": "42", "comments": "3"}
    base.update(kw)
    return base


def test_parse_count_handles_korean_units_and_commas():
    assert parse_count("42") == 42
    assert parse_count("1,234") == 1234
    assert parse_count("1.2만") == 12000
    assert parse_count("3천") == 3000
    assert parse_count("2.5K") == 2500
    assert parse_count("") is None and parse_count(None) is None and parse_count("abc") is None


def test_converts_entry_to_trend_item():
    [it] = items_from_results({"results": [entry()]}, NOW)
    assert it.id == "ego-AbC_1" and it.source == "@health_kr"
    assert it.like_count == 42 and it.comments_count == 3
    assert it.permalink == "https://www.instagram.com/health_kr/p/AbC_1/"
    assert it.timestamp.startswith("2026-12-10T12:00")
    assert it.caption == ""  # "Photo by ..." 는 글이 아니다


def test_fetched_caption_is_kept_and_reel_is_marked():
    [it] = items_from_results({"results": [entry(href="/health_kr/reel/Zz9/", caption="  무릎 건강 팁  ")]}, NOW)
    assert it.caption == "무릎 건강 팁" and it.media_type == "REEL"


def test_reel_alt_text_is_used_as_caption_when_not_a_photo_description():
    [it] = items_from_results({"results": [entry(alt="간에 안 좋은 음식 10가지", date=None)]}, NOW)
    assert it.caption == "간에 안 좋은 음식 10가지"
    assert it.timestamp.startswith("2026-12-10")  # 날짜 없음 → 조사 시각 기준


def test_drops_old_unreadable_and_malformed_entries():
    results = [entry(date="2026-12-01"), entry(likes=None, comments=None), entry(href="/x/"), entry(href="/a/p/Ok1/")]
    ids = [i.id for i in items_from_results({"results": results}, NOW)]
    assert ids == ["ego-Ok1"]


def test_hidden_likes_with_comments_is_kept():
    [it] = items_from_results({"results": [entry(likes=None, comments="7")]}, NOW)
    assert it.like_count is None and it.comments_count == 7


def test_import_file_merges_into_store_and_keeps_used_flag(tmp_path):
    f = tmp_path / "ego_results.json"
    f.write_text(json.dumps({"results": [entry()]}), encoding="utf-8")
    store = TrendStore(tmp_path / "trends.json")
    assert import_ego_file(store, f, NOW) == 1
    store.mark_used("ego-AbC_1")
    assert import_ego_file(store, f, NOW) == 0
    assert store.get("ego-AbC_1").used is True
    assert [i.id for i in store.ranked(NOW)] == []  # 사용한 것은 후보에서 빠진다


def test_import_file_missing_or_broken_returns_zero(tmp_path):
    store = TrendStore(tmp_path / "trends.json")
    assert import_ego_file(store, tmp_path / "none.json", NOW) == 0
    bad = tmp_path / "bad.json"
    bad.write_text("{nope", encoding="utf-8")
    assert import_ego_file(store, bad, NOW) == 0
