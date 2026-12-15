import json

import pytest

from cardnews.topics import Topic
from cardnews.writer import (STYLES, WriterError, generate_post, parse_post_json,
                             validate_post_dict)


def good(n_cards=4, **over):
    d = {
        "title": "햇빛과 비타민 D",
        "cards": [{"heading": f"포인트 {i}", "body": "짧고 정확한 설명입니다."} for i in range(n_cards)],
        "caption": "오늘의 건강 상식",
        "hashtags": ["#건강", "#비타민D", "#건강정보", "#카드뉴스", "#생활습관"],
        "sources": ["질병관리청 국가건강정보포털"],
    }
    d.update(over)
    return d


class SeqChain:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def generate(self, prompt, start=0):
        self.calls.append((prompt, start))
        return self.responses.pop(0), "fake"


TOPIC = Topic("비타민 D, 햇빛만으로 충분할까", "음식·영양제")


def test_parse_plain_json():
    assert parse_post_json(json.dumps(good(), ensure_ascii=False))["title"] == "햇빛과 비타민 D"


def test_parse_json_in_code_fence():
    text = "```json\n" + json.dumps(good(), ensure_ascii=False) + "\n```"
    assert parse_post_json(text)["cards"][0]["heading"] == "포인트 0"


def test_parse_json_with_surrounding_prose():
    text = "네, 작성했습니다!\n" + json.dumps(good(), ensure_ascii=False) + "\n도움이 되길 바랍니다 {웃음}"
    assert parse_post_json(text)["title"] == "햇빛과 비타민 D"


def test_parse_empty_raises_writer_error():
    with pytest.raises(WriterError):
        parse_post_json("죄송하지만 작성할 수 없습니다.")


def test_validate_rejects_7_cards():
    with pytest.raises(WriterError, match="카드"):
        validate_post_dict(good(n_cards=7))


def test_validate_rejects_heading_over_20_chars():
    d = good()
    d["cards"][0]["heading"] = "가" * 21
    with pytest.raises(WriterError, match="20"):
        validate_post_dict(d)


def test_validate_rejects_hashtag_without_hash():
    with pytest.raises(WriterError):
        validate_post_dict(good(hashtags=["건강"] * 5))


def test_generate_retries_once_with_error_in_prompt_then_succeeds():
    chain = SeqChain(json.dumps(good(n_cards=7), ensure_ascii=False), json.dumps(good(), ensure_ascii=False))
    post = generate_post(chain, TOPIC, index=0)
    assert len(chain.calls) == 2
    assert "카드" in chain.calls[1][0] and "이전 응답" in chain.calls[1][0]
    assert len(post.cards) == 4


def test_generate_raises_after_second_invalid_response():
    chain = SeqChain("엉망", "또 엉망")
    with pytest.raises(WriterError):
        generate_post(chain, TOPIC, index=0)


def test_style_rotates_by_index():
    for i in (0, 1, 5):
        chain = SeqChain(json.dumps(good(), ensure_ascii=False))
        generate_post(chain, TOPIC, index=i)
        assert STYLES[i % len(STYLES)] in chain.calls[0][0]
        assert chain.calls[0][1] == i


def test_generated_post_is_draft_with_engine_name_and_fields():
    post = generate_post(SeqChain(json.dumps(good(), ensure_ascii=False)), TOPIC, index=0)
    assert post.status == "draft"
    assert post.engine == "fake"
    assert post.topic == TOPIC.text and post.category == TOPIC.category
    assert post.title == "햇빛과 비타민 D"
    assert post.hashtags[0] == "#건강"
    assert post.id


def test_validate_rejects_string_cards_with_writer_error():
    # 리뷰 #4: 카드가 문자열 목록이면 AttributeError가 아니라 WriterError
    with pytest.raises(WriterError):
        validate_post_dict(good(cards=["첫 카드", "둘째", "셋째", "넷째"]))


def test_prompt_forbids_emoji_in_card_text():
    chain = SeqChain(json.dumps(good(), ensure_ascii=False))
    generate_post(chain, TOPIC, index=0)
    assert "이모지" in chain.calls[0][0]


def test_old_card_format_still_valid_3_to_5():
    # 옛 형식(cards)은 그대로 통과 — 사진형 아님
    for n in (3, 4, 5):
        validate_post_dict(good(n_cards=n))
    for n in (2, 6):
        with pytest.raises(WriterError, match="카드"):
            validate_post_dict(good(n_cards=n))


POINTS = ["낮잠은 **20분** 이내가 좋아요", "**오후 3시** 전에 자요", "깨면 **햇빛**을 보세요"]


def new(points=POINTS, **over):
    d = good(points=list(points), cover_photo_prompt="창가 소파와 시계 사진")
    del d["cards"]
    d.update(over)
    return d


def test_validate_points_3_to_6():
    for n in (3, 6):
        validate_post_dict(new([f"문장 **{i}**" for i in range(n)]))
    for n in (2, 7):
        with pytest.raises(WriterError, match="points"):
            validate_post_dict(new([f"문장 {i}" for i in range(n)]))


def test_validate_rejects_long_point():
    validate_post_dict(new(["가" * 40 + "**", "나", "다"]))  # 굵게 표시는 길이에 안 셈
    with pytest.raises(WriterError, match="1번 문장"):
        validate_post_dict(new(["가" * 41, "나", "다"]))


def test_validate_rejects_non_string_point():
    with pytest.raises(WriterError):
        validate_post_dict(new(["가", 3, "다"]))


def test_validate_needs_points_or_cards():
    d = new()
    del d["points"]
    with pytest.raises(WriterError):
        validate_post_dict(d)


def test_parse_accepts_points_json():
    assert parse_post_json(json.dumps(new(), ensure_ascii=False))["points"] == POINTS


def test_generate_post_maps_points_and_cover_prompt():
    d = new([" 낮잠은 **20분** ", "둘", "셋"], cover_photo_prompt=" 소파 사진 ")
    post = generate_post(SeqChain(json.dumps(d, ensure_ascii=False)), TOPIC, index=0)
    assert post.points == ["낮잠은 **20분**", "둘", "셋"]
    assert post.cards == [] and post.cover_photo_prompt == "소파 사진"
    assert post.is_photo_post and post.photos_state == ""


def test_strip_bold():
    from cardnews.models import strip_bold
    assert strip_bold("낮잠은 **20분** 이내") == "낮잠은 20분 이내"


def test_prompt_asks_for_points_cover_photo_and_number_title():
    chain = SeqChain(json.dumps(new(), ensure_ascii=False))
    generate_post(chain, TOPIC, index=0)
    p = chain.calls[0][0]
    assert "points" in p and "cover_photo_prompt" in p and "숫자" in p and "**" in p
    assert "key_term" not in p and '"photo_prompt"' not in p


TITLES = ["집에서 잰 혈압, 사실 틀렸을 수 있어요", "혈압 재기 전 5분이 숫자를 바꿔요", "아침 혈압이 높게 나오는 진짜 이유"]


def test_validate_title_candidates():
    validate_post_dict(new(title=TITLES[0], title_candidates=TITLES))
    validate_post_dict(new())  # 후보가 없어도 통과
    for bad in (["가" * 31, "나", "다"], "문자열", [1, 2, 3], TITLES + ["넷째"]):
        with pytest.raises(WriterError, match="title_candidates"):
            validate_post_dict(new(title_candidates=bad))


def test_generate_post_keeps_other_candidates_as_options():
    d = new(title=TITLES[1], title_candidates=[f" {t} " for t in TITLES])
    post = generate_post(SeqChain(json.dumps(d, ensure_ascii=False)), TOPIC, index=0)
    assert post.title == TITLES[1] and post.title_options == [TITLES[0], TITLES[2]]


def test_prompt_has_scroll_stopping_title_rules():
    chain = SeqChain(json.dumps(new(), ensure_ascii=False))
    generate_post(chain, TOPIC, index=0)
    p = chain.calls[0][0]
    assert "title_candidates" in p and "스크롤" in p and "다음 장" in p
    assert "충격" in p  # 낚시성 표현 금지 예시
    assert "한 번에 이해" in p and "달라요" in p  # 궁금증은 남겨도 뜻은 분명하게


def test_title_highlight_marks_do_not_count_toward_length():
    t = "가" * 26 + "**나나나나**"  # 표시 빼면 30자
    validate_post_dict(new(title=t, title_candidates=[t]))
    with pytest.raises(WriterError):
        validate_post_dict(new(title="가" * 27 + "**나나나나**"))


def test_prompt_asks_to_mark_title_highlight():
    chain = SeqChain(json.dumps(new(), ensure_ascii=False))
    generate_post(chain, TOPIC, index=0)
    assert "노란색" in chain.calls[0][0]
