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


def test_body_cards_are_3_to_5():
    # 사용자 결정(2026-12-02) 3~4장 → 사진 카드 설계 승인(2026-12-14)으로 3~5장
    for n in (3, 4, 5):
        validate_post_dict(good(n_cards=n))
    for n in (2, 6):
        with pytest.raises(WriterError, match="카드"):
            validate_post_dict(good(n_cards=n))


def photo_cards(n=3, **over):
    cards = [{"heading": f"채소 {i}", "body": "연구에서 관련이 있었어요.", "key_term": "설포라판",
              "tip": "잘게 썰어 먹기", "photo_prompt": "브로콜리 사진"} for i in range(n)]
    for c in cards:
        c.update(over)
    return cards


def test_validate_accepts_five_cards_with_photo_fields():
    validate_post_dict(good(cards=photo_cards(5), cover_photo_prompt="채소 모음 사진"))


def test_validate_allows_missing_new_fields():
    validate_post_dict(good(n_cards=3))


def test_validate_rejects_long_tip():
    with pytest.raises(WriterError, match="1번 카드 tip"):
        validate_post_dict(good(cards=photo_cards(3, tip="가" * 41)))


def test_generate_post_maps_photo_fields():
    d = good(cards=photo_cards(3, tip=" 잘게 썰기 ", key_term=" 설포라판 "), cover_photo_prompt=" 채소 사진 ")
    post = generate_post(SeqChain(json.dumps(d, ensure_ascii=False)), TOPIC, index=0)
    assert post.cover_photo_prompt == "채소 사진"
    c = post.cards[0]
    assert (c.tip, c.key_term, c.photo_prompt) == ("잘게 썰기", "설포라판", "브로콜리 사진")
    assert post.photos_state == ""


def test_prompt_asks_for_photo_prompts_and_number_title():
    chain = SeqChain(json.dumps(good(), ensure_ascii=False))
    generate_post(chain, TOPIC, index=0)
    p = chain.calls[0][0]
    assert "photo_prompt" in p and "cover_photo_prompt" in p and "숫자" in p
