"""표지 사진 고치기: 사용자가 적은 메모대로 사진 설명을 고쳐서 다시 그린다."""
import json

from cardnews.engines import AllEnginesFailed
from cardnews.photo_memo import rewrite_photo_prompt
from tests.test_web import FakeWorker, add_photo_post, ctx  # noqa: F401  (fixture)


class Chain:
    def __init__(self, reply=None):
        self.reply, self.prompts = reply, []

    def generate(self, prompt, start=0):
        self.prompts.append(prompt)
        if self.reply is None:
            raise AllEnginesFailed({})
        return self.reply, "fake"


def ready(ctx, reply):
    deps, c = ctx
    deps.photo_worker, chain = FakeWorker(), Chain(reply)
    deps.chain_factory = lambda: chain
    add_photo_post(deps)
    p = deps.store.get("p1")
    p.cover_photo_prompt = "세면대 앞에서 손을 보는 여성"
    deps.store.update(p)
    return deps, c, chain


def test_memo_rewrites_the_photo_description_and_redraws(ctx):
    deps, c, chain = ready(ctx, '```json\n{"cover_photo_prompt": "욕조에서 막 나온 여성"}\n```')
    assert "사진 고치기" in c.get("/").get_data(as_text=True)
    c.post("/post/p1/photo/1", data={"memo": "목욕하고 나온 모습으로"})
    p = deps.store.get("p1")
    assert p.cover_photo_prompt == "욕조에서 막 나온 여성" and p.photos_state == "pending"
    assert deps.photo_worker.queued == ["p1"]
    assert "목욕하고 나온 모습으로" in chain.prompts[0] and "세면대 앞에서 손을 보는 여성" in chain.prompts[0]


def test_memo_is_still_used_when_ai_does_not_answer_properly(ctx):
    deps, c, _ = ready(ctx, None)
    c.post("/post/p1/photo/1", data={"memo": "목욕하고 나온 모습으로"})
    p = deps.store.get("p1")
    assert "세면대 앞에서 손을 보는 여성" in p.cover_photo_prompt and "목욕하고 나온 모습으로" in p.cover_photo_prompt
    for bad in ("그림", '{"cover_photo_prompt": ""}', json.dumps({"cover_photo_prompt": "가" * 900})):
        assert "메모" in rewrite_photo_prompt(Chain(bad), p, "메모")


def test_empty_memo_changes_nothing(ctx):
    deps, c, _ = ready(ctx, "{}")
    r = c.post("/post/p1/photo/1", data={"memo": "  "})
    assert r.status_code == 400 and "적어 주세요" in r.get_data(as_text=True)
    assert deps.photo_worker.queued == [] and deps.store.get("p1").cover_photo_prompt == "세면대 앞에서 손을 보는 여성"


def test_redraw_without_memo_keeps_the_description(ctx):
    deps, c, chain = ready(ctx, "{}")
    c.post("/post/p1/photo/1")
    assert deps.store.get("p1").cover_photo_prompt == "세면대 앞에서 손을 보는 여성" and not chain.prompts


def test_page_knows_which_photos_are_still_being_made(ctx):
    """화면이 이 목록을 보고, 다 된 사진을 새로고침 없이 바꿔 끼운다."""
    deps, c = ctx
    deps.photo_worker = FakeWorker()
    add_photo_post(deps, pid="a", state="pending")
    add_photo_post(deps, pid="b", state="running")
    add_photo_post(deps, pid="c", state="done")
    html = c.get("/").get_data(as_text=True)
    assert 'data-wait="photo-a"' in html and 'data-wait="photo-b"' in html and 'data-wait="photo-c"' not in html
    assert 'id="photo-c"' in html and 'data-wait="trends"' not in html
    assert sorted(c.get("/waiting").get_json()) == ["photo-a", "photo-b"]
    p = deps.store.get("a")
    p.photos_state = "done"
    deps.store.update(p)
    assert list(c.get("/waiting").get_json()) == ["photo-b"]


def test_saving_works_while_the_screen_keeps_reading(tmp_path):
    """Windows에서는 누가 읽는 중인 파일을 바꿔 끼울 수 없다. 화면이 자주 읽어도 사진 작업의 저장이 멈추면 안 된다."""
    import threading

    from cardnews.models import Post
    from cardnews.store import Store
    store = Store(tmp_path / "posts.json")
    store.add(Post(id="p", topic="t", category="c", caption="가" * 200_000))
    stop, errors = threading.Event(), []

    def read():
        while not stop.is_set():
            try:
                store.list()
            except Exception as e:
                errors.append(e)
    threads = [threading.Thread(target=read) for _ in range(3)]
    [t.start() for t in threads]
    try:
        for i in range(60):
            p = store.get("p")
            p.title = str(i)
            store.update(p)
    finally:
        stop.set()
        [t.join() for t in threads]
    assert store.get("p").title == "59" and not errors


def test_saving_waits_for_another_program_reading_the_file(tmp_path):
    import threading

    from cardnews.models import Post
    from cardnews.store import Store
    store = Store(tmp_path / "posts.json")
    store.add(Post(id="p", topic="t", category="c"))
    f = open(store.path, encoding="utf-8")  # 백신이나 다른 프로그램이 잠깐 열어 둔 상황
    threading.Timer(0.4, f.close).start()
    p = store.get("p")
    p.title = "새 제목"
    store.update(p)
    assert store.get("p").title == "새 제목"
