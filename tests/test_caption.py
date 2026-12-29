import json

from cardnews.caption import paragraphs
from cardnews.safety import DISCLAIMER, apply_disclaimer, tidy_caption
from cardnews.sync import export_approved
from tests.test_sync import make_post, settings_for
from tests.test_web import add_post, ctx  # noqa: F401

ONE_BLOCK = ("첫 문장이에요. 둘째 문장이에요. 💧 셋째는 물 이야기예요. 비타민 B2가 1.5배 들었어요. "
             "다섯째 문장이에요 🧠 저장하고 공유해 주세요! 📌")


def test_one_block_becomes_short_paragraphs_without_changing_words():
    out = paragraphs(ONE_BLOCK)
    assert out.split("\n\n") == ["첫 문장이에요. 둘째 문장이에요.", "💧 셋째는 물 이야기예요. 비타민 B2가 1.5배 들었어요.",
                                 "다섯째 문장이에요 🧠", "저장하고 공유해 주세요! 📌"]
    assert "".join(out.split()) == "".join(ONE_BLOCK.split())


def test_text_already_split_or_short_is_kept():
    mine = "내가 나눈 글. 한 줄. 두 줄.\n\n다음 문단."
    assert paragraphs(mine) == mine and paragraphs("짧은 글. 두 문장.") == "짧은 글. 두 문장."
    assert paragraphs("가\r\n\r\n\r\n\r\n나") == "가\n\n나" and paragraphs("") == ""
    assert paragraphs(paragraphs(ONE_BLOCK)) == paragraphs(ONE_BLOCK)


def test_disclaimer_stays_last_and_once(tmp_path):
    post = make_post(tmp_path)
    post.caption = ONE_BLOCK
    first = apply_disclaimer(post).caption
    assert first.endswith("\n\n" + DISCLAIMER) and apply_disclaimer(post).caption == first
    assert tidy_caption(ONE_BLOCK + "\n\n" + DISCLAIMER) == first


def test_old_one_block_caption_is_split_when_sent(tmp_path):
    post = make_post(tmp_path)
    post.caption, post.hashtags = ONE_BLOCK + "\n\n" + DISCLAIMER, ["#건강"]
    data = json.loads(export_approved(post, settings_for(tmp_path / "r")).read_text(encoding="utf-8"))
    assert data["caption"] == paragraphs(ONE_BLOCK) + "\n\n" + DISCLAIMER + "\n\n#건강"


def test_caption_is_visible_on_the_card_and_can_be_saved_alone(ctx):
    deps, c = ctx
    add_post(deps, pid="d", status="draft")
    add_post(deps, pid="done", status="published")
    for pid in ("d", "done"):
        p = deps.store.get(pid)
        p.caption, p.hashtags, p.published_at = ONE_BLOCK, ["#건강"], deps.now().isoformat()
        deps.store.update(p)
    html = c.get("/").get_data(as_text=True)
    assert html.count('class="caption-text"') == 2 and "둘째 문장이에요.\n\n💧" in html
    assert 'form="edit-d"' in html and 'form="edit-done"' not in html  # 올라간 글은 보기만
    title = deps.store.get("d").title
    c.post("/post/d/edit", data={"caption": "새 캡션.\r\n\r\n둘째 문단."})
    p = deps.store.get("d")
    assert p.caption == "새 캡션.\n\n둘째 문단.\n\n" + DISCLAIMER and p.title == title


def test_approved_post_warns_that_saving_cancels_approval(ctx):
    deps, c = ctx
    add_post(deps, pid="a", status="approved")
    assert "저장하면 승인과 예약이 풀려요" in c.get("/").get_data(as_text=True)
