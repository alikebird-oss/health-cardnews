"""경고 자동 고치기: AI 점검 경고를 글 엔진에 보여 주고 그 부분만 고친 뒤, 다시 점검한다(최대 2번)."""
from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import Callable

from .imagegen import is_photo_warning
from .models import Post
from .safety import DISCLAIMER, MANUAL_REVIEW, run_safety
from .writer import MAX_POINTS, MIN_POINTS

MAX_ROUNDS = 2

FIX_PROMPT = """너는 한국어 건강 정보 인스타그램 카드뉴스 편집자야. 아래 게시물에 점검 경고가 붙었어.
경고가 지적한 부분만 정확하게 고쳐 줘. 경고와 관계없는 문장은 그대로 둬.
- 말투(친근한 존댓말), 길이, 문장 개수는 지금과 같게 유지해.
- 제목은 짧게, 호기심은 남기되 뜻이 한 번에 이해되고 본문 내용과 맞아야 해.
- 노랗게 강조할 말을 감싼 **굵게** 표시는 문장마다 지금처럼 유지해.
- 확실하지 않은 내용은 단정하지 말고 "~할 수 있어요"처럼 부드럽게 써.
- 캡션은 지금처럼 한두 문장마다 문단을 나누고 문단 사이 빈 줄(\\n\\n)을 유지해.
- 안전 문구(※로 시작하는 문장)는 캡션에 넣지 마. 자동으로 붙어.
반드시 JSON 하나만 출력해. 키는 지금 게시물과 같게: {keys}

[경고]
{warnings}

[지금 게시물]
{content}
"""


def _content(post: Post) -> dict:
    data = {"title": post.title, "caption": post.caption.replace(DISCLAIMER, "").strip()}
    if post.is_photo_post:
        data["points"] = list(post.points)
    else:
        data["cards"] = [{"heading": c.heading, "body": c.body} for c in post.cards]
    return data


def _parse(text: str) -> dict | None:
    cleaned = re.sub(r"```(?:json)?", "", text)
    decoder = json.JSONDecoder()
    for m in re.finditer(r"\{", cleaned):
        try:
            obj, _ = decoder.raw_decode(cleaned[m.start():])
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and ("title" in obj or "caption" in obj):
            return obj
    return None


def _apply(post: Post, obj: dict) -> None:
    """모양이 맞는 값만 반영한다. 빈 제목, 개수가 틀린 문장·카드는 버린다."""
    title = str(obj.get("title") or "").strip()
    if title:
        post.title = title
    caption = str(obj.get("caption") or "").replace(DISCLAIMER, "").strip()
    if caption:
        post.caption = caption
    if post.is_photo_post:
        pts = obj.get("points")
        if isinstance(pts, list):
            pts = [str(x).strip() for x in pts if str(x).strip()]
            if MIN_POINTS <= len(pts) <= MAX_POINTS:
                post.points = pts
    else:
        cards = obj.get("cards")
        if isinstance(cards, list) and len(cards) == len(post.cards) and all(isinstance(c, dict) for c in cards):
            post.cards = [replace(old, heading=str(new.get("heading") or old.heading).strip(),
                                  body=str(new.get("body") or old.body).strip())
                          for old, new in zip(post.cards, cards)]


def fix_post(chain, post: Post, extra_check: Callable[[Post], list[str]] | None = None,
             rounds: int = MAX_ROUNDS) -> tuple[bool, int]:
    """경고를 고치고 다시 점검한다. (경고가 다 없어졌는지, 고친 횟수)를 돌려준다."""
    done = 0
    while True:
        todo = [w for w in post.warnings if w != MANUAL_REVIEW and not is_photo_warning(w)]
        if not todo or done >= rounds:
            break
        data = _content(post)
        text, _ = chain.generate(FIX_PROMPT.format(
            keys=", ".join(data), warnings="\n".join(f"- {w}" for w in todo),
            content=json.dumps(data, ensure_ascii=False, indent=1)))
        done += 1
        obj = _parse(text)
        if obj:
            _apply(post, obj)
        run_safety(chain, post)
        if extra_check:
            post.warnings += extra_check(post)
    if done == 0:  # 고칠 경고가 없었으면(점검 실패만 있었으면) 다시 점검만 한다
        run_safety(chain, post)
        if extra_check:
            post.warnings += extra_check(post)
    return not post.warnings, done
