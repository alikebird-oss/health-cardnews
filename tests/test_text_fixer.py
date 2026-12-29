import json
import threading

from tests.test_web import add_photo_post, add_post, ctx  # noqa: F401


class GateChain:
    """gate가 열릴 때까지 고치기를 멈춰 두는 가짜 AI."""

    def __init__(self):
        self.gate, self.entered, self.fixes = threading.Event(), threading.Event(), 0

    def generate(self, prompt, start=0):
        if '"issues"' in prompt:
            return '{"issues": []}', "fake"
        self.fixes += 1
        self.entered.set()
        assert self.gate.wait(10)
        return json.dumps({"title": "고친 제목", "caption": "고친 캡션"}), "fake"


def ready(ctx, **posts):
    deps, c = ctx
    chain = GateChain()
    deps.chain_factory = lambda: chain
    for pid, warnings in posts.items():
        add_post(deps, pid=pid, warnings=warnings)
    return deps, c, chain, c.application.config["TEXT_FIXER"]


def test_one_button_fixes_every_draft_with_text_warnings(ctx):
    deps, c, chain, fixer = ready(ctx, a=["AI 점검: 과장"], b=["AI 점검: 단정"], ok=[], pic=["사진 검사: 손"])
    add_post(deps, pid="sent", status="approved", warnings=["AI 점검: 확인함"])
    html = c.get("/").get_data(as_text=True)
    assert 'action="/posts/autofix"' in html and "(2개 글)" in html
    r = c.post("/posts/autofix", follow_redirects=True)  # AI를 기다리지 않고 바로 화면이 나온다
    page = r.get_data(as_text=True)
    assert "글 2개의 경고를" in page and 'data-wait="fix-a"' in page and "앞에 1개" in page
    assert 'action="/posts/autofix"' not in page and 'data-wait="fix-ok"' not in page
    left = c.get("/waiting").get_json()
    assert set(left) == {"fix-a", "fix-b"}
    chain.gate.set()
    fixer.join()
    assert c.get("/waiting").get_json() == {}
    for pid in ("a", "b"):
        assert deps.store.get(pid).title == "고친 제목" and deps.store.get(pid).warnings == []
    assert deps.store.get("pic").warnings == ["사진 검사: 손"] and deps.store.get("sent").title != "고친 제목"
    assert c.get("/").get_data(as_text=True).count("경고를 모두 고쳤습니다") == 2


def test_can_press_another_post_while_one_is_being_fixed(ctx):
    deps, c, chain, fixer = ready(ctx, a=["가"], b=["나"])
    c.post("/post/a/autofix")
    assert chain.entered.wait(10)
    c.post("/post/b/autofix")
    c.post("/post/b/autofix")  # 두 번 눌러도 한 번만
    assert fixer.order() == ["a", "b"]
    chain.gate.set()
    fixer.join()
    assert chain.fixes == 2 and deps.store.get("b").warnings == []


def test_user_change_made_meanwhile_wins(ctx):
    deps, c, chain, fixer = ready(ctx, a=["가"])
    c.post("/post/a/autofix")
    assert chain.entered.wait(10)
    p = deps.store.get("a")
    p.title = "사용자가 바꾼 제목"
    deps.store.update(p)
    chain.gate.set()
    fixer.join()
    assert deps.store.get("a").title == "사용자가 바꾼 제목" and deps.store.get("a").warnings == ["가"]
    assert "그사이 글이 바뀌어서" in c.get("/").get_data(as_text=True)


def test_no_approval_while_fixing_and_rejected_post_stays_rejected(ctx):
    deps, c, chain, fixer = ready(ctx, a=["가"])
    c.post("/post/a/autofix")
    assert chain.entered.wait(10)
    c.post("/post/a/approve", data={"confirm_warnings": "1"})
    assert deps.store.get("a").status == "draft"
    deps.store.transition("a", "rejected")
    chain.gate.set()
    fixer.join()
    assert deps.store.get("a").status == "rejected" and deps.store.get("a").title != "고친 제목"


def test_photo_finished_meanwhile_is_kept(ctx):
    deps, c, chain, fixer = ready(ctx)
    p = add_photo_post(deps, pid="a", state="running")
    p.warnings = ["AI 점검: 가"]
    deps.store.update(p)
    c.post("/post/a/autofix")
    assert chain.entered.wait(10)
    p = deps.store.get("a")
    p.photos_state, p.cover_photo, p.warnings = "done", "new.png", [*p.warnings, "사진 검사: 손"]
    deps.store.update(p)
    chain.gate.set()
    fixer.join()
    p = deps.store.get("a")
    assert (p.title, p.photos_state, p.cover_photo) == ("고친 제목", "done", "new.png")
    assert p.warnings == ["사진 검사: 손"]
