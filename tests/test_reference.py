import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from cardnews.models import Card, Post
from cardnews.reference import (ReferenceInsight, analyze_reference_image, analyze_reference_text,
                                generate_from_reference, similarity_warnings)
from tests.helpers import make_image

INSIGHT_JSON = json.dumps({
    "topic": "아침 공복 물 한 잔의 효과", "category": "음식·영양제", "hook": "질문으로 시작해 궁금증 유발",
    "structure": "질문 → 이유 3가지 → 실천 팁", "why": "누구나 하는 습관이라 공감과 저장이 많음",
    "source_text": "아침에 물 한 잔, 이것만 알면 하루가 달라집니다"}, ensure_ascii=False)


def post_json():
    return json.dumps({"title": "아침 물 한 잔, 왜 좋을까?",
                       "cards": [{"heading": f"이유 {i}", "body": "몸이 밤새 잃은 수분을 채워줘요"} for i in range(4)],
                       "caption": "오늘 아침부터 해보세요", "hashtags": ["#a", "#b", "#c", "#d", "#e"],
                       "sources": ["국가건강정보포털"]}, ensure_ascii=False)


class Chain:
    def __init__(self, reply):
        self.reply = reply
        self.prompts = []

    def generate(self, prompt, start=0):
        self.prompts.append(prompt)
        return self.reply, "fake"


def test_analyze_reference_parses_cli_json(tmp_path):
    img = make_image(tmp_path / "ref.png")
    calls = []

    def runner(cmd, **kw):
        calls.append((cmd, kw))
        return SimpleNamespace(returncode=0, stdout="```json\n" + INSIGHT_JSON + "\n```", stderr="")
    ins = analyze_reference_image(img, runner=runner, which=lambda n: f"C:/bin/{n}.exe")
    assert ins.topic == "아침 공복 물 한 잔의 효과" and ins.category == "음식·영양제"
    assert ins.source == "ref.png" and "하루가 달라집니다" in ins.source_text
    cmd = calls[0][0]
    assert cmd[cmd.index("--tools") + 1] == "Read"
    assert str(img.resolve()) in calls[0][1]["input"]


def test_analyze_reference_unknown_category_falls_back_to_science(tmp_path):
    img = make_image(tmp_path / "ref.png")
    bad = json.loads(INSIGHT_JSON)
    bad["category"] = "연예"
    runner = lambda cmd, **kw: SimpleNamespace(returncode=0, stdout=json.dumps(bad, ensure_ascii=False), stderr="")
    assert analyze_reference_image(img, runner=runner, which=lambda n: "x").category == "신기한 과학 상식"


def test_analyze_reference_failure_raises_korean_error(tmp_path):
    img = make_image(tmp_path / "ref.png")
    runner = lambda cmd, **kw: SimpleNamespace(returncode=1, stdout="", stderr="auth")
    with pytest.raises(ValueError, match="분석"):
        analyze_reference_image(img, runner=runner, which=lambda n: "x")


def test_analyze_reference_text_uses_chain():
    ins = analyze_reference_text(Chain(INSIGHT_JSON), "캡션 원문입니다", source="@health_daily")
    assert ins.source == "@health_daily" and ins.topic.startswith("아침")


def test_generate_from_reference_prompt_forbids_copying():
    chain = Chain(post_json())
    ins = ReferenceInsight(**json.loads(INSIGHT_JSON), source="ref.png")
    post = generate_from_reference(chain, ins, index=0, fmt="single")
    prompt = chain.prompts[0]
    assert "질문 → 이유 3가지 → 실천 팁" in prompt and "옮기지" in prompt
    assert "하루가 달라집니다" not in prompt  # 원문 문장은 프롬프트에 넣지 않는다
    assert post.format == "single" and post.reference == "ref.png" and post.category == "음식·영양제"


def test_similarity_warns_on_copied_sentence():
    p = Post(id="x", topic="t", category="c", title="아침에 물 한 잔, 이것만 알면 하루가 달라집니다",
             cards=[Card("h", "b")], caption="c")
    w = similarity_warnings(p, "아침에 물 한 잔, 이것만 알면 하루가 달라집니다")
    assert w and "참고 게시물" in w[0]


def test_similarity_quiet_for_original_text():
    p = Post(id="x", topic="t", category="c", title="아침 물 한 잔, 왜 좋을까?",
             cards=[Card("수분 보충", "밤새 잃은 수분을 채워줘요")], caption="오늘부터 해보세요")
    assert similarity_warnings(p, "아침에 물 한 잔, 이것만 알면 하루가 달라집니다") == []


def test_similarity_empty_source_no_warning():
    p = Post(id="x", topic="t", category="c", title="제목", cards=[Card("h", "b")], caption="c")
    assert similarity_warnings(p, "") == []
