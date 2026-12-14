from pathlib import Path

import pytest

from cardnews.config import Settings, load_settings


def test_defaults(tmp_path):
    p = tmp_path / "settings.yaml"
    p.write_text("", encoding="utf-8")
    s = load_settings(p)
    assert s.timezone == "Asia/Seoul"
    assert s.daily_cap == 8
    assert s.slots == ["07:30", "08:30", "12:00", "12:40", "19:00", "20:00"]
    assert s.engines == ["claude", "codex", "gemini"]
    assert s.card_size == (1080, 1350)
    assert s.branch == "main"
    assert s.data_dir == Path("data")


def test_overrides_from_yaml(tmp_path):
    p = tmp_path / "settings.yaml"
    p.write_text("daily_cap: 5\ngithub_repo: me/repo\n", encoding="utf-8")
    s = load_settings(p)
    assert s.daily_cap == 5
    assert s.github_repo == "me/repo"


def test_unknown_key_raises(tmp_path):
    p = tmp_path / "settings.yaml"
    p.write_text("daily_capp: 5\n", encoding="utf-8")
    with pytest.raises(ValueError, match="daily_capp"):
        load_settings(p)


def test_ig_api_host_defaults_to_unified_login_host():
    assert Settings().ig_api_host == "https://graph.facebook.com"


def test_image_url_format():
    s = Settings(github_repo="me/repo")
    assert s.image_url("p1", 2) == "https://raw.githubusercontent.com/me/repo/main/publish/p1/card_02.jpg"


def test_photo_defaults(tmp_path):
    p = tmp_path / "s.yaml"
    p.write_text("", encoding="utf-8")
    s = load_settings(p)
    assert s.image_daily_limit == 30 and s.image_timeout == 240
    assert s.channel_name == "@body_facts.zip"
