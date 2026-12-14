"""글 작성기: 프롬프트 → 엔진 → JSON 파싱 → 검증 → (1회 재시도) → 초안 Post."""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime

from .models import Card, Post
from .topics import Topic

STYLES = ["질문형", "체크리스트형", "숫자로 보는 형", "흔한 오해 바로잡기형"]
MIN_CARDS, MAX_CARDS = 3, 5
MAX_HEADING, MAX_BODY, MAX_TITLE, MAX_CAPTION = 20, 90, 30, 2000
MAX_KEY_TERM, MAX_TIP, MAX_PHOTO_PROMPT = 12, 40, 200

PROMPT = """너는 한국어 인스타그램 건강 정보 카드뉴스 작가야.
주제: {topic}
카테고리: {category}
구성 스타일: {style}

규칙:
- 사실에 근거한 일반 건강 정보만. "완치", "예방 보장", "치료 효과", "약 끊어도" 같은 단정·과장 표현 금지.
- 쉬운 한국어, 존댓말. 본문 카드 {min_cards}~{max_cards}장.
- title, heading, body에는 이모지(✅💡 등)를 쓰지 마. 카드 글꼴에 없어 네모로 찍힌다. caption에는 써도 된다.
- 각 카드 heading은 {max_heading}자 이하, body는 {max_body}자 이하.
- title은 {max_title}자 이하로 호기심을 끄는 제목. title에는 '채소 3가지'처럼 숫자를 넣어. 숫자는 카드 수와 맞춰.
- 각 카드: heading은 항목 이름, body는 근거 1~2문장(수치가 있으면 넣기), key_term은 핵심 성분이나 핵심 단어({max_key}자 이하, 없으면 빈 문자열), tip은 바로 실천할 한 줄({max_tip}자 이하).
- photo_prompt와 cover_photo_prompt는 그 카드에 어울리는 사진 설명(한국어 한두 문장). 음식·사물 위주로, 글자·로고·사람 얼굴은 넣지 마.
- caption은 3~6문장 요약 + 저장/공유를 권하는 한 문장. 2000자 이하.
- hashtags는 5~15개, 모두 #으로 시작.
- sources에는 확인할 수 있는 공신력 있는 출처 후보(기관·학회·논문명)를 1~3개.

아래 JSON 객체 하나만 출력해. 다른 말은 쓰지 마.
{{"title": "...", "cover_photo_prompt": "...", "cards": [{{"heading": "...", "body": "...", "key_term": "...", "tip": "...", "photo_prompt": "..."}}], "caption": "...", "hashtags": ["#..."], "sources": ["..."]}}
"""


class WriterError(Exception):
    pass


def parse_post_json(text: str) -> dict:
    text = re.sub(r"```(?:json)?", "", text or "")
    decoder = json.JSONDecoder()
    for m in re.finditer(r"\{", text):
        try:
            obj, _ = decoder.raw_decode(text[m.start():])
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and "cards" in obj:
            return obj
    raise WriterError("응답에서 카드뉴스 JSON을 찾지 못했습니다")


def validate_post_dict(d: dict) -> None:
    title = d.get("title")
    if not isinstance(title, str) or not title.strip() or len(title) > MAX_TITLE:
        raise WriterError(f"title은 1~{MAX_TITLE}자여야 합니다")
    cards = d.get("cards")
    if not isinstance(cards, list) or not MIN_CARDS <= len(cards) <= MAX_CARDS:
        raise WriterError(f"본문 카드는 {MIN_CARDS}~{MAX_CARDS}장이어야 합니다 (현재 {len(cards) if isinstance(cards, list) else 0}장)")
    for i, c in enumerate(cards, 1):
        if not isinstance(c, dict):
            raise WriterError(f"{i}번 카드가 heading/body 형식이 아닙니다")
        h, b = c.get("heading", ""), c.get("body", "")
        if not isinstance(h, str) or not h.strip() or len(h) > MAX_HEADING:
            raise WriterError(f"{i}번 카드 heading은 1~{MAX_HEADING}자여야 합니다")
        if not isinstance(b, str) or not b.strip() or len(b) > MAX_BODY:
            raise WriterError(f"{i}번 카드 body는 1~{MAX_BODY}자여야 합니다")
        for key, limit in (("key_term", MAX_KEY_TERM), ("tip", MAX_TIP), ("photo_prompt", MAX_PHOTO_PROMPT)):
            v = c.get(key, "")
            if not isinstance(v, str) or len(v.strip()) > limit:
                raise WriterError(f"{i}번 카드 {key}는 {limit}자 이하 글자여야 합니다")
    cover = d.get("cover_photo_prompt", "")
    if not isinstance(cover, str) or len(cover.strip()) > MAX_PHOTO_PROMPT:
        raise WriterError(f"cover_photo_prompt는 {MAX_PHOTO_PROMPT}자 이하 글자여야 합니다")
    cap = d.get("caption")
    if not isinstance(cap, str) or not cap.strip() or len(cap) > MAX_CAPTION:
        raise WriterError(f"caption은 1~{MAX_CAPTION}자여야 합니다")
    tags = d.get("hashtags")
    if not isinstance(tags, list) or not 5 <= len(tags) <= 15 or not all(
            isinstance(t, str) and t.startswith("#") and len(t) > 1 for t in tags):
        raise WriterError("hashtags는 #으로 시작하는 5~15개여야 합니다")
    if not isinstance(d.get("sources"), list):
        raise WriterError("sources는 목록이어야 합니다")


def _new_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]


def generate_post(chain, topic: Topic, index: int, extra: str = "") -> Post:
    style = STYLES[index % len(STYLES)]
    prompt = PROMPT.format(topic=topic.text, category=topic.category, style=style,
                           min_cards=MIN_CARDS, max_cards=MAX_CARDS, max_heading=MAX_HEADING,
                           max_body=MAX_BODY, max_title=MAX_TITLE,
                           max_key=MAX_KEY_TERM, max_tip=MAX_TIP) + (f"\n{extra}\n" if extra else "")
    last_error = None
    for attempt in range(2):
        p = prompt if attempt == 0 else (
            prompt + f"\n\n이전 응답에 문제가 있었어: {last_error}\n규칙을 지켜서 JSON만 다시 출력해.")
        text, engine = chain.generate(p, start=index)
        try:
            d = parse_post_json(text)
            validate_post_dict(d)
        except WriterError as e:
            last_error = str(e)
            continue
        return Post(
            id=_new_id(), topic=topic.text, category=topic.category, status="draft",
            title=d["title"].strip(),
            cards=[Card(c["heading"].strip(), c["body"].strip(), key_term=c.get("key_term", "").strip(),
                        tip=c.get("tip", "").strip(), photo_prompt=c.get("photo_prompt", "").strip())
                   for c in d["cards"]],
            cover_photo_prompt=d.get("cover_photo_prompt", "").strip(),
            caption=d["caption"].strip(), hashtags=[t.strip() for t in d["hashtags"]],
            sources=[str(s).strip() for s in d["sources"] if str(s).strip()], engine=engine,
        )
    raise WriterError(f"글 작성 실패(2회 시도): {last_error}")
