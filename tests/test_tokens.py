from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from cardnews.tokens import (TokenError, TokenInfo, days_left, load_token_info, needs_warning,
                             refresh_token, save_token_info)

KST = ZoneInfo("Asia/Seoul")
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=KST)


def test_days_left_counts_whole_days():
    info = TokenInfo(issued_at=NOW - timedelta(days=50), expires_at=NOW + timedelta(days=10, hours=5))
    assert days_left(info, NOW) == 10
    assert days_left(TokenInfo(NOW, NOW - timedelta(hours=1)), NOW) == 0


def test_needs_warning_at_10_days_and_when_unknown():
    assert needs_warning(TokenInfo(NOW, NOW + timedelta(days=10)), NOW)
    assert not needs_warning(TokenInfo(NOW, NOW + timedelta(days=11)), NOW)
    assert needs_warning(None, NOW)


def test_save_and_load_roundtrip(tmp_path):
    info = TokenInfo(NOW, NOW + timedelta(days=60))
    save_token_info(tmp_path / "token.json", info)
    assert load_token_info(tmp_path / "token.json") == info
    assert load_token_info(tmp_path / "missing.json") is None


def test_save_token_info_does_not_write_secret(tmp_path):
    save_token_info(tmp_path / "token.json", TokenInfo(NOW, NOW + timedelta(days=60)))
    text = (tmp_path / "token.json").read_text(encoding="utf-8")
    assert "access_token" not in text and set(__import__("json").loads(text)) == {"issued_at", "expires_at"}


def test_refresh_token_returns_new_token_and_expiry():
    class Http:
        def get(self, url, params=None, timeout=None):
            self.url, self.params = url, params
            return SimpleNamespace(status_code=200, json=lambda: {"access_token": "NEW", "token_type": "bearer",
                                                                    "expires_in": 5183944})
    http = Http()
    out = refresh_token("OLD", "v27.0", http=http)
    assert out == {"access_token": "NEW", "expires_in": 5183944}
    assert http.url == "https://graph.instagram.com/refresh_access_token"
    assert http.params == {"grant_type": "ig_refresh_token", "access_token": "OLD"}


def test_refresh_token_error_message_hides_token():
    class Http:
        def get(self, url, params=None, timeout=None):
            return SimpleNamespace(status_code=400, json=lambda: {"error": {"message": "bad token OLD"}})
    with pytest.raises(TokenError) as ei:
        refresh_token("OLD", "v27.0", http=Http())
    assert "OLD" not in str(ei.value)
