from datetime import date

from cardnews.config import Settings
from cardnews.models import Card, Post
from cardnews.store import Store
from cardnews.web.photo_worker import PhotoWorker, merge_photo_fields
from tests.test_imagegen import FakeRunner, pool

TODAY = date(2026, 12, 14)


def setup(tmp_path, runner=None, exe="codex", n=2):
    s = Settings(data_dir=tmp_path / "data")
    st = Store(s.data_dir / "posts.json")
    p = Post(id="p1", topic="t", category="c", title="채소 2가지", cover_photo_prompt="채소",
             photos_state="pending", caption="캡션",
             cards=[Card(f"채소{i}", "근거", tip="팁", photo_prompt=f"채소{i}") for i in range(n)])
    st.add(p)
    w = PhotoWorker(st, s, pool(tmp_path), lambda: TODAY, runner=runner or FakeRunner(), exe_fn=lambda: exe)
    return s, st, w


def test_process_fills_all_slots_and_renders(tmp_path):
    s, st, w = setup(tmp_path)
    w.process("p1", None)
    p = st.get("p1")
    assert p.photos_state == "done"
    assert p.cover_photo_source == "codex" and all(c.photo_source == "codex" for c in p.cards)
    assert len(p.image_files) == 4 and p.warnings == []
    assert w.progress("p1") is None


def test_process_without_codex_uses_fallback_and_warns(tmp_path):
    s, st, w = setup(tmp_path, exe=None)
    w.process("p1", None)
    p = st.get("p1")
    assert p.photos_state == "done" and p.cards[0].photo_source == "fallback"
    assert any("대체 사진" in x for x in p.warnings)


def test_process_keeps_user_edit_made_midway(tmp_path):
    holder = {}

    class EditingRunner(FakeRunner):
        def __call__(self, cmd, input=None, cwd=None, **kw):
            if not self.calls:
                p = holder["st"].get("p1")
                p.cards[0].heading = "사용자가 고침"
                holder["st"].update(p)
            return super().__call__(cmd, input=input, cwd=cwd, **kw)

    s, st, w = setup(tmp_path, runner=EditingRunner())
    holder["st"] = st
    w.process("p1", None)
    p = st.get("p1")
    assert p.cards[0].heading == "사용자가 고침" and p.photos_state == "done"


def test_process_stops_when_rejected_midway(tmp_path):
    holder = {}

    class RejectingRunner(FakeRunner):
        def __call__(self, cmd, input=None, cwd=None, **kw):
            out = super().__call__(cmd, input=input, cwd=cwd, **kw)
            holder["st"].transition("p1", "rejected")
            return out

    r = RejectingRunner()
    s, st, w = setup(tmp_path, runner=r)
    holder["st"] = st
    w.process("p1", None)
    assert len(r.calls) == 1 and st.get("p1").status == "rejected"


def test_resume_pending_requeues_running_posts(tmp_path):
    s, st, w = setup(tmp_path)
    p = st.get("p1")
    p.photos_state = "running"
    st.update(p)
    w.resume_pending()
    assert w.queue.get_nowait() == ("p1", None)


def test_single_slot_regenerates_only_that_slot(tmp_path):
    s, st, w = setup(tmp_path)
    w.process("p1", None)
    before = st.get("p1")
    r = FakeRunner()
    w.runner = r
    w.process("p1", 2)
    after = st.get("p1")
    assert len(r.calls) == 1
    assert after.cover_photo == before.cover_photo and after.photos_state == "done"


def test_merge_photo_fields_copies_only_photo_fields():
    old = Post(id="x", topic="t", category="c", cover_photo_prompt="a",
               cards=[Card("사용자 제목", "b")])
    latest = Post(id="x", topic="t", category="c", cover_photo_prompt="a", cover_photo="slot_00.png",
                  cover_photo_source="codex", photos_state="done",
                  cards=[Card("옛 제목", "b", photo="slot_01.png", photo_source="codex")])
    merge_photo_fields(old, latest)
    assert old.cards[0].heading == "사용자 제목" and old.cards[0].photo == "slot_01.png"
    assert old.cover_photo == "slot_00.png" and old.photos_state == "done"
