import json

import pytest

from cardnews.models import Card, InvalidTransition, Post
from cardnews.store import Store, StoreError


def make_post(pid="p1", status="draft"):
    return Post(
        id=pid, topic="비타민 D와 햇빛", category="음식·영양제", status=status,
        cards=[Card("햇빛 15분", "비타민 D는 피부에서 만들어져요")],
        caption="캡션", hashtags=["#건강"], sources=["출처"],
    )


def test_add_get_roundtrip_keeps_korean_text(tmp_path):
    st = Store(tmp_path / "posts.json")
    st.add(make_post())
    again = Store(tmp_path / "posts.json").get("p1")
    assert again.topic == "비타민 D와 햇빛"
    assert again.cards[0].heading == "햇빛 15분"
    assert "비타민 D" in (tmp_path / "posts.json").read_text(encoding="utf-8")


def test_add_duplicate_id_raises(tmp_path):
    st = Store(tmp_path / "posts.json")
    st.add(make_post())
    with pytest.raises(ValueError):
        st.add(make_post())


def test_list_filters_by_status(tmp_path):
    st = Store(tmp_path / "posts.json")
    st.add(make_post("a"))
    st.add(make_post("b", status="approved"))
    assert [p.id for p in st.list("approved")] == ["b"]
    assert len(st.list()) == 2


def test_transition_draft_to_published_raises_invalid_transition(tmp_path):
    st = Store(tmp_path / "posts.json")
    st.add(make_post())
    with pytest.raises(InvalidTransition):
        st.transition("p1", "published")
    assert st.get("p1").status == "draft"


def test_transition_draft_to_approved_ok(tmp_path):
    st = Store(tmp_path / "posts.json")
    st.add(make_post())
    assert st.transition("p1", "approved").status == "approved"
    assert Store(tmp_path / "posts.json").get("p1").status == "approved"


def test_corrupt_json_file_raises_clear_error_and_does_not_overwrite(tmp_path):
    path = tmp_path / "posts.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(StoreError, match="posts.json"):
        Store(path).list()
    assert path.read_text(encoding="utf-8") == "{not json"


def test_write_is_atomic_no_tmp_left(tmp_path):
    st = Store(tmp_path / "posts.json")
    st.add(make_post())
    assert [p.name for p in tmp_path.iterdir()] == ["posts.json"]
    json.loads((tmp_path / "posts.json").read_text(encoding="utf-8"))


def test_retry_from_failed_increments_attempts(tmp_path):
    st = Store(tmp_path / "posts.json")
    st.add(make_post(status="failed"))
    assert st.transition("p1", "approved").attempts == 1


def test_old_post_dict_loads_with_new_defaults():
    d = {"id": "x", "topic": "t", "category": "c", "cards": [{"heading": "h", "body": "b"}]}
    p = Post.from_dict(d)
    assert p.photos_state == "" and p.is_photo_post is False


def test_photo_fields_round_trip():
    p = Post(id="x", topic="t", category="c", cover_photo_prompt="채소", points=["**브로콜리** 먹기"])
    q = Post.from_dict(p.to_dict())
    assert q.points == ["**브로콜리** 먹기"]
    assert q.is_photo_post is True and "is_photo_post" not in p.to_dict()


def test_from_dict_drops_old_photo_card_fields():
    # 1차안으로 저장된 게시물(카드에 key_term·photo 등)도 열려야 한다
    d = Post(id="x", topic="t", category="c", cards=[Card("항목", "근거")]).to_dict()
    d["cards"][0].update(key_term="설포라판", tip="팁", photo_prompt="p", photo="slot_01.png", photo_source="codex")
    q = Post.from_dict(d)
    assert (q.cards[0].heading, q.cards[0].body) == ("항목", "근거") and q.points == []
