"""글 작성기: 프롬프트 → 엔진 → JSON 파싱 → 검증 → (1회 재시도) → 초안 Post."""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime

from .models import Card, Post, strip_bold
from .topics import Topic

STYLES = ["질문형", "체크리스트형", "숫자로 보는 형", "흔한 오해 바로잡기형"]
MIN_CARDS, MAX_CARDS = 3, 5
MAX_HEADING, MAX_BODY, MAX_TITLE, MAX_CAPTION = 20, 90, 30, 2000
MAX_TITLE_CANDIDATES = 3
MIN_POINTS, MAX_POINTS, MAX_POINT, MAX_PHOTO_PROMPT = 3, 6, 40, 200

PROMPT = """너는 한국어 인스타그램 건강 정보 카드뉴스 작가야.
주제: {topic}
카테고리: {category}
구성 스타일: {style}

규칙:
- 사실에 근거한 일반 건강 정보만. "완치", "예방 보장", "치료 효과", "약 끊어도" 같은 단정·과장 표현 금지.
- 쉬운 한국어, 존댓말.
- title과 points에는 이모지(✅💡 등)를 쓰지 마. 카드 글꼴에 없어 네모로 찍힌다. caption에는 써도 된다.
- 제목은 인스타그램에서 스크롤하던 손을 멈추고 다음 장이 보고 싶어지게 써. 규칙:
  1) 답을 제목에 다 말하지 말고 궁금증을 남겨서 다음 장에서 풀리게 해.
  2) 흔한 통념을 뒤집거나("다들 ○○라고 알지만"), 읽는 사람의 일상과 바로 이어지게 써.
  3) '30분', '자기 전 폰'처럼 구체적인 숫자나 장면을 넣어.
  4) "충격", "이것만 먹으면", "의사들이 숨긴", "절대" 같은 낚시성·공포 표현과 과장은 금지. 내용과 다른 약속을 하지 마.
  5) 궁금증은 남겨도 뜻은 한 번에 이해돼야 해. 주어·대상을 빼서 무슨 말인지 모르게 만들지 마(나쁜 예: "10명 중 7명이 달라요" — 무엇이 다른지 없음, 좋은 예: "10명 중 7명은 수술로 낳아요").
- 제목마다 가장 눈에 띄어야 할 말 하나(예: '2층 계단', '7년마다', '공복')를 **이렇게** 별표 두 개로 감싸. 표지에서 그 부분만 노란색으로 칠해진다. 숫자가 있으면 숫자와 붙은 말까지 함께 감싸('**2층**'처럼, '**2**층'은 안 됨). 별표는 글자 수에 세지 않는다.
- title_candidates에 위 규칙을 지킨 서로 다른 제목 후보 3개({max_title}자 이하)를 쓰고, 그중 가장 끌리는 하나를 title에 그대로 넣어.
- points는 캡션 내용을 {min_points}~{max_points}개 짧은 문장(각 {max_point}자 이하)으로 정리해. 문장마다 핵심어 하나를 **이렇게** 별표 두 개로 감싸.
- cover_photo_prompt는 표지에 쓸 사진 설명(한국어 한두 문장, 200자 이하). 기본은 사람이 나오는 사진이야. 병·증상·검사·가족력·통증·잠·운동·식습관·감정처럼 사람이 겪는 이야기는 그 순간을 겪는 사람을 표정과 동작이 보이게 써(예: "60대 여성이 소파에서 일어나다 무릎을 짚고 찡그린 순간"). 나이와 상황은 읽을 사람에 맞춰. 제목의 상황이 사진만 봐도 바로 떠올라야 해(목욕 이야기면 세면대가 아니라 욕조). 옷을 벗는 상황은 가운이나 수건을 단정히 두른 어른으로 써. 본문에 음식이 나와도 제목이 병이나 사람 이야기면 음식만 찍지 말고 사람을 주인공으로 써(예: 위암과 가족 식습관 이야기면 "30대 여성이 가족 저녁 식탁에서 숟가락을 든 채 걱정스러운 표정으로 멈칫한 순간"). 음식·영양제·물건 자체의 성분이나 고르는 법이 주제일 때만 음식·사물 사진으로 써. 유명인, 의사·환자 후기처럼 보이는 장면, 치료 전후 비교, 노출, 상처·피, 글자·로고는 넣지 마.
- caption은 3~6문장 요약 + 저장/공유를 권하는 한 문장. 2000자 이하. 휴대폰에서 읽기 편하게 한두 문장마다 문단을 나누고 문단 사이에 빈 줄(\\n\\n)을 넣어. 첫 문단은 더 읽고 싶어지는 한두 문장으로, 저장/공유 문장은 마지막 문단에 따로 써. 이모지는 문단 앞이나 끝에 전체 2~4개만.
- hashtags는 5~15개, 모두 #으로 시작.
- sources에는 확인할 수 있는 공신력 있는 출처 후보(기관·학회·논문명)를 1~3개.

아래 JSON 객체 하나만 출력해. 다른 말은 쓰지 마.
{{"title_candidates": ["...", "...", "..."], "title": "...", "cover_photo_prompt": "...", "points": ["짧은 문장에 **핵심어** 표시", "..."], "caption": "...", "hashtags": ["#..."], "sources": ["..."]}}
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
        if isinstance(obj, dict) and ("points" in obj or "cards" in obj):
            return obj
    raise WriterError("응답에서 카드뉴스 JSON을 찾지 못했습니다")


def validate_post_dict(d: dict) -> None:
    title = d.get("title")
    if not isinstance(title, str) or not strip_bold(title).strip() or len(strip_bold(title)) > MAX_TITLE:
        raise WriterError(f"title은 1~{MAX_TITLE}자여야 합니다")
    cands = d.get("title_candidates", [])
    if not isinstance(cands, list) or len(cands) > MAX_TITLE_CANDIDATES or not all(
            isinstance(t, str) and t.strip() and len(strip_bold(t).strip()) <= MAX_TITLE for t in cands):
        raise WriterError(f"title_candidates는 {MAX_TITLE}자 이하 제목 {MAX_TITLE_CANDIDATES}개 이하여야 합니다")
    if "points" in d:
        _validate_points(d.get("points"))
    else:
        _validate_cards(d.get("cards"))  # 옛 형식(사진형 아님)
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


def _validate_points(points) -> None:
    if not isinstance(points, list) or not MIN_POINTS <= len(points) <= MAX_POINTS:
        n = len(points) if isinstance(points, list) else 0
        raise WriterError(f"points는 {MIN_POINTS}~{MAX_POINTS}개 문장이어야 합니다 (현재 {n}개)")
    for i, p in enumerate(points, 1):
        if not isinstance(p, str) or not strip_bold(p).strip() or len(strip_bold(p).strip()) > MAX_POINT:
            raise WriterError(f"{i}번 문장은 1~{MAX_POINT}자 글자여야 합니다")


def _validate_cards(cards) -> None:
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


def _other_titles(d: dict) -> list[str]:
    """고르지 않은 제목 후보(중복 없이, 고른 제목 제외)."""
    title, out = d["title"].strip(), []
    for t in d.get("title_candidates", []):
        t = t.strip()
        if t != title and t not in out:
            out.append(t)
    return out


def _new_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]


def generate_post(chain, topic: Topic, index: int, extra: str = "") -> Post:
    style = STYLES[index % len(STYLES)]
    prompt = PROMPT.format(topic=topic.text, category=topic.category, style=style,
                           max_title=MAX_TITLE, min_points=MIN_POINTS, max_points=MAX_POINTS,
                           max_point=MAX_POINT) + (f"\n{extra}\n" if extra else "")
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
            cards=[Card(c["heading"].strip(), c["body"].strip()) for c in d.get("cards", [])]
            if "points" not in d else [],
            points=[p.strip() for p in d.get("points", [])],
            title_options=_other_titles(d),
            cover_photo_prompt=d.get("cover_photo_prompt", "").strip(),
            caption=d["caption"].strip(), hashtags=[t.strip() for t in d["hashtags"]],
            sources=[str(s).strip() for s in d["sources"] if str(s).strip()], engine=engine,
        )
    raise WriterError(f"글 작성 실패(2회 시도): {last_error}")
