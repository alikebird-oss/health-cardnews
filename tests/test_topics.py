from pathlib import Path

import yaml

from cardnews.topics import CATEGORIES, Topic, TopicBank

SEED = Path(__file__).resolve().parent.parent / "cardnews" / "seed_topics.yaml"


def small_bank(tmp_path, per_cat=3):
    seed = tmp_path / "seed.yaml"
    seed.write_text(yaml.safe_dump(
        {c: [f"{c} 주제 {chr(0xAC00 + i * 600)}{i}" for i in range(per_cat)] for c in CATEGORIES},
        allow_unicode=True), encoding="utf-8")
    return TopicBank(tmp_path / "topics.json", seed)


class FakeChain:
    def __init__(self, text):
        self.text = text
        self.prompts = []

    def generate(self, prompt, start=0):
        self.prompts.append(prompt)
        return self.text, "fake"


def test_next_topics_five_picks_cover_all_categories(tmp_path):
    picks = small_bank(tmp_path).next_topics(5, recent_categories=[])
    assert sorted(t.category for t in picks) == sorted(CATEGORIES)
    assert all(isinstance(t, Topic) for t in picks)


def test_used_topic_not_returned_again(tmp_path):
    bank = small_bank(tmp_path, per_cat=2)
    first = bank.next_topics(5, [])
    for t in first:
        bank.mark_used(t.text)
    second = TopicBank(tmp_path / "topics.json", tmp_path / "seed.yaml").next_topics(5, [])
    assert not {t.text for t in first} & {t.text for t in second}


def test_is_duplicate_true_for_near_identical_korean_titles(tmp_path):
    bank = small_bank(tmp_path)
    bank.add_topics(CATEGORIES[0], ["아침 공복 물 한 잔의 효과"])
    assert bank.is_duplicate("아침 공복에 물 한잔의 효과!")
    assert not bank.is_duplicate("잠들기 전 스마트폰이 수면에 미치는 영향")


def test_add_topics_skips_duplicates_and_returns_count(tmp_path):
    bank = small_bank(tmp_path)
    n = bank.add_topics(CATEGORIES[1], ["하루 만 보 걷기의 진실", "하루 만보 걷기의 진실", "계단 오르기 효과"])
    assert n == 2


def test_recent_categories_deprioritized(tmp_path):
    picks = small_bank(tmp_path).next_topics(2, recent_categories=CATEGORIES[:3])
    assert {t.category for t in picks} == set(CATEGORIES[3:])


def test_suggest_strips_bullets_and_numbers_and_drops_duplicates(tmp_path):
    bank = small_bank(tmp_path)
    bank.add_topics(CATEGORIES[2], ["낮잠 20분의 과학"])
    chain = FakeChain("1. 낮잠 20분의 과학\n- 따뜻한 우유와 수면\n2) 블루라이트와 멜라토닌\n\n* 따뜻한 우유와 수면")
    got = bank.suggest(chain, CATEGORIES[2], 3)
    assert got == ["따뜻한 우유와 수면", "블루라이트와 멜라토닌"]
    assert CATEGORIES[2] in chain.prompts[0]


def test_seed_has_at_least_10_topics_per_category():
    data = yaml.safe_load(SEED.read_text(encoding="utf-8"))
    assert set(data) == set(CATEGORIES)
    assert all(len(v) >= 10 for v in data.values())
