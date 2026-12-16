import json

from cardnews.autofix import fix_post
from cardnews.models import Card, Post
from cardnews.safety import MANUAL_REVIEW


class Chain:
    """점검 답을 차례로 돌려주고, 고치기 요청에는 고친 글을 준다."""

    def __init__(self, checks, fixed):
        self.checks, self.fixed, self.prompts = list(checks), fixed, []

    def generate(self, prompt, start=0):
        self.prompts.append(prompt)
        if '"issues"' in prompt:
            return json.dumps({"issues": self.checks.pop(0)}, ensure_ascii=False), "fake"
        return json.dumps(self.fixed, ensure_ascii=False), "fake"


def photo_post():
    return Post(id="p1", topic="영양제", category="음식·영양제", title="공복이 나은 영양제는?",
                points=["**철분**은 공복 흡수가 좋아요", "**아연**·마그네슘은 메스꺼울 수 있어요", "라벨을 확인"],
                cover_photo_prompt="water", caption="캡션", hashtags=["#a"] * 5,
                warnings=["AI 점검: 제목과 내용이 어긋남", "AI 점검: 마그네슘 부작용 표현"])


def test_fix_post_rewrites_and_rechecks_until_clean():
    post = photo_post()
    fixed = {"title": "식후 vs 공복, **영양제** 먹는 때", "caption": "고친 캡션",
             "points": ["**철분**은 공복 흡수가 좋아요", "마그네슘은 설사 등 속 불편감", "라벨을 확인"]}
    chain = Chain(checks=[[]], fixed=fixed)
    ok, rounds = fix_post(chain, post)
    assert ok and rounds == 1 and post.warnings == []
    assert post.title == fixed["title"] and post.points == fixed["points"]
    assert post.caption.startswith("고친 캡션") and "※" in post.caption  # 안전 문구는 다시 붙는다
    ask = chain.prompts[0]
    assert "제목과 내용이 어긋남" in ask and "마그네슘 부작용 표현" in ask and "공복이 나은 영양제는?" in ask


def test_fix_post_tries_twice_then_reports_remaining():
    post = photo_post()
    fixed = {"title": "새 제목", "caption": "c", "points": ["가", "나", "다"]}
    chain = Chain(checks=[["아직 문제"], ["또 문제"]], fixed=fixed)
    ok, rounds = fix_post(chain, post)
    assert not ok and rounds == 2 and post.warnings == ["AI 점검: 또 문제"]


def test_fix_post_ignores_bad_answer_shapes():
    post = photo_post()
    before = list(post.points)
    chain = Chain(checks=[[]], fixed={"title": "", "caption": "c", "points": ["하나뿐"]})
    fix_post(chain, post)
    assert post.title == "공복이 나은 영양제는?" and post.points == before  # 빈 제목·개수 틀린 문장은 쓰지 않는다


def test_fix_post_card_posts_and_nothing_to_fix():
    post = Post(id="p2", topic="낮잠", category="수면·스트레스·멘탈", title="낮잠 몇 분?",
                cards=[Card("h1", "b1"), Card("h2", "b2")], caption="c", hashtags=["#a"] * 5,
                warnings=["AI 점검: 과장"])
    chain = Chain(checks=[[]], fixed={"title": "낮잠 20분", "caption": "c2",
                                      "cards": [{"heading": "H1", "body": "B1"}, {"heading": "H2", "body": "B2"}]})
    ok, _ = fix_post(chain, post)
    assert ok and [c.heading for c in post.cards] == ["H1", "H2"]
    clean = Post(id="p3", topic="t", category="음식·영양제", title="t", caption="c", warnings=[MANUAL_REVIEW])
    chain2 = Chain(checks=[[]], fixed={})
    ok2, rounds2 = fix_post(chain2, clean)  # 고칠 내용이 없으면 다시 점검만 한다
    assert ok2 and rounds2 == 0 and not any("고쳐" in p for p in chain2.prompts)
