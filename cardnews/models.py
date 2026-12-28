"""게시물 데이터 모델과 상태 전이 규칙."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime

STATUSES = ("draft", "approved", "publishing", "published", "failed", "rejected")

ALLOWED: dict[str, set[str]] = {
    "draft": {"approved", "rejected"},
    "approved": {"draft", "publishing", "rejected"},
    "publishing": {"published", "failed"},
    "failed": {"approved", "rejected"},
    "published": set(),
    "rejected": set(),
}


class InvalidTransition(Exception):
    pass


def strip_bold(text: str) -> str:
    """'**핵심어**' 표시를 없앤 글."""
    return text.replace("**", "")


@dataclass
class Card:
    heading: str
    body: str


@dataclass
class Post:
    id: str
    topic: str
    category: str
    status: str = "draft"
    cards: list[Card] = field(default_factory=list)
    caption: str = ""
    hashtags: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    image_files: list[str] = field(default_factory=list)
    scheduled_at: str | None = None
    engine: str = ""
    media_id: str | None = None
    error: str | None = None
    attempts: int = 0
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    title: str = ""
    background: str | None = None
    reference: str | None = None  # 참고한 게시물(파일명 또는 @채널)
    format: str = "carousel"  # "carousel"(6~8장) 또는 "single"(1장)
    cover_photo_prompt: str = ""  # 비어 있지 않으면 사진형 카드뉴스
    cover_photo: str = ""
    cover_photo_source: str = ""
    photos_state: str = ""  # "" / "pending" / "running" / "done"
    points: list[str] = field(default_factory=list)  # 사진형 글 카드 문장(**핵심어** 표시)
    title_options: list[str] = field(default_factory=list)  # 고르지 않은 제목 후보
    hidden: bool = False  # 올라간 글을 사용자가 화면에서 치웠는지

    @property
    def is_photo_post(self) -> bool:
        return bool(self.cover_photo_prompt)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Post":
        d = dict(d)
        # 1차안 사진 카드 필드(key_term·photo 등)는 버린다
        d["cards"] = [Card(c.get("heading", ""), c.get("body", "")) for c in d.get("cards", [])]
        return cls(**d)


def check_transition(old: str, new: str) -> None:
    if new not in ALLOWED.get(old, set()):
        raise InvalidTransition(f"'{old}' 상태에서 '{new}' 상태로 바꿀 수 없습니다")
