"""다른 건강 채널·해시태그의 인기 게시물 검색 (공식 API만, 스크래핑 없음).

Meta 문서 확인 (2026-11-30):
- Business Discovery: GET /{내 IG ID}?fields=business_discovery.username(아이디){media{...}}
  Facebook 로그인 경로(graph.facebook.com)만. 권한 instagram_basic, instagram_manage_insights, pages_read_engagement.
  미디어 필드는 IG Media 공개 필드(id, caption, like_count, comments_count, media_type, media_url,
  thumbnail_url, permalink, timestamp)를 요청한다(문서에 전체 목록 없음 → 실제 호출로 확인 필요).
- Hashtag Search: GET /ig_hashtag_search?user_id=&q= → GET /{hashtag-id}/top_media?user_id=&fields=...
  "Instagram Public Content Access" 기능 승인(앱 검수 + 비즈니스 인증) 필요. 7일 동안 고유 해시태그 30개.
  top_media에서는 username을 요청할 수 없다.
- 좋아요를 숨긴 게시물은 like_count가 빠진다 → 댓글 수로 대신 정렬.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

import requests

MEDIA_FIELDS = "id,caption,like_count,comments_count,media_type,media_url,thumbnail_url,permalink,timestamp"
HASHTAG_FIELDS = "id,caption,like_count,comments_count,media_type,media_url,permalink,timestamp"
HASHTAG_LIMIT = 30
HASHTAG_WINDOW = timedelta(days=7)
MAX_AGE = timedelta(days=30)
_USERNAME = re.compile(r"^[A-Za-z0-9._]{1,30}$")


class DiscoveryError(Exception):
    pass


def _parse_ts(value: str) -> datetime | None:
    for fmt in ("%Y-%m-%dT%H:%M:%S%z",):
        try:
            return datetime.strptime(value, fmt)
        except (TypeError, ValueError):
            pass
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


@dataclass
class TrendItem:
    id: str
    source: str
    caption: str
    like_count: int | None
    comments_count: int
    media_type: str
    media_url: str
    permalink: str
    timestamp: str
    used: bool = False

    @classmethod
    def from_api(cls, d: dict, source: str) -> "TrendItem":
        return cls(id=str(d["id"]), source=source, caption=d.get("caption") or "",
                   like_count=d.get("like_count"), comments_count=int(d.get("comments_count") or 0),
                   media_type=d.get("media_type", ""), media_url=d.get("media_url") or d.get("thumbnail_url") or "",
                   permalink=d.get("permalink", ""), timestamp=d.get("timestamp", ""))

    def engagement(self) -> int:
        base = self.like_count if self.like_count is not None else self.comments_count * 10
        return base + self.comments_count * 3


class DiscoveryClient:
    def __init__(self, ig_user_id: str, fb_token: str, api_version: str, http=requests,
                 host: str = "https://graph.facebook.com", usage_path: Path | None = None,
                 hashtag_enabled: bool = False, now=None):
        self.ig = ig_user_id
        self._token = fb_token
        self.base = f"{host}/{api_version}"
        self.http = http
        self.usage_path = Path(usage_path) if usage_path else None
        self.hashtag_enabled = hashtag_enabled
        self.now = now or (lambda: datetime.now().astimezone())

    def _get(self, url: str, params: dict) -> dict:
        try:
            r = self.http.get(url, params={**params, "access_token": self._token}, timeout=30)
        except requests.RequestException as e:
            raise DiscoveryError(f"검색 연결 실패 ({e.__class__.__name__})") from None
        try:
            body = r.json()
        except ValueError:
            body = {}
        if r.status_code != 200 or "error" in body:
            msg = str((body.get("error") or {}).get("message") or f"HTTP {r.status_code}")
            raise DiscoveryError("검색 실패: " + msg.replace(self._token, "***"))
        return body

    def business_discovery(self, username: str, limit: int = 12) -> list[TrendItem]:
        username = username.strip().lstrip("@")
        if not _USERNAME.match(username):
            raise DiscoveryError(f"인스타 아이디 형식이 올바르지 않습니다: {username}")
        fields = f"business_discovery.username({username}){{media.limit({limit}){{{MEDIA_FIELDS}}}}}"
        body = self._get(f"{self.base}/{self.ig}", {"fields": fields})
        data = ((body.get("business_discovery") or {}).get("media") or {}).get("data") or []
        return [TrendItem.from_api(d, f"@{username}") for d in data if d.get("id")]

    def _usage(self) -> list[dict]:
        if not self.usage_path or not self.usage_path.exists():
            return []
        try:
            return json.loads(self.usage_path.read_text(encoding="utf-8"))
        except ValueError:
            return []

    def _record_usage(self, tag: str) -> None:
        now = self.now()
        recent = [u for u in self._usage() if now - datetime.fromisoformat(u["at"]) < HASHTAG_WINDOW]
        tags = {u["tag"] for u in recent}
        if tag not in tags and len(tags) >= HASHTAG_LIMIT:
            raise DiscoveryError(f"해시태그 검색은 7일 동안 {HASHTAG_LIMIT}개까지만 할 수 있습니다(Meta 제한). 며칠 뒤 다시 시도해 주세요.")
        recent.append({"tag": tag, "at": now.isoformat()})
        if self.usage_path:
            self.usage_path.parent.mkdir(parents=True, exist_ok=True)
            self.usage_path.write_text(json.dumps(recent, ensure_ascii=False), encoding="utf-8")

    def hashtag_top_media(self, tag: str) -> list[TrendItem]:
        if not self.hashtag_enabled:
            raise DiscoveryError("해시태그 검색은 Meta 앱 검수(Instagram Public Content Access) 승인 후 설정에서 켤 수 있습니다.")
        tag = tag.strip().lstrip("#")
        if not tag or re.search(r"\s", tag):
            raise DiscoveryError(f"해시태그 형식이 올바르지 않습니다: {tag}")
        self._record_usage(tag)
        found = self._get(f"{self.base}/ig_hashtag_search", {"user_id": self.ig, "q": tag}).get("data") or []
        if not found:
            return []
        body = self._get(f"{self.base}/{found[0]['id']}/top_media", {"user_id": self.ig, "fields": HASHTAG_FIELDS})
        return [TrendItem.from_api(d, f"#{tag}") for d in body.get("data") or [] if d.get("id")]


class TrendStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def _load(self) -> dict:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return {"items": {k: TrendItem(**v) for k, v in raw.get("items", {}).items()},
                    "last_search": raw.get("last_search"), "last_error": raw.get("last_error")}
        except (OSError, ValueError, TypeError):
            return {"items": {}, "last_search": None, "last_error": None}

    def _save(self, state: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"items": {k: asdict(v) for k, v in state["items"].items()},
                                   "last_search": state["last_search"], "last_error": state.get("last_error")},
                                  ensure_ascii=False, indent=2),
                       encoding="utf-8")
        os.replace(tmp, self.path)

    def merge(self, items: list[TrendItem], searched_at: datetime | None = None) -> int:
        state = self._load()
        new = 0
        for it in items:
            old = state["items"].get(it.id)
            if old is None:
                new += 1
            else:
                it.used = old.used
                if not it.caption and old.caption:  # 나중에 따로 읽어 둔 글은 다시 조사해도 지우지 않는다
                    it.caption = old.caption
            state["items"][it.id] = it
        if searched_at:
            state["last_search"] = searched_at.isoformat()
        self._save(state)
        return new

    def get(self, media_id: str) -> TrendItem:
        return self._load()["items"][media_id]

    def mark_used(self, media_id: str) -> None:
        state = self._load()
        if media_id in state["items"]:
            state["items"][media_id].used = True
            self._save(state)

    def set_caption(self, media_id: str, caption: str) -> None:
        state = self._load()
        if media_id in state["items"]:
            state["items"][media_id].caption = caption
            self._save(state)

    def set_error(self, message: str | None) -> None:
        state = self._load()
        state["last_error"] = message
        self._save(state)

    def last_error(self) -> str | None:
        return self._load().get("last_error")

    def last_search(self) -> datetime | None:
        v = self._load()["last_search"]
        return datetime.fromisoformat(v) if v else None

    def ranked(self, now: datetime, limit: int = 12) -> list[TrendItem]:
        scored = []
        for it in self._load()["items"].values():
            ts = _parse_ts(it.timestamp)
            if it.used or ts is None or now - ts > MAX_AGE:
                continue
            hours = max(0.0, (now - ts).total_seconds() / 3600)
            scored.append((it.engagement() / (hours + 2), it))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [it for _, it in scored[:limit]]


def search_all(client: DiscoveryClient, settings, store: TrendStore) -> tuple[int, list[str]]:
    items: list[TrendItem] = []
    errors: list[str] = []
    for name in settings.competitors:
        try:
            items += client.business_discovery(name)
        except DiscoveryError as e:
            errors.append(f"@{name.lstrip('@')}: {e}")
    if settings.hashtag_search_enabled:
        for tag in settings.hashtags:
            try:
                items += client.hashtag_top_media(tag)
            except DiscoveryError as e:
                errors.append(f"#{tag.lstrip('#')}: {e}")
    sources = len(settings.competitors) + (len(settings.hashtags) if settings.hashtag_search_enabled else 0)
    all_failed = sources > 0 and len(errors) >= sources
    new = store.merge(items, searched_at=None if all_failed else client.now())
    store.set_error(" / ".join(errors[:3]) if errors else None)
    return new, errors
