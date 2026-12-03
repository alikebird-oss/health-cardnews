"""인스타그램 캐러셀 게시 (Instagram API with Instagram Login).

공식 문서 확인 (2026-11-30, developers.facebook.com/docs/instagram-platform/content-publishing):
- 호스트 graph.instagram.com, 버전 v27.0 (Graph API 최신 안정 버전, 2026-11-04).
- 권한: instagram_business_basic, instagram_business_content_publish.
- 1) POST /{ig}/media  image_url, is_carousel_item=true   (항목마다)
  2) POST /{ig}/media  media_type=CAROUSEL, children=쉼표 연결, caption
  3) GET /{container}?fields=status_code  (FINISHED/IN_PROGRESS/ERROR/EXPIRED/PUBLISHED)
  4) POST /{ig}/media_publish  creation_id
- 캐러셀 최대 20장, 이미지는 JPEG만, 캡션 2200자·해시태그 30개 이하.
- 토큰은 Authorization: Bearer 헤더로 보낸다(URL·로그에 남지 않게).
"""
from __future__ import annotations

import time

import requests

MAX_ITEMS = 20
MAX_CAPTION = 2200
POLL_INTERVAL = 10
POLL_TIMEOUT = 300


class PublishError(Exception):
    def __init__(self, stage: str, message: str, retryable: bool, container_ids: list[str] | None = None):
        super().__init__(f"[{stage}] {message}")
        self.stage = stage
        self.retryable = retryable
        self.container_ids = list(container_ids or [])


class InstagramClient:
    def __init__(self, ig_user_id: str, access_token: str, api_version: str, http=requests,
                 sleep=time.sleep, base_url: str = "https://graph.instagram.com"):
        self.ig = ig_user_id
        self._token = access_token
        self.base = f"{base_url}/{api_version}"
        self.http = http
        self.sleep = sleep

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._token}"}

    def _clean(self, text: str) -> str:
        return text.replace(self._token, "***") if self._token else text

    def _call(self, method: str, url: str, stage: str, ids: list[str], **kw) -> dict:
        try:
            if method == "POST":
                r = self.http.post(url, data=kw.get("data"), headers=self._headers(), timeout=60)
            else:
                r = self.http.get(url, params=kw.get("params"), headers=self._headers(), timeout=60)
        except requests.RequestException as e:
            raise PublishError(stage, f"연결 실패 ({e.__class__.__name__})", True, ids) from None
        try:
            body = r.json()
        except ValueError:
            body = {}
        if r.status_code != 200 or "error" in body:
            err = body.get("error", {}) if isinstance(body, dict) else {}
            msg = err.get("message") or f"HTTP {r.status_code}"
            retryable = r.status_code >= 500 or r.status_code == 429 or err.get("is_transient", False)
            raise PublishError(stage, self._clean(str(msg)), bool(retryable), ids)
        return body

    def _wait(self, container_id: str, ids: list[str]) -> None:
        waited = 0
        while True:
            body = self._call("GET", f"{self.base}/{container_id}", "wait", ids, params={"fields": "status_code"})
            status = body.get("status_code")
            if status in ("FINISHED", "PUBLISHED"):
                return
            if status in ("ERROR", "EXPIRED"):
                raise PublishError("wait", f"인스타가 이미지를 처리하지 못했습니다 ({status})", False, ids)
            if waited >= POLL_TIMEOUT:
                raise PublishError("wait", "인스타 처리 대기 시간 초과", True, ids)
            self.sleep(POLL_INTERVAL)
            waited += POLL_INTERVAL

    @staticmethod
    def validate(image_urls: list[str], caption: str, single: bool = False) -> None:
        if single and len(image_urls) != 1:
            raise PublishError("validate", "1장 게시물은 이미지가 정확히 1장이어야 합니다", False)
        if not single and not 2 <= len(image_urls) <= MAX_ITEMS:
            raise PublishError("validate", f"캐러셀 이미지는 2~{MAX_ITEMS}장이어야 합니다", False)
        if not all(u.lower().split("?")[0].endswith((".jpg", ".jpeg")) for u in image_urls):
            raise PublishError("validate", "인스타 API는 JPEG 이미지만 받습니다", False)
        if len(caption) > MAX_CAPTION:
            raise PublishError("validate", f"캡션은 {MAX_CAPTION}자 이하여야 합니다", False)
        if caption.count("#") > 30:
            raise PublishError("validate", "해시태그는 30개 이하여야 합니다", False)

    def publish_carousel(self, image_urls: list[str], caption: str) -> str:
        self.validate(image_urls, caption)
        ids: list[str] = []
        for url in image_urls:
            body = self._call("POST", f"{self.base}/{self.ig}/media", "item", ids,
                              data={"image_url": url, "is_carousel_item": "true"})
            ids.append(body["id"])
        for cid in ids:
            self._wait(cid, ids)
        body = self._call("POST", f"{self.base}/{self.ig}/media", "carousel", ids,
                          data={"media_type": "CAROUSEL", "children": ",".join(ids), "caption": caption})
        parent = body["id"]
        ids.append(parent)
        self._wait(parent, ids)
        body = self._call("POST", f"{self.base}/{self.ig}/media_publish", "publish", ids,
                          data={"creation_id": parent})
        return body["id"]

    def publish_single(self, image_url: str, caption: str) -> str:
        """1장 게시: POST /{ig}/media(image_url, caption) → 상태 확인 → media_publish."""
        self.validate([image_url], caption, single=True)
        ids: list[str] = []
        body = self._call("POST", f"{self.base}/{self.ig}/media", "item", ids,
                          data={"image_url": image_url, "caption": caption})
        ids.append(body["id"])
        self._wait(ids[0], ids)
        body = self._call("POST", f"{self.base}/{self.ig}/media_publish", "publish", ids,
                          data={"creation_id": ids[0]})
        return body["id"]

    def assigned_accounts(self) -> list[dict]:
        """통합 로그인 토큰에 연결된 인스타 계정 목록 [{id, username}]."""
        body = self._call("GET", f"{self.base}/me/assigned_instagram_accounts", "verify", [],
                          params={"fields": "id,username"})
        return list(body.get("data") or [])

    def whoami(self) -> str:
        body = self._call("GET", f"{self.base}/me", "verify", [], params={"fields": "user_id,username"})
        return body.get("username", "")
