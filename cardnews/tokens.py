"""인스타 장기 토큰 만료 추적과 갱신. 토큰 값은 파일에 절대 저장하지 않는다(날짜만).

갱신 API (2026-11-30 확인, developers.facebook.com/docs/instagram-platform/reference/refresh_access_token):
GET https://graph.instagram.com/refresh_access_token?grant_type=ig_refresh_token&access_token=...
- 발급 후 24시간 이상 지났고 만료 전이어야 한다. 응답: access_token, token_type, expires_in(초). 갱신 시점부터 60일.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import requests

REFRESH_URL = "https://graph.instagram.com/refresh_access_token"
WARN_DAYS = 10


class TokenError(Exception):
    pass


@dataclass(frozen=True)
class TokenInfo:
    issued_at: datetime
    expires_at: datetime


def load_token_info(path: Path) -> TokenInfo | None:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return TokenInfo(datetime.fromisoformat(d["issued_at"]), datetime.fromisoformat(d["expires_at"]))
    except (OSError, ValueError, KeyError):
        return None


def save_token_info(path: Path, info: TokenInfo) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"issued_at": info.issued_at.isoformat(), "expires_at": info.expires_at.isoformat()}),
                   encoding="utf-8")
    os.replace(tmp, path)


def days_left(info: TokenInfo, now: datetime) -> int:
    return max(0, (info.expires_at - now).days)


def needs_warning(info: TokenInfo | None, now: datetime, threshold: int = WARN_DAYS) -> bool:
    return info is None or days_left(info, now) <= threshold


def refresh_token(access_token: str, api_version: str, http=requests) -> dict:
    try:
        r = http.get(REFRESH_URL, params={"grant_type": "ig_refresh_token", "access_token": access_token}, timeout=60)
    except requests.RequestException as e:
        raise TokenError(f"토큰 갱신 연결 실패 ({e.__class__.__name__})") from None
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code != 200 or "access_token" not in body:
        msg = str((body.get("error") or {}).get("message") or f"HTTP {r.status_code}")
        raise TokenError("토큰 갱신 실패: " + msg.replace(access_token, "***"))
    return {"access_token": body["access_token"], "expires_in": int(body.get("expires_in", 0))}
