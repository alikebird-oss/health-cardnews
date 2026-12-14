from cardnews.models import Card, Post
from cardnews.safety import DISCLAIMER, ai_check, apply_disclaimer, check_post, run_safety


def post(cards=None, caption="건강한 하루 보내세요", title="햇빛과 비타민 D"):
    return Post(id="p", topic="t", category="c", title=title,
                cards=cards or [Card("햇빛 15분", "비타민 D 합성에 도움이 될 수 있어요")], caption=caption)


class Chain:
    def __init__(self, text):
        self.text = text

    def generate(self, prompt, start=0):
        return self.text, "fake"


def test_check_flags_암_예방():
    w = check_post(post(cards=[Card("마늘의 힘", "매일 먹으면 암 예방에 좋아요")]))
    assert any("암" in x for x in w)


def test_check_flags_완치():
    assert check_post(post(title="이것만 먹으면 당뇨 완치"))


def test_check_clean_post_has_no_warnings():
    assert check_post(post()) == []


def test_check_scans_caption_and_cards():
    assert check_post(post(caption="만병통치 음식입니다"))
    assert check_post(post(cards=[Card("기적의 차", "하루 한 잔")]))


def test_apply_disclaimer_is_idempotent():
    p = apply_disclaimer(apply_disclaimer(post()))
    assert p.caption.count(DISCLAIMER) == 1
    assert p.caption.endswith(DISCLAIMER)


def test_ai_check_parses_issue_list():
    assert ai_check(Chain('{"issues": ["\'반드시 낫는다\'는 단정 표현"]}'), post()) == ["AI 점검: '반드시 낫는다'는 단정 표현"]


def test_ai_check_no_issues_returns_empty():
    assert ai_check(Chain('```json\n{"issues": []}\n```'), post()) == []


def test_ai_check_unparseable_reply_returns_manual_review_warning():
    assert ai_check(Chain("문제 없어 보입니다!"), post()) == ["AI 점검 실패: 수동 확인 필요"]


def test_ai_check_engine_failure_returns_manual_review_warning():
    class Broken:
        def generate(self, prompt, start=0):
            from cardnews.engines import AllEnginesFailed
            raise AllEnginesFailed({"a": "x"})
    assert ai_check(Broken(), post()) == ["AI 점검 실패: 수동 확인 필요"]


def test_run_safety_merges_rule_and_ai_warnings():
    p = run_safety(Chain('{"issues": ["근거 부족"]}'), post(caption="기적의 음식"))
    assert any("기적" in w for w in p.warnings)
    assert "AI 점검: 근거 부족" in p.warnings
    assert p.caption.endswith(DISCLAIMER)


def test_check_post_scans_tip_and_photo_prompt():
    p = Post(id="x", topic="t", category="c", title="제목",
             cards=[Card("항목", "근거", tip="이걸로 완치", photo_prompt="기적의 채소")])
    w = check_post(p)
    assert any("완치" in x for x in w) and any("기적" in x for x in w)
