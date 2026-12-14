"""설정(settings.yaml) 로드."""
from __future__ import annotations

from dataclasses import dataclass, field, fields
from pathlib import Path

import yaml

_PATH_FIELDS = {"data_dir", "pool_dir", "publish_dir"}


@dataclass
class Settings:
    timezone: str = "Asia/Seoul"
    daily_cap: int = 8
    slots: list[str] = field(default_factory=lambda: ["07:30", "08:30", "12:00", "12:40", "19:00", "20:00"])
    accent_color: str = "#2E7D5B"
    font_regular: str = "C:/Windows/Fonts/malgun.ttf"
    font_bold: str = "C:/Windows/Fonts/malgunbd.ttf"
    engines: list[str] = field(default_factory=lambda: ["claude", "codex", "gemini"])
    gemini_model: str = "gemini-3.5-flash-lite"
    card_size: tuple[int, int] = (1080, 1350)
    github_repo: str = ""
    branch: str = "main"
    api_version: str = "v27.0"
    ig_api_host: str = "https://graph.facebook.com"  # 통합 로그인(시스템 사용자 토큰). 인스타 로그인 토큰이면 https://graph.instagram.com
    data_dir: Path = Path("data")
    pool_dir: Path = Path("data/backgrounds")
    publish_dir: Path = Path("publish")
    # 다른 건강 채널·해시태그 검색 (Facebook 로그인 경로, 노트북에서만)
    competitors: list[str] = field(default_factory=list)
    hashtags: list[str] = field(default_factory=lambda: ["건강정보", "건강상식"])
    hashtag_search_enabled: bool = False  # Meta 앱 검수(Instagram Public Content Access) 승인 후 true
    search_ig_user_id: str = ""
    fb_api_host: str = "https://graph.facebook.com"
    # 사진형 카드 (Codex $imagegen, 노트북에서만)
    image_daily_limit: int = 30
    image_timeout: int = 240
    channel_name: str = "@body_facts.zip"

    def image_url(self, post_id: str, n: int) -> str:
        return (f"https://raw.githubusercontent.com/{self.github_repo}/{self.branch}"
                f"/publish/{post_id}/card_{n:02d}.jpg")


def load_settings(path: Path = Path("settings.yaml")) -> Settings:
    path = Path(path)
    raw = {}
    if path.exists():
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    known = {f.name for f in fields(Settings)}
    unknown = sorted(set(raw) - known)
    if unknown:
        raise ValueError(f"settings.yaml에 알 수 없는 항목이 있습니다: {', '.join(unknown)}")
    for k in _PATH_FIELDS & set(raw):
        raw[k] = Path(raw[k])
    if "card_size" in raw:
        raw["card_size"] = tuple(raw["card_size"])
    return Settings(**raw)
