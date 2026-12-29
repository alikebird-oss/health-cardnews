import subprocess
from pathlib import Path

from cardnews.autofix import fix_post
from cardnews.imagegen import is_photo_warning
from cardnews.models import Post
from cardnews.photo_check import UNCHECKED, check_cover
from cardnews.web.photo_worker import merge_photo_fields
from tests.helpers import make_image
from tests.test_imagegen import FakeRunner
from tests.test_photo_worker import setup
from tests.test_web import add_photo_post, ctx  # noqa: F401


class Checker:
    def __init__(self, *answers):
        self.answers, self.cards = list(answers), []

    def __call__(self, photo, card, post):
        assert Path(photo).exists() and Path(card).exists()
        self.cards.append(card)
        return self.answers.pop(0)


class Shades(FakeRunner):
    """부를 때마다 밝기가 다른 그림을 저장해 어느 사진이 남았는지 알 수 있다."""

    def __call__(self, cmd, input=None, cwd=None, **kw):
        res = super().__call__(cmd, input=input, cwd=cwd, **kw)
        make_image(Path(cwd) / "slot_00.png", size=(800, 1000 + len(self.calls)))
        return res


def run(tmp_path, *answers, runner=None):
    r = runner or Shades()
    s, st, w = setup(tmp_path, runner=r)
    w.check = Checker(*answers)
    w.process("p1")
    from PIL import Image
    with Image.open(s.data_dir / "photos" / "p1" / "slot_00.png") as im:
        kept = im.size[1] - 1000
    return st.get("p1"), r, w, kept


def test_good_photo_is_checked_once(tmp_path):
    p, r, w, kept = run(tmp_path, [])
    assert p.warnings == [] and len(r.calls) == 1 and p.photos_state == "done"
    assert not Path(w.check.cards[0]).exists()  # 검사용 임시 카드는 지운다


def test_bad_photo_is_redrawn_once_with_the_reason(tmp_path):
    p, r, w, kept = run(tmp_path, ["손가락이 여섯 개예요"], [])
    assert len(r.calls) == 2 and "손가락이 여섯 개예요" in r.calls[1][1]
    assert p.warnings == [] and kept == 2
    assert p.cover_photo_prompt == "채소"  # 사진 설명은 그대로


def test_still_bad_after_redraw_warns_and_stops(tmp_path):
    p, r, w, kept = run(tmp_path, ["다리가 없어요"], ["머리가 잘렸어요"])
    assert len(r.calls) == 2 and p.warnings == ["사진 검사: 머리가 잘렸어요"] and kept == 2


def test_worse_or_unchecked_redraw_keeps_the_first_photo(tmp_path):
    p, _, _, kept = run(tmp_path / "a", ["가"], ["나", "다"])
    assert p.warnings == ["사진 검사: 가"] and kept == 1
    p, _, _, kept = run(tmp_path / "b", ["가"], None)
    assert p.warnings == ["사진 검사: 가"] and kept == 1


def test_warns_when_ai_cannot_check(tmp_path):
    p, r, _, _ = run(tmp_path, None)
    assert p.warnings == [UNCHECKED] and len(r.calls) == 1


def test_no_redraw_over_daily_limit(tmp_path):
    r = Shades()
    s, st, w = setup(tmp_path, runner=r)
    w.usage.limit, w.check = 1, Checker(["가"])
    w.process("p1")
    assert len(r.calls) == 1 and st.get("p1").warnings == ["사진 검사: 가"]


def test_fallback_photo_is_not_checked(tmp_path):
    s, st, w = setup(tmp_path, exe=None)
    w.check = Checker()
    w.process("p1")
    assert w.check.cards == []


def test_check_cover_asks_with_title_and_description(tmp_path):
    card = tmp_path / "c.jpg"
    make_image(card, size=(100, 125))
    seen = []

    def runner(cmd, input=None, **kw):
        seen.append(input)
        return subprocess.CompletedProcess(cmd, 0, '{"problems": [" 손이 이상해요 ", ""]}', "")
    post = Post(id="p", topic="t", category="c", title="**목욕** {뒤} 손가락", cover_photo_prompt="욕조 옆 여성")
    assert check_cover(card, card, post, runner=runner, which=lambda n: n) == ["손이 이상해요"]
    assert "목욕 {뒤} 손가락" in seen[0] and "욕조 옆 여성" in seen[0] and "cover.png" in seen[0]
    assert '{"problems": ["..."]}' in seen[0]
    bad = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "모르겠어요", "")
    assert check_cover(card, card, post, runner=bad, which=lambda n: n) is None


def test_text_edit_keeps_photo_warning_and_autofix_leaves_it_alone():
    stored = Post(id="p", topic="t", category="c", warnings=["사진 검사: 가", "글 경고"])
    edited = Post(id="p", topic="t", category="c", warnings=["새 글 경고"])
    merge_photo_fields(edited, stored)
    assert edited.warnings == ["새 글 경고", "사진 검사: 가"]
    assert is_photo_warning("사진 검사: 가") and not is_photo_warning("글 경고")

    class Chain:
        prompts = []

        def generate(self, prompt, start=0):
            self.prompts.append(prompt)
            return '{"warnings": []}', "claude"
    fix_post(Chain(), Post(id="p", topic="t", category="c", title="제목", warnings=["사진 검사: 가"]))
    assert not any("사진 검사: 가" in p for p in Chain.prompts)


def test_screen_shows_photo_warning_without_text_autofix_button(ctx):
    deps, c = ctx
    p = add_photo_post(deps, pid="p9")
    p.warnings = ["사진 검사: 다리가 없어요"]
    deps.store.update(p)
    html = c.get("/").get_data(as_text=True)
    assert "사진 검사: 다리가 없어요" in html and "바꿀 점을 적거나" in html
    assert "경고 자동으로 고치기" not in html and "confirm_warnings" in html
    p.warnings.append("글 경고")
    deps.store.update(p)
    assert "경고 자동으로 고치기" in c.get("/").get_data(as_text=True)


def test_screen_tells_which_photos_are_waiting_their_turn(ctx):
    """사진은 한 장씩 만든다. 기다리는 글이 '만드는 중'으로 보이면 고장으로 오해한다."""
    deps, c = ctx

    class Worker:
        def order(self):
            return ["w2", "w1"]

        def progress(self, pid):
            return None
    deps.photo_worker = Worker()
    for pid, state in (("w1", "pending"), ("w2", "pending"), ("now", "running"), ("ok", "done")):
        add_photo_post(deps, pid=pid, state=state)
    left = c.get("/waiting").get_json()
    assert set(left) == {"photo-now", "photo-w1", "photo-w2"}
    assert "만들고 검사하는 중" in left["photo-now"]
    assert "앞에 1개" in left["photo-w2"] and "앞에 2개" in left["photo-w1"]
    html = c.get("/").get_data(as_text=True)
    assert left["photo-w1"] in html and left["photo-now"] in html


def test_autofix_button_sits_right_below_the_warnings(ctx):
    deps, c = ctx
    p = add_photo_post(deps, pid="p9")
    p.warnings = ["AI 점검: 단정적이에요"]
    deps.store.update(p)
    html = c.get("/").get_data(as_text=True)
    warn = html[html.index('id="warn-p9"'):html.index('id="photo-p9"')]
    assert 'action="/post/p9/autofix"' in warn and "경고 자동으로 고치기" in warn
