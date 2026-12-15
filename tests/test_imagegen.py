import subprocess
from datetime import date
from pathlib import Path

from cardnews.backgrounds import BackgroundPool
from cardnews.config import Settings
from cardnews.imagegen import (PhotoUsage, find_codex, generate_photo, make_cover_photo, photo_dir,
                               photo_warnings)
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
    assert Path(cwd) == tmp_path


def test_generate_photo_timeout_returns_false(tmp_path):
    assert generate_photo("x", tmp_path / "s.png", "codex", 1, runner=FakeRunner("timeout")) is False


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
