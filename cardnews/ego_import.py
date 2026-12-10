"""ego 브라우저로 조사한 결과(JSON)를 '오늘의 인기 게시물 후보'로 바꿔 TrendStore에 넣는다.

조사 스크립트(tools/ego_collect.mjs)가 data/ego_results.json 을 만들고, 이 모듈이 읽어 간다.
- 1주일(7일)이 지난 게시물은 버린다.
- 날짜를 못 읽은 게시물(릴스 등)은 조사 시각에 올라온 것으로 본다.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from .trends import TrendItem, TrendStore

MAX_AGE_DAYS = 7
_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_SHORTCODE = re.compile(r"/(?:p|reel|tv)/([A-Za-z0-9_-]+)/?")


def parse_count(text: str | None) -> int | None:
    """'1,234' / '1.2만' / '3천' / '2.5K' / '1M' → 정수. 못 읽으면 None."""
    if not text:
        return None
    s = text.strip().replace(",", "")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([만천KkMm]?)", s)
    if not m:
        return None
    mult = {"만": 10_000, "천": 1_000, "K": 1_000, "k": 1_000, "M": 1_000_000, "m": 1_000_000}.get(m.group(2), 1)
    return int(round(float(m.group(1)) * mult))


def _timestamp(date_str: str | None, scraped_at: datetime) -> datetime:
    m = _DATE.match(date_str or "")
    if not m:
        return scraped_at
    y, mo, d = (int(x) for x in m.groups())
    return scraped_at.replace(year=y, month=mo, day=d, hour=12, minute=0, second=0, microsecond=0)


def _caption(entry: dict) -> str:
    cap = (entry.get("caption") or "").strip()
    if cap:
        return cap
    alt = (entry.get("alt") or "").strip()
    # 사진 설명 문구("Photo by ...")는 글이 아니라 이미지 설명이라 쓰지 않는다.
    if not alt or alt.startswith(("Photo by", "Photo shared by", "Video by")):
        return ""
    return alt


def items_from_results(data: dict, now: datetime) -> list[TrendItem]:
    scraped_at = now
    raw = data.get("scraped_at")
    if raw:
        try:
            scraped_at = datetime.fromisoformat(raw)
        except ValueError:
            pass
    items: list[TrendItem] = []
    for e in data.get("results", []):
        href = e.get("href") or ""
        m = _SHORTCODE.search(href)
        if not m:
            continue
        likes, comments = parse_count(e.get("likes")), parse_count(e.get("comments"))
        if likes is None and comments is None:
            continue  # 숫자를 못 읽은 게시물은 순위를 매길 수 없다
        ts = _timestamp(e.get("date"), scraped_at)
        if now - ts > timedelta(days=MAX_AGE_DAYS):
            continue
        items.append(TrendItem(
            id=f"ego-{m.group(1)}", source=f"@{e.get('channel', '')}",
            caption=_caption(e), like_count=likes, comments_count=comments or 0,
            media_type="REEL" if "/reel/" in href else "IMAGE", media_url=e.get("media_url") or "",
            permalink="https://www.instagram.com" + href, timestamp=ts.isoformat()))
    return items


def import_ego_file(store: TrendStore, path: Path, now: datetime) -> int:
    """파일이 있으면 읽어서 후보에 합친다. 새로 들어온 개수를 돌려준다(파일이 없거나 깨졌으면 0)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    if not isinstance(data, dict):
        return 0
    return store.merge(items_from_results(data, now), searched_at=now)
