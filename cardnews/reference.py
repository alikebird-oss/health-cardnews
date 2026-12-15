"""인기 게시물 참고 제작.

참고물에서 "주제·첫 문장 방식·구성·반응이 좋았던 이유"만 뽑고, 문장은 우리 말투로 새로 쓴다.
원문 문장은 글 작성 프롬프트에 넣지 않으며, 결과가 원문과 비슷하면 경고한다.
(재업로드·가벼운 편집은 인스타가 비원본으로 보고, 원문은 저작권 대상이기 때문)
"""
from __future__ import annotations

import difflib
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .mark_check import ask_about_image, parse_json_with
from .safety import DISCLAIMER
from .topics import CATEGORIES, Topic
from .writer import generate_post

SIMILAR_RATIO = 0.5
SIMILAR_RUN = 15
_FIELDS = ("topic", "category", "hook", "structure", "why", "source_text")

IMAGE_PROMPT = ("인스타그램 게시물 이미지 {path} 를 열어서 보고 분석해. 이 게시물을 베끼려는 게 아니라, "
                "왜 반응이 좋았는지 배우려는 거야. JSON 하나만 출력해:\n" + "{{" +
                '"topic": "다루는 건강 주제 한 줄", "category": "' + " / ".join(CATEGORIES) + ' 중 하나", '
                '"hook": "첫 문장(훅)의 방식 설명. 원문을 인용하지 말고 방식만", '
                '"structure": "내용 구성 흐름 (예: 질문 → 이유 3가지 → 실천 팁)", '
                '"why": "반응이 좋았을 이유", "source_text": "이미지 안 글자를 그대로 옮겨 적기"' + "}}")
TEXT_PROMPT = IMAGE_PROMPT.replace("인스타그램 게시물 이미지 {path} 를 열어서 보고", "아래 인스타그램 게시물 캡션을 읽고") \
    .replace("이미지 안 글자를 그대로 옮겨 적기", "캡션 원문 그대로") + "\n\n캡션:\n{caption}"


@dataclass
class ReferenceInsight:
    source: str
    topic: str
    category: str
    hook: str
    structure: str
    why: str
    source_text: str = ""


def _to_insight(obj: dict, source: str) -> ReferenceInsight:
    data = {k: str(obj.get(k, "")).strip() for k in _FIELDS}
    if data["category"] not in CATEGORIES:
        data["category"] = CATEGORIES[-1]
    return ReferenceInsight(source=source, **data)


def _valid(obj: dict) -> bool:
    return bool(str(obj.get("topic", "")).strip())


def analyze_reference_image(path: Path, runner=subprocess.run, which=shutil.which) -> ReferenceInsight:
    obj = ask_about_image(path, IMAGE_PROMPT, _valid, runner, which, timeout=240)
    if obj is None:
        raise ValueError("참고 게시물을 분석하지 못했습니다. Claude 로그인을 확인하거나 잠시 후 다시 시도해 주세요.")
    return _to_insight(obj, Path(path).name)


def analyze_reference_text(chain, caption: str, source: str) -> ReferenceInsight:
    text, _ = chain.generate(TEXT_PROMPT.replace("{{", "{").replace("}}", "}").replace("{caption}", caption))
    obj = parse_json_with(text, _valid)
    if obj is None:
        raise ValueError("참고 게시물 캡션을 분석하지 못했습니다.")
    obj.setdefault("source_text", caption)
    if not str(obj.get("source_text", "")).strip():
        obj["source_text"] = caption
    return _to_insight(obj, source)


def generate_from_reference(chain, insight: ReferenceInsight, index: int, fmt: str = "carousel"):
    extra = ("[참고한 인기 게시물에서 배울 점 — 주제·방식·구성만 참고하고, 원문의 문장·표현·순서를 그대로 옮기지 말 것. "
             "우리 계정 말투로 완전히 새로 쓸 것]\n"
             f"- 첫 문장 방식: {insight.hook}\n- 구성 흐름: {insight.structure}\n- 반응이 좋았던 이유: {insight.why}")
    post = generate_post(chain, Topic(insight.topic, insight.category), index, extra=extra)
    post.format = fmt if fmt in ("carousel", "single") else "carousel"
    post.reference = insight.source
    return post


def _norm(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", text or "")


def similarity_warnings(post, source_text: str) -> list[str]:
    src = _norm(source_text)
    if len(src) < 10:
        return []
    ours_parts = [post.title.replace("**", ""), post.caption.replace(DISCLAIMER, ""), *[f"{c.heading}{c.body}" for c in post.cards]]
    ours = _norm("".join(ours_parts))
    warnings = []
    ratio = difflib.SequenceMatcher(None, ours, src, autojunk=False).ratio()
    if ratio >= SIMILAR_RATIO:
        warnings.append(f"참고 게시물과 전체 내용이 {int(ratio * 100)}% 비슷합니다. 표현을 더 바꿔 주세요.")
    for part in ours_parts:
        p = _norm(part)
        m = difflib.SequenceMatcher(None, p, src, autojunk=False).find_longest_match(0, len(p), 0, len(src))
        if m.size >= SIMILAR_RUN:
            warnings.append(f"참고 게시물과 같은 문장이 있습니다: 「{p[m.a:m.a + m.size]}」 직접 바꿔 써 주세요.")
            break
    return warnings


def _meta_path(data_dir: Path, post_id: str) -> Path:
    return Path(data_dir) / "references" / "meta" / f"{post_id}.json"


def save_reference_source(data_dir: Path, post_id: str, source_text: str) -> None:
    """원문은 posts.json·공개 저장소가 아닌 노트북의 data/ 안에만 둔다(유사도 재검사용)."""
    import json
    path = _meta_path(data_dir, post_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"source_text": source_text}, ensure_ascii=False), encoding="utf-8")


def load_reference_source(data_dir: Path, post_id: str) -> str:
    import json
    try:
        return json.loads(_meta_path(data_dir, post_id).read_text(encoding="utf-8")).get("source_text", "")
    except (OSError, ValueError):
        return ""
