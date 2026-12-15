from datetime import date

from cardnews.config import Settings
from cardnews.models import Post
from cardnews.store import Store
from cardnews.web.photo_worker import PhotoWorker, merge_photo_fields
from tests.test_imagegen import FakeRunner, pool

TODAY = date(2026, 12, 14)


def setup(tmp_path, runner=None, exe="codex"):
    s = Settings(data_dir=tmp_path / "data")
    st = Store(s.data_dir / "posts.json")
    p = Post(id="p1", topic="t", category="c", title="채소 3가지", cover_photo_prompt="채소",
             photos_state="pending", caption="캡션", points=["**가** 하나", "**나** 둘", "**다** 셋"])
    st.add(p)
    w = PhotoWorker(st, s, pool(tmp_path), lambda: TODAY, runner=runner or FakeRunner(), exe_fn=lambda: exe,
                    agy_fn=lambda: None)
    return s, st, w


def test_process_makes_cover_only_and_renders(tmp_path):
    r = FakeRunner()
    s, st, w = setup(tmp_path, runner=r)
    w.process("p1")
    p = st.get("p1")
    assert len(r.calls) == 1 and p.photos_state == "done" and p.cover_photo_source == "codex"
    assert len(p.image_files) == 2 and p.warnings == []
    assert w.progress("p1") is None


def test_process_without_codex_uses_fallback_and_warns(tmp_path):
    s, st, w = setup(tmp_path, exe=None)
    w.process("p1")
    p = st.get("p1")
    assert p.photos_state == "done" and p.cover_photo_source == "fallback"
    assert "표지 사진을 만들지 못해 대체 사진을 썼습니다" in p.warnings


def test_process_keeps_user_edit_made_midway(tmp_path):
    holder = {}

    class EditingRunner(FakeRunner):
        def __call__(self, cmd, input=None, cwd=None, **kw):
            if not self.calls:
                p = holder["st"].get("p1")
                p.points[0] = "사용자가 **고침**"
                holder["st"].update(p)
            return super().__call__(cmd, input=input, cwd=cwd, **kw)

    s, st, w = setup(tmp_path, runner=EditingRunner())
    holder["st"] = st
    w.process("p1")
    p = st.get("p1")
    assert p.points[0] == "사용자가 **고침**" and p.photos_state == "done" and p.cover_photo_source == "codex"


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
    w.process("p1")
    p = st.get("p1")
    assert len(r.calls) == 1 and p.status == "rejected" and p.image_files == []


def test_resume_pending_requeues_running_posts(tmp_path):
    s, st, w = setup(tmp_path)
    p = st.get("p1")
    p.photos_state = "running"
    st.update(p)
    w.resume_pending()
    assert w.queue.get_nowait() == "p1"


def test_process_skips_non_photo_and_done_states(tmp_path):
    r = FakeRunner()
    s, st, w = setup(tmp_path, runner=r)
    p = st.get("p1")
    p.cover_photo_prompt = ""
    st.update(p)
    w.process("p1")
    w.process("없는글")
    assert r.calls == []


def test_merge_photo_fields_copies_only_photo_fields():
    old = Post(id="x", topic="t", category="c", cover_photo_prompt="a", points=["사용자 **문장**"])
    latest = Post(id="x", topic="t", category="c", cover_photo_prompt="a", cover_photo="slot_00.png",
                  cover_photo_source="codex", photos_state="done", points=["옛 **문장**"])
    merge_photo_fields(old, latest)
    assert old.points == ["사용자 **문장**"]
    assert old.cover_photo == "slot_00.png" and old.cover_photo_source == "codex" and old.photos_state == "done"


def test_process_uses_antigravity_backup(tmp_path):
    from tests.test_imagegen import FakeAgy
    s, st, w = setup(tmp_path, runner=FakeRunner("none"))
    w.agy_fn, w.agy_runner, w.brain, w.settle = (lambda: "agy"), FakeAgy(tmp_path / "brain"), tmp_path / "brain", 0
    w.process("p1")
    p = st.get("p1")
    assert p.photos_state == "done" and p.cover_photo_source == "antigravity" and p.warnings == []
