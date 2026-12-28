"""표지 사진 고치기: 사용자의 메모를 반영해 사진 설명(cover_photo_prompt)을 새로 쓴다."""
from __future__ import annotations

from .engines import AllEnginesFailed
from .mark_check import parse_json_with
from .models import Post

MAX_MEMO = 300
MAX_REWRITTEN = 400

MEMO_PROMPT = """너는 건강 정보 인스타그램의 표지 사진 담당이야. 지금 사진이 마음에 들지 않아 사용자가 메모를 남겼어.
메모대로 사진 설명을 다시 써 줘(한국어 한두 문장, 250자 이하).
- 메모가 지금 설명과 다르면 메모를 따르고, 어긋나는 장소·물건·동작은 빼.
- 메모에 없는 부분은 지금 설명을 유지해. 제목의 상황이 사진만 봐도 바로 떠올라야 해.
- 사람이 나오면 누가, 어디서, 무엇을, 어떤 표정으로 하는지 눈에 보이게 써. 목욕처럼 옷을 벗는 상황은 가운이나 수건을 단정히 두른 어른으로 써.
- 유명인, 의사·환자 후기처럼 보이는 장면, 치료 전후 비교, 노출, 상처·피, 글자·로고는 넣지 마.
JSON 하나만 출력해: {{"cover_photo_prompt": "..."}}

[제목]
{title}

[지금 사진 설명]
{prompt}

[사용자 메모]
{memo}
"""


def _valid(obj) -> bool:
    text = obj.get("cover_photo_prompt") if isinstance(obj, dict) else None
    return isinstance(text, str) and 0 < len(text.strip()) <= MAX_REWRITTEN


def rewrite_photo_prompt(chain, post: Post, memo: str) -> str:
    """메모를 반영한 사진 설명. AI가 제대로 답하지 못하면 지금 설명 뒤에 메모를 붙인다."""
    if chain is not None:
        try:
            text, _ = chain.generate(MEMO_PROMPT.format(title=post.title.replace("**", ""),
                                                        prompt=post.cover_photo_prompt, memo=memo))
        except AllEnginesFailed:
            text = ""
        obj = parse_json_with(text, _valid)
        if obj:
            return obj["cover_photo_prompt"].strip()
    return f"{post.cover_photo_prompt} 단, 다음 요청을 가장 먼저 지켜 줘: {memo}"
