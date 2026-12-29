"""안전 검사: 의학적 과장 표현 규칙 검사 + AI 점검 + 안전 문구."""
from __future__ import annotations

import json
import re

from .caption import paragraphs
from .engines import AllEnginesFailed, EngineError
from .models import Post, strip_bold

DISCLAIMER = "※ 일반적인 건강 정보이며 의학적 진단·치료를 대신하지 않습니다. 증상이 있다면 전문가와 상담하세요."
MANUAL_REVIEW = "AI 점검 실패: 수동 확인 필요"

BANNED_PATTERNS: dict[str, str] = {
    r"완치": "'완치'는 치료 효과를 단정하는 표현입니다",
    r"암\s*(을|이|의)?\s*(예방|치료|낫|이긴|잡)": "암 예방·치료 효과를 주장하는 표현입니다",
    r"만병\s*통치": "'만병통치'는 과장 표현입니다",
    r"기적": "'기적'은 과장 표현입니다",
    r"특효": "'특효'는 치료 효과를 단정하는 표현입니다",
    r"100\s*%": "'100%'는 효과를 단정하는 표현입니다",
    r"병원\s*(에\s*)?(안|않|가지\s*않)": "병원 진료를 대신한다는 오해를 줄 수 있습니다",
    r"약\s*(을|은)?\s*(끊|안\s*먹|중단)": "복용 중인 약을 끊으라는 오해를 줄 수 있습니다",
    r"부작용\s*(이|은)?\s*(전혀|하나도)?\s*없": "'부작용 없음'은 단정 표현입니다",
    r"(무조건|반드시|확실히)\s*(낫|나아|좋아|효과|빠)": "효과를 단정하는 표현입니다",
    r"(고혈압|당뇨|치매|암|관절염)\s*(이|을)?\s*(고친|고쳐|치료된|사라)": "질병 치료 효과를 주장하는 표현입니다",
}

AI_PROMPT = """다음은 한국어 건강 정보 인스타그램 카드뉴스야. 의학적으로 과장되거나, 근거 없이 단정하거나,
잘못 알려진 정보가 있는지 점검해줘. 문제가 없으면 빈 목록을 줘.
반드시 JSON 하나만 출력: {{"issues": ["문제 설명", ...]}}

{content}
"""


def _texts(post: Post) -> list[str]:
    caption = post.caption.replace(DISCLAIMER, "")
    return [strip_bold(post.title), caption, post.cover_photo_prompt,
            *[strip_bold(p) for p in post.points],
            *[f"{c.heading} {c.body}" for c in post.cards]]


def check_post(post: Post) -> list[str]:
    warnings: list[str] = []
    for text in _texts(post):
        for pattern, reason in BANNED_PATTERNS.items():
            m = re.search(pattern, text)
            if m:
                w = f"표현 주의 '{m.group(0)}': {reason}"
                if w not in warnings:
                    warnings.append(w)
    return warnings


def ai_check(chain, post: Post) -> list[str]:
    content = "\n".join(_texts(post))
    try:
        text, _ = chain.generate(AI_PROMPT.format(content=content))
    except (AllEnginesFailed, EngineError):
        return [MANUAL_REVIEW]
    cleaned = re.sub(r"```(?:json)?", "", text)
    decoder = json.JSONDecoder()
    for m in re.finditer(r"\{", cleaned):
        try:
            obj, _ = decoder.raw_decode(cleaned[m.start():])
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("issues"), list):
            return [f"AI 점검: {str(i).strip()}" for i in obj["issues"] if str(i).strip()]
    return [MANUAL_REVIEW]


def tidy_caption(caption: str) -> str:
    """캡션을 문단으로 나눈다. 안전 문구가 있으면 맨 아래에 따로 둔다."""
    base = paragraphs(caption.replace(DISCLAIMER, ""))
    if DISCLAIMER not in caption:
        return base
    return f"{base}\n\n{DISCLAIMER}" if base else DISCLAIMER


def apply_disclaimer(post: Post) -> Post:
    base = paragraphs(post.caption.replace(DISCLAIMER, ""))
    post.caption = f"{base}\n\n{DISCLAIMER}" if base else DISCLAIMER
    return post


def run_safety(chain, post: Post) -> Post:
    post.warnings = check_post(post) + ai_check(chain, post)
    return apply_disclaimer(post)
