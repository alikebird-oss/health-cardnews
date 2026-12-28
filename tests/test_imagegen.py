import subprocess
from datetime import date
from pathlib import Path

from PIL import Image

from cardnews.backgrounds import BackgroundPool
from cardnews.config import Settings
from cardnews.imagegen import (PhotoUsage, find_agy, find_codex, generate_photo, generate_photo_agy,
                               make_cover_photo, photo_dir, photo_warnings)
from cardnews.models import Post
from tests.helpers import make_image

TODAY = date(2026, 12, 14)


class FakeRunner:
    """codex exec 대신: mode='ok'면 요청한 파일을 만들고, 'none'이면 안 만들고, 'timeout'이면 시간 초과."""

    def __init__(self, *modes):
        self.modes = list(modes) or ["ok"]
        self.calls = []

    def __call__(self, cmd, input=None, cwd=None, **kw):
        self.calls.append((cmd, input, cwd))
        mode = self.modes.pop(0) if len(self.modes) > 1 else self.modes[0]
        if mode == "timeout":
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout", 0))
        if mode == "ok":
            name = input.split("현재 폴더에 ")[1].split(" 로 저장")[0]
            make_image(Path(cwd) / name, size=(800, 1000))
        return subprocess.CompletedProcess(cmd, 0, "", "")


def settings(tmp_path, limit=30):
    return Settings(data_dir=tmp_path / "data", image_daily_limit=limit)


def pool(tmp_path):
    d = tmp_path / "bg"
    d.mkdir()
    make_image(d / "a.png", size=(900, 1200))
    return BackgroundPool(d, tmp_path / "bg.json")


def post():
    return Post(id="p1", topic="t", category="c", cover_photo_prompt="채소 모음", points=["가", "나", "다"])


def test_generate_photo_success(tmp_path):
    r = FakeRunner("ok")
    out = tmp_path / "slot_01.png"
    assert generate_photo("브로콜리", out, "codex", 240, runner=r) is True
    cmd, inp, cwd = r.calls[0]
    assert cmd[1:] == ["exec", "--skip-git-repo-check", "-s", "workspace-write", "-"]
    assert inp.startswith("$imagegen 브로콜리") and "slot_01.png" in inp
    assert Path(cwd).parent == tmp_path and out.exists()


def test_generate_photo_timeout_returns_false(tmp_path):
    assert generate_photo("x", tmp_path / "s.png", "codex", 1, runner=FakeRunner("timeout")) is False


def saved_then_timeout(data=None):
    """그림을 저장한 뒤에도 끝나지 않아 시간 초과가 나는 codex. data를 주면 그 내용을 그대로 저장한다."""
    def run(cmd, input=None, cwd=None, **kw):
        out = Path(cwd) / input.split("현재 폴더에 ")[1].split(" 로 저장")[0]
        if data is None:
            make_image(out, size=(800, 1000))
        else:
            out.write_bytes(data)
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout", 0))
    return run


def test_generate_photo_keeps_image_saved_before_timeout(tmp_path):
    out = tmp_path / "s.png"
    assert generate_photo("x", out, "codex", 1, runner=saved_then_timeout()) is True
    assert out.exists()


def test_generate_photo_rejects_half_written_image_on_timeout(tmp_path):
    make_image(tmp_path / "full.png", size=(800, 1000))
    data = (tmp_path / "full.png").read_bytes()
    out = tmp_path / "s.png"
    assert generate_photo("x", out, "codex", 1, runner=saved_then_timeout(data[:len(data) // 2])) is False


def test_generate_photo_does_not_count_the_old_image_as_new(tmp_path):
    out = tmp_path / "s.png"
    make_image(out, size=(800, 1000))
    before = out.read_bytes()
    for mode in ("timeout", "none"):
        assert generate_photo("x", out, "codex", 1, runner=FakeRunner(mode)) is False
        assert out.read_bytes() == before


def test_redraw_replaces_the_old_photo_even_if_codex_never_overwrites(tmp_path):
    """codex는 같은 이름이 있으면 slot_00-v2.png처럼 다른 이름으로 저장하기도 한다."""
    out = tmp_path / "slot_00.png"
    make_image(out, size=(400, 500))

    def run(cmd, input=None, cwd=None, **kw):
        f = Path(cwd) / input.split("현재 폴더에 ")[1].split(" 로 저장")[0]
        make_image(f.with_name("slot_00-v2.png") if f.exists() else f, size=(800, 1000))

    assert generate_photo("x", out, "codex", 1, runner=run) is True
    with Image.open(out) as im:
        assert im.size == (800, 1000)
    assert [f.name for f in tmp_path.iterdir()] == ["slot_00.png"]  # 임시 폴더를 남기지 않는다


def test_generate_photo_missing_file_returns_false(tmp_path):
    assert generate_photo("x", tmp_path / "s.png", "codex", 1, runner=FakeRunner("none")) is False


def test_usage_resets_next_day(tmp_path):
    u = PhotoUsage(tmp_path / "u.json", limit=2)
    assert u.take(TODAY) and u.take(TODAY)
    assert u.take(TODAY) is False
    assert PhotoUsage(tmp_path / "u.json", limit=2).take(date(2026, 12, 15)) is True


def test_make_cover_photo_success(tmp_path):
    s, p = settings(tmp_path), post()
    hit = make_cover_photo(p, s, pool(tmp_path), PhotoUsage(tmp_path / "u.json", 30), TODAY, "codex", runner=FakeRunner())
    assert hit is False and p.cover_photo == "slot_00.png" and p.cover_photo_source == "codex"
    assert (photo_dir(s, "p1") / "slot_00.png").exists()


def test_make_cover_photo_retries_once_then_fallback(tmp_path):
    s, p, r = settings(tmp_path), post(), FakeRunner("none")
    hit = make_cover_photo(p, s, pool(tmp_path), PhotoUsage(tmp_path / "u.json", 30), TODAY, "codex", runner=r)
    assert len(r.calls) == 2 and hit is False
    assert p.cover_photo_source == "fallback" and (photo_dir(s, "p1") / p.cover_photo).exists()


def test_make_cover_photo_limit_hit_without_codex(tmp_path):
    s, p, r = settings(tmp_path, limit=0), post(), FakeRunner("ok")
    hit = make_cover_photo(p, s, pool(tmp_path), PhotoUsage(tmp_path / "u.json", 0), TODAY, "codex", runner=r)
    assert r.calls == [] and hit is True and p.cover_photo_source == "fallback"


def test_make_cover_photo_without_codex_or_pool(tmp_path):
    s, p = settings(tmp_path), post()
    make_cover_photo(p, s, None, PhotoUsage(tmp_path / "u.json", 30), TODAY, None)
    assert p.cover_photo == "" and p.cover_photo_source == "fallback"


def test_photo_warnings_cover():
    p = post()
    p.cover_photo_source = "fallback"
    w = photo_warnings(p, limit_hit=True, limit=30)
    assert "표지 사진을 만들지 못해 대체 사진을 썼습니다" in w and any("30장" in x for x in w)
    p.cover_photo_source = "codex"
    assert photo_warnings(p, limit_hit=False, limit=30) == []


def test_find_codex_falls_back_to_localappdata(tmp_path, monkeypatch):
    exe = tmp_path / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert find_codex(which=lambda n: None) == str(exe)
    assert find_codex(which=lambda n: "C:/x/codex.exe") == "C:/x/codex.exe"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "none"))
    assert find_codex(which=lambda n: None) is None


class FakeAgy:
    """agy -p 대신: mode='ok'면 brain/<대화id>/ 에 그림을 남기고, 'none'이면 안 남기고, 'timeout'이면 시간 초과."""

    def __init__(self, brain, *modes):
        self.brain, self.modes, self.calls = Path(brain), list(modes) or ["ok"], []

    def __call__(self, cmd, cwd=None, **kw):
        self.calls.append((cmd, cwd))
        mode = self.modes.pop(0) if len(self.modes) > 1 else self.modes[0]
        if mode == "timeout":
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout", 0))
        cid = f"conv-{len(self.calls)}"
        if mode == "ok":
            media = self.brain / cid / ".system_generated" / "logs" / "media"
            media.mkdir(parents=True, exist_ok=True)
            make_image(self.brain / cid / "cover_1797.jpg", size=(768, 1024))
            make_image(media / "x.jpg", size=(10, 10))
        out = '{"conversation_id":"%s","status":"SUCCESS","response":"done"}' % cid
        return subprocess.CompletedProcess(cmd, 0, out, "")


def test_generate_photo_agy_copies_image_from_brain(tmp_path):
    a = FakeAgy(tmp_path / "brain")
    name = generate_photo_agy("브로콜리", tmp_path / "out", "agy", 240, brain=tmp_path / "brain", runner=a, settle=0)
    assert name == "slot_00.jpg" and (tmp_path / "out" / "slot_00.jpg").exists()
    cmd, cwd = a.calls[0]
    assert cmd[0] == "agy" and "-p" in cmd and cmd[cmd.index("--output-format") + 1] == "json"
    request = cmd[cmd.index("-p") + 1]
    assert "generate_image" in request and "브로콜리" in request and "3:4" in request
    assert Path(cwd) == tmp_path / "out"


def test_generate_photo_agy_without_image_or_on_timeout_returns_none(tmp_path):
    for mode in ("none", "timeout"):
        a = FakeAgy(tmp_path / "brain", mode)
        assert generate_photo_agy("x", tmp_path / "out", "agy", 1, brain=tmp_path / "brain", runner=a, settle=0) is None
    assert not (tmp_path / "out" / "slot_00.jpg").exists()


def test_make_cover_photo_uses_antigravity_when_codex_fails(tmp_path):
    p, s, a = post(), settings(tmp_path), FakeAgy(tmp_path / "brain")
    hit = make_cover_photo(p, s, pool(tmp_path), PhotoUsage(tmp_path / "u.json", 30), TODAY, "codex",
                           runner=FakeRunner("none"), agy="agy", agy_runner=a, brain=tmp_path / "brain", settle=0)
    assert hit is False and len(a.calls) == 1
    assert p.cover_photo == "slot_00.jpg" and p.cover_photo_source == "antigravity"
    assert (photo_dir(s, "p1") / "slot_00.jpg").exists()
    assert photo_warnings(p, hit, 30) == []


def test_make_cover_photo_uses_antigravity_when_codex_limit_hit(tmp_path):
    p, s, a, r = post(), settings(tmp_path), FakeAgy(tmp_path / "brain"), FakeRunner()
    hit = make_cover_photo(p, s, pool(tmp_path), PhotoUsage(tmp_path / "u.json", 0), TODAY, "codex",
                           runner=r, agy="agy", agy_runner=a, brain=tmp_path / "brain", settle=0)
    assert r.calls == [] and hit is False and p.cover_photo_source == "antigravity"


def test_make_cover_photo_codex_success_skips_antigravity(tmp_path):
    p, s, a = post(), settings(tmp_path), FakeAgy(tmp_path / "brain")
    make_cover_photo(p, s, pool(tmp_path), PhotoUsage(tmp_path / "u.json", 30), TODAY, "codex",
                     runner=FakeRunner(), agy="agy", agy_runner=a, brain=tmp_path / "brain", settle=0)
    assert a.calls == [] and p.cover_photo_source == "codex"


def test_make_cover_photo_both_fail_uses_pool(tmp_path):
    p, s, a = post(), settings(tmp_path), FakeAgy(tmp_path / "brain", "none")
    hit = make_cover_photo(p, s, pool(tmp_path), PhotoUsage(tmp_path / "u.json", 0), TODAY, "codex",
                           runner=FakeRunner(), agy="agy", agy_runner=a, brain=tmp_path / "brain", settle=0)
    assert hit is True and p.cover_photo_source == "fallback" and len(a.calls) == 1


def test_find_agy_falls_back_to_localappdata(tmp_path, monkeypatch):
    exe = tmp_path / "agy" / "bin" / "agy.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert find_agy(which=lambda n: None) == str(exe)
    assert find_agy(which=lambda n: "C:/x/agy.exe") == "C:/x/agy.exe"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "none"))
    assert find_agy(which=lambda n: None) is None
