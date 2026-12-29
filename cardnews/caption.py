"""캡션을 휴대폰에서 읽기 편하게 문단으로 나눈다(문단 사이 빈 줄)."""
from __future__ import annotations

import re

PER_PARAGRAPH = 2
_EMOJI = "[\U0001F000-\U0001FAFF\u2190-\u21FF\u2300-\u27BF\u2B00-\u2BFF\uFE0F\u200D]"
# 문장이 끝나는 자리: 마침표·느낌표·물음표 뒤, 또는 '~요 🧠'처럼 문장부호 없이 이모지로 끝난 뒤
_END = re.compile(rf"(?<=[.!?…])[\"'”’)]*\s+|(?<=[요다])\s+{_EMOJI}+\s+(?!$)")
_STARTS_WITH_EMOJI = re.compile(_EMOJI)


def _sentences(text: str) -> list[str]:
    out, at = [], 0
    for m in _END.finditer(text):
        out.append(text[at:m.end()].strip())
        at = m.end()
    out.append(text[at:].strip())
    merged: list[str] = []
    for s in filter(None, out):
        if merged and not re.search(r"\w", s):  # 글 없이 이모지만 남으면 앞 문장에 붙인다
            merged[-1] += " " + s
        else:
            merged.append(s)
    return merged


def paragraphs(text: str) -> str:
    """이미 빈 줄로 나뉜 글은 그대로 두고, 한 덩어리면 한두 문장씩 나눈다. 마지막 문장(저장·공유)은 따로 둔다."""
    text = re.sub(r"[ \t]+\n", "\n", text.replace("\r\n", "\n")).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    if "\n" in text:
        return text
    parts = _sentences(text)
    if len(parts) <= PER_PARAGRAPH:
        return text
    groups: list[list[str]] = []
    for s in parts[:-1]:
        if groups and len(groups[-1]) < PER_PARAGRAPH and not _STARTS_WITH_EMOJI.match(s):
            groups[-1].append(s)
        else:
            groups.append([s])
    return "\n\n".join(" ".join(g) for g in [*groups, [parts[-1]]])
