from cardnews.backgrounds import BackgroundPool
from tests.helpers import make_image


def pool(tmp_path):
    d = tmp_path / "bg"
    d.mkdir()
    return d, BackgroundPool(d, tmp_path / "bg_history.json")


def test_pool_skips_corrupt_and_too_small_images(tmp_path):
    d, p = pool(tmp_path)
    make_image(d / "ok.png")
    make_image(d / "square.jpg", size=(1024, 1024))
    make_image(d / "tiny.png", size=(300, 300))
    (d / "broken.jpg").write_bytes(b"not an image")
    (d / "notes.txt").write_text("x")
    assert sorted(x.name for x in p.list_images()) == ["ok.png", "square.jpg"]
    assert p.size() == 2


def test_pool_pick_avoids_recently_used(tmp_path):
    d, p = pool(tmp_path)
    for n in ("a.png", "b.png"):
        make_image(d / n)
    first = p.pick()
    p.mark_used(first.name)
    assert p.pick().name != first.name


def test_pool_pick_falls_back_to_least_recent_when_all_recent(tmp_path):
    d, p = pool(tmp_path)
    for n in ("a.png", "b.png"):
        make_image(d / n)
    p.mark_used("a.png")
    p.mark_used("b.png")
    assert p.pick().name == "a.png"


def test_pool_exclude_removes_from_list(tmp_path):
    d, p = pool(tmp_path)
    make_image(d / "a.png")
    make_image(d / "b.png")
    p.exclude("a.png")
    assert [x.name for x in BackgroundPool(d, tmp_path / "bg_history.json").list_images()] == ["b.png"]


def test_pool_pick_returns_none_when_empty(tmp_path):
    _, p = pool(tmp_path)
    assert p.pick() is None
