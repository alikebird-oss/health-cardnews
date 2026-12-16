import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import keyring
import pytest
from keyring.backend import KeyringBackend

from cardnews import secret_store
from cardnews.trends import DiscoveryClient, DiscoveryError, TrendItem, TrendStore, search_all
from cardnews.config import Settings

KST = ZoneInfo("Asia/Seoul")
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=KST)


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        self.data = {}

    def get_password(self, service, username):
        return self.data.get((service, username))

    def set_password(self, service, username, password):
        self.data[(service, username)] = password

    def delete_password(self, service, username):
        self.data.pop((service, username), None)


@pytest.fixture
def mem_keyring():
    old = keyring.get_keyring()
    kr = MemoryKeyring()
    keyring.set_keyring(kr)
    yield kr
    keyring.set_keyring(old)


def media(mid, likes=100, comments=5, hours_ago=5, caption="건강 정보 캡션"):
    d = {"id": mid, "caption": caption, "comments_count": comments, "media_type": "IMAGE",
         "media_url": f"https://cdn/{mid}.jpg", "permalink": f"https://instagram.com/p/{mid}",
         "timestamp": (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%S+0000")}
    if likes is not None:
        d["like_count"] = likes
    return d


class Http:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, dict(params or {})))
        for key, payload in self.routes.items():
            if key in url:
                code = payload.pop("_status", 200) if isinstance(payload, dict) else 200
                return SimpleNamespace(status_code=code, json=lambda p=payload: p)
        return SimpleNamespace(status_code=404, json=lambda: {"error": {"message": "not found"}})


def client(http, tmp_path, enabled=False):
    return DiscoveryClient("IGID", "FBTOKEN", "v27.0", http=http, usage_path=tmp_path / "usage.json",
                           hashtag_enabled=enabled, now=lambda: NOW)


def test_business_discovery_request_shape_and_parsing(tmp_path):
    http = Http({"/IGID": {"business_discovery": {"media": {"data": [media("m1"), media("m2", likes=None)]}}}})
    items = client(http, tmp_path).business_discovery("health_kr")
    url, params = http.calls[0]
    assert url == "https://graph.facebook.com/v27.0/IGID"
    assert params["fields"].startswith("business_discovery.username(health_kr){media")
    assert "like_count" in params["fields"] and "permalink" in params["fields"]
    assert params["access_token"] == "FBTOKEN"
    assert [i.id for i in items] == ["m1", "m2"] and items[0].source == "@health_kr"
    assert items[1].like_count is None


def test_business_discovery_rejects_bad_username(tmp_path):
    with pytest.raises(DiscoveryError):
        client(Http({}), tmp_path).business_discovery("bad name){x}")


def test_api_error_is_korean_and_hides_token(tmp_path):
    http = Http({"/IGID": {"_status": 400, "error": {"message": "Invalid token FBTOKEN"}}})
    with pytest.raises(DiscoveryError) as ei:
        client(http, tmp_path).business_discovery("health_kr")
    assert "FBTOKEN" not in str(ei.value) and "검색" in str(ei.value)


def test_hashtag_search_disabled_by_default(tmp_path):
    with pytest.raises(DiscoveryError, match="검수"):
        client(Http({}), tmp_path).hashtag_top_media("건강정보")


def test_hashtag_top_media_flow(tmp_path):
    http = Http({"ig_hashtag_search": {"data": [{"id": "H1"}]}, "/H1/top_media": {"data": [media("t1")]}})
    items = client(http, tmp_path, enabled=True).hashtag_top_media("#건강정보")
    assert items[0].source == "#건강정보"
    assert http.calls[0][1]["q"] == "건강정보" and http.calls[0][1]["user_id"] == "IGID"


def test_hashtag_30_per_7_days_cap(tmp_path):
    c = client(Http({"ig_hashtag_search": {"data": [{"id": "H"}]}, "/H/top_media": {"data": []}}), tmp_path, True)
    for i in range(30):
        c.hashtag_top_media(f"태그{i}")
    c.hashtag_top_media("태그0")  # 이미 쓴 해시태그는 다시 써도 된다
    with pytest.raises(DiscoveryError, match="30"):
        c.hashtag_top_media("새태그")


def test_trend_store_dedupes_by_media_id(tmp_path):
    st = TrendStore(tmp_path / "trends.json")
    item = TrendItem.from_api(media("m1"), "@a")
    assert st.merge([item, item]) == 1
    assert st.merge([TrendItem.from_api(media("m1", likes=500), "@a")]) == 0
    assert st.get("m1").like_count == 500


def test_ranking_prefers_engagement_per_hour_and_hidden_likes_use_comments(tmp_path):
    st = TrendStore(tmp_path / "trends.json")
    st.merge([TrendItem.from_api(media("old_big", likes=1000, hours_ago=200), "@a"),
              TrendItem.from_api(media("fresh", likes=300, hours_ago=3), "@a"),
              TrendItem.from_api(media("hidden", likes=None, comments=20, hours_ago=3), "@b"),
              TrendItem.from_api(media("ancient", likes=99999, hours_ago=24 * 40), "@c")])
    ranked = [i.id for i in st.ranked(NOW, limit=10)]
    assert ranked[0] == "fresh" and "hidden" in ranked and "ancient" not in ranked
    assert ranked.index("hidden") < ranked.index("old_big")


def test_mark_used_hides_item(tmp_path):
    st = TrendStore(tmp_path / "trends.json")
    st.merge([TrendItem.from_api(media("m1"), "@a")])
    st.mark_used("m1")
    assert st.ranked(NOW) == []


def test_search_all_collects_errors_per_source(tmp_path):
    http = Http({"/IGID": {"business_discovery": {"media": {"data": [media("m1")]}}}})
    c = client(http, tmp_path)
    s = Settings(competitors=["good_one"], hashtags=["건강"])
    st = TrendStore(tmp_path / "t.json")
    n, errors = search_all(c, s, st)
    assert n == 1 and errors == []  # 해시태그는 꺼져 있어 건너뜀(오류 아님)


def test_fb_token_never_written_to_files(tmp_path, mem_keyring, monkeypatch):
    monkeypatch.chdir(tmp_path)
    secret_store.set_secret("fb_token", "FB_SECRET_TOKEN")
    assert secret_store.get_secret("fb_token") == "FB_SECRET_TOKEN"
    http = Http({"/IGID": {"business_discovery": {"media": {"data": [media("m1")]}}}})
    st = TrendStore(tmp_path / "t.json")
    search_all(DiscoveryClient("IGID", secret_store.get_secret("fb_token"), "v27.0", http=http,
                               usage_path=tmp_path / "u.json", now=lambda: NOW), Settings(competitors=["a"]), st)
    for f in tmp_path.rglob("*"):
        if f.is_file():
            assert b"FB_SECRET_TOKEN" not in f.read_bytes()
    secret_store.delete_secret("fb_token")
    assert secret_store.get_secret("fb_token") is None


def test_merge_keeps_caption_read_later_and_set_caption(tmp_path):
    from cardnews.trends import TrendItem, TrendStore
    store = TrendStore(tmp_path / "t.json")
    mk = lambda cap: TrendItem(id="e1", source="@a", caption=cap, like_count=1, comments_count=0,
                               media_type="IMAGE", media_url="", permalink="p", timestamp="")
    store.merge([mk("")])
    store.set_caption("e1", "나중에 읽은 글")
    assert store.get("e1").caption == "나중에 읽은 글"
    store.merge([mk("")])  # 다시 조사해도 읽어 둔 글은 지우지 않는다
    assert store.get("e1").caption == "나중에 읽은 글"
