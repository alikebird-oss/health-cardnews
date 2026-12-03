from types import SimpleNamespace

import pytest

from cardnews.publisher import InstagramClient, PublishError

URLS = [f"https://raw.githubusercontent.com/me/repo/main/publish/p1/card_{i:02d}.jpg" for i in range(1, 4)]


class Http:
    """요청을 기록하고 순서대로 응답한다. status_seq: 컨테이너 상태 폴링 응답 목록."""

    def __init__(self, status_seq=None, fail_on=None):
        self.calls = []
        self.status_seq = list(status_seq or [])
        self.fail_on = fail_on
        self.n = 0

    def _resp(self, payload, code=200):
        return SimpleNamespace(status_code=code, json=lambda: payload, text=str(payload))

    def post(self, url, data=None, headers=None, timeout=None):
        self.calls.append(("POST", url, dict(data or {}), headers))
        if self.fail_on and self.fail_on in url and (self.fail_on != "/media" or "media_publish" not in url):
            return self._resp({"error": {"message": "Invalid parameter", "code": 100}}, 400)
        self.n += 1
        if url.endswith("/media_publish"):
            return self._resp({"id": "MEDIA1"})
        return self._resp({"id": f"C{self.n}"})

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(("GET", url, dict(params or {}), headers))
        code = self.status_seq.pop(0) if self.status_seq else "FINISHED"
        return self._resp({"status_code": code, "id": url.rsplit("/", 1)[-1]})


def client(http):
    return InstagramClient("IGID", "SECRET_TOKEN", "v27.0", http=http, sleep=lambda s: None)


def test_calls_in_expected_order_with_expected_params():
    http = Http()
    assert client(http).publish_carousel(URLS, "캡션") == "MEDIA1"
    posts = [c for c in http.calls if c[0] == "POST"]
    assert [c[1] for c in posts[:3]] == ["https://graph.instagram.com/v27.0/IGID/media"] * 3
    assert posts[0][2] == {"image_url": URLS[0], "is_carousel_item": "true"}
    assert posts[3][2]["media_type"] == "CAROUSEL" and posts[3][2]["caption"] == "캡션"
    assert posts[4][1] == "https://graph.instagram.com/v27.0/IGID/media_publish"
    assert posts[4][2] == {"creation_id": "C4"}


def test_token_sent_as_bearer_header_not_in_url_or_body():
    http = Http()
    client(http).publish_carousel(URLS, "c")
    for method, url, data, headers in http.calls:
        assert headers["Authorization"] == "Bearer SECRET_TOKEN"
        assert "SECRET_TOKEN" not in url and "SECRET_TOKEN" not in str(data)


def test_children_param_is_comma_joined_container_ids():
    http = Http()
    client(http).publish_carousel(URLS, "c")
    assert [c for c in http.calls if c[0] == "POST"][3][2]["children"] == "C1,C2,C3"


def test_polls_until_finished():
    http = Http(status_seq=["IN_PROGRESS", "IN_PROGRESS", "FINISHED"])
    client(http).publish_carousel(URLS, "c")
    gets = [c for c in http.calls if c[0] == "GET"]
    assert gets[0][2] == {"fields": "status_code"}
    assert len(gets) >= 3


def test_poll_timeout_raises_retryable_error():
    http = Http(status_seq=["IN_PROGRESS"] * 1000)
    with pytest.raises(PublishError) as ei:
        client(http).publish_carousel(URLS, "c")
    assert ei.value.retryable and ei.value.stage == "wait"


def test_container_error_status_raises_non_retryable():
    http = Http(status_seq=["ERROR"])
    with pytest.raises(PublishError) as ei:
        client(http).publish_carousel(URLS, "c")
    assert not ei.value.retryable


def test_api_error_json_raises_publish_error_with_stage():
    with pytest.raises(PublishError) as ei:
        client(Http(fail_on="/media_publish")).publish_carousel(URLS, "c")
    assert ei.value.stage == "publish" and "Invalid parameter" in str(ei.value)


def test_error_message_never_contains_token():
    with pytest.raises(PublishError) as ei:
        client(Http(fail_on="/media_publish")).publish_carousel(URLS, "c")
    assert "SECRET_TOKEN" not in str(ei.value)


def test_rejects_png_url():
    with pytest.raises(PublishError) as ei:
        client(Http()).publish_carousel(URLS[:1] + ["https://x/y.png"], "c")
    assert not ei.value.retryable


def test_rejects_one_image_and_twenty_one_images():
    for urls in (URLS[:1], [URLS[0]] * 21):
        with pytest.raises(PublishError):
            client(Http()).publish_carousel(urls, "c")


def test_rejects_caption_over_2200():
    with pytest.raises(PublishError):
        client(Http()).publish_carousel(URLS, "가" * 2201)


def test_assigned_accounts_lists_accounts_with_bearer_header():
    class G(Http):
        def get(self, url, params=None, headers=None, timeout=None):
            self.calls.append(("GET", url, dict(params or {}), headers))
            return SimpleNamespace(status_code=200, json=lambda: {"data": [{"id": "1", "username": "u"}]})
    http = G()
    c = InstagramClient("IGID", "SECRET_TOKEN", "v27.0", http=http, base_url="https://graph.facebook.com")
    assert c.assigned_accounts() == [{"id": "1", "username": "u"}]
    method, url, params, headers = http.calls[0]
    assert url == "https://graph.facebook.com/v27.0/me/assigned_instagram_accounts"
    assert params == {"fields": "id,username"} and headers["Authorization"] == "Bearer SECRET_TOKEN"


def test_unified_host_is_used_for_publishing_calls():
    http = Http()
    c = InstagramClient("IGID", "T", "v27.0", http=http, sleep=lambda s: None, base_url="https://graph.facebook.com")
    c.publish_carousel(URLS, "c")
    assert all(call[1].startswith("https://graph.facebook.com/v27.0/") for call in http.calls)


def test_error_carries_container_ids_created_so_far():
    with pytest.raises(PublishError) as ei:
        client(Http(fail_on="/media_publish")).publish_carousel(URLS, "c")
    assert ei.value.container_ids == ["C1", "C2", "C3", "C4"]
