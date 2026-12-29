"""사진형 카드의 표지 사진 만들기.

Codex CLI(`$imagegen`)로 먼저 만들고, 실패하거나 하루 한도에 걸리면 Antigravity CLI(`agy`)가
대신 그린다. 둘 다 안 되면 배경 풀 사진으로 대신한다. 노트북에서만 돈다(사용자 로그인).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import uuid
from datetime import date
from pathlib import Path

from PIL import Image

PHOTO_SUFFIX = (" 실제로 찍은 듯한 에디토리얼 사진, 자연스러운 빛, 깔끔한 배경, 세로 4:5 비율. 사람이 나오면 가상의 평범한 한국인으로"
                " 유명인이나 실존 인물을 닮지 않게, 단정한 일상복, 손과 손가락은 자연스럽게, 얼굴은 화면 위쪽 절반에 두고, 머리 위로 화면 높이의 15%쯤 배경이 보이게 해서 머리가 잘리지 않게 해."
                " 표정이 잘 보이도록 인물을 화면에 크게 담아."
                " 아래쪽 3분의 1은 제목에 가려지니 얼굴, 손동작, 중요한 물건은 모두 위쪽 3분의 2 안에 들어오게 하고, 배경은 끊기거나 흐려지지 않게 끝까지 자연스럽게 이어 줘."
                " 글자·로고·워터마크 없음.")
ATTEMPTS = 2


def find_codex(which=shutil.which) -> str | None:
    found = which("codex")
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA")
    if local:
        exe = Path(local) / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe"
        if exe.exists():
            return str(exe)
    return None


def find_agy(which=shutil.which) -> str | None:
    found = which("agy")
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA")
    if local:
        exe = Path(local) / "agy" / "bin" / "agy.exe"
        if exe.exists():
            return str(exe)
    return None


def agy_brain_dir() -> Path:
    """agy가 대화마다 만든 파일(그림 포함)을 두는 곳: brain/<대화id>/."""
    return Path.home() / ".gemini" / "antigravity-cli" / "brain"


def photo_dir(settings, post_id: str) -> Path:
    return Path(settings.data_dir) / "photos" / post_id


def generate_photo(prompt: str, out_path: Path, exe: str, timeout: int, runner=subprocess.run) -> bool:
    """codex로 그림을 그려 out_path에 저장한다. 시간이 초과돼도 그림이 이미 온전히 저장됐으면 성공으로 본다.

    codex는 같은 이름의 그림이 있으면 다른 이름으로 저장하기도 해서, 빈 임시 폴더에 그리게 한 뒤 옮긴다.
    실패하면 전에 있던 그림은 그대로 남는다.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    work = out_path.parent / f"new-{uuid.uuid4().hex[:8]}"
    work.mkdir()  # tempfile.mkdtemp는 폴더를 잠가서 codex(샌드박스)가 저장하지 못한다
    drawn = work / out_path.name
    request = f"$imagegen {prompt}{PHOTO_SUFFIX} 만든 이미지를 현재 폴더에 {out_path.name} 로 저장해 줘. 이미지는 많아도 2번까지만 만들고 바로 저장해."
    cmd = [exe, "exec", "--skip-git-repo-check", "-s", "workspace-write", "-"]
    try:
        try:
            runner(cmd, input=request, cwd=str(work), capture_output=True, text=True,
                   encoding="utf-8", errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired:
            pass  # 그림을 저장하고도 끝나지 않을 때가 있어 아래에서 파일을 확인한다
        with Image.open(drawn) as im:
            im.load()  # 끝까지 읽어 저장하다 만 그림을 걸러낸다
        shutil.copyfile(drawn, out_path)
        return True
    except Exception:  # 실행 실패, 그림 없음, 깨진 그림
        return False
    finally:
        shutil.rmtree(work, ignore_errors=True)


AGY_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")


def _agy_images(brain: Path, conversation_id: str | None, since: float) -> list[Path]:
    """agy가 만든 그림: 대화 폴더 바로 아래 이미지(내부 기록 폴더는 빼고). 대화id를 모르면 시작 뒤에 생긴 것."""
    folders = [brain / conversation_id] if conversation_id else [d for d in brain.glob("*") if d.is_dir()]
    found = [f for d in folders for f in d.glob("*")
             if f.is_file() and f.suffix.lower() in AGY_IMAGE_SUFFIXES and f.stat().st_mtime >= since]
    return sorted(found, key=lambda f: f.stat().st_mtime, reverse=True)


def generate_photo_agy(prompt: str, folder: Path, exe: str, timeout: int, brain: Path | None = None,
                       runner=subprocess.run, settle: int = 30) -> str | None:
    """agy로 그림 1장을 그려 folder/slot_00.<확장자>로 복사하고 그 이름을 돌려준다. 실패하면 None.

    agy는 그림을 지정한 폴더가 아니라 brain/<대화id>/ 에 두므로 거기서 찾아온다.
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    brain = Path(brain) if brain is not None else agy_brain_dir()
    request = (f"generate_image 도구로 이미지 1장만 만들어 줘. 비율은 세로 3:4. "
               f"내용: {prompt}{PHOTO_SUFFIX} 이미지를 만든 뒤에는 다른 작업은 하지 마.")
    cmd = [exe, "--mode", "accept-edits", "--output-format", "json",
           "--print-timeout", f"{timeout}s", "-p", request]
    start = time.time() - 1
    try:
        res = runner(cmd, cwd=str(folder), capture_output=True, text=True,
                     encoding="utf-8", errors="replace", timeout=timeout + 30)
    except (subprocess.TimeoutExpired, OSError, subprocess.SubprocessError):
        return None
    m = re.search(r'"conversation_id"\s*:\s*"([^"]+)"', res.stdout or "")
    cid = m.group(1) if m else None
    deadline = time.time() + settle
    while True:
        for src in _agy_images(brain, cid, start):
            try:
                with Image.open(src) as im:
                    im.verify()
            except Exception:
                continue
            name = f"slot_00{src.suffix.lower()}"
            shutil.copyfile(src, folder / name)
            return name
        if time.time() >= deadline:
            return None
        time.sleep(3)


class PhotoUsage:
    """하루에 만든 사진 장수: {"date": "YYYY-MM-DD", "count": n}."""

    def __init__(self, path: Path, limit: int):
        self.path, self.limit = Path(path), limit

    def take(self, today: date) -> bool:
        data = {"date": "", "count": 0}
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                pass
        if data.get("date") != today.isoformat():
            data = {"date": today.isoformat(), "count": 0}
        if data["count"] >= self.limit:
            return False
        data["count"] += 1
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data), encoding="utf-8")
        return True


def make_cover_photo(post, settings, pool, usage: PhotoUsage, today: date, exe: str | None,
                     runner=subprocess.run, agy: str | None = None, agy_runner=subprocess.run,
                     brain: Path | None = None, settle: int = 30) -> bool:
    """표지 사진(cover_photo, cover_photo_source)을 채운다. Codex → Antigravity → 배경 풀 순서.

    Codex 하루 한도에 걸렸고 대체 사진을 썼으면 True.
    """
    folder = photo_dir(settings, post.id)
    folder.mkdir(parents=True, exist_ok=True)
    prompt = post.cover_photo_prompt.strip()
    limit_hit = False
    if prompt and exe:
        if usage.take(today):
            out = folder / "slot_00.png"
            for _ in range(ATTEMPTS):
                if generate_photo(prompt, out, exe, settings.image_timeout, runner=runner):
                    post.cover_photo, post.cover_photo_source = out.name, "codex"
                    return False
        else:
            limit_hit = True
    if prompt and agy:
        name = generate_photo_agy(prompt, folder, agy, settings.image_timeout, brain=brain,
                                  runner=agy_runner, settle=settle)
        if name:
            post.cover_photo, post.cover_photo_source = name, "antigravity"
            return False
    picked = pool.pick() if pool is not None else None
    if picked is not None:
        name = f"slot_00{picked.suffix.lower()}"
        shutil.copyfile(picked, folder / name)
        pool.mark_used(picked.name)
        post.cover_photo, post.cover_photo_source = name, "fallback"
    else:
        post.cover_photo, post.cover_photo_source = "", "fallback"
    return limit_hit


COVER_FALLBACK = "표지 사진을 만들지 못해 대체 사진을 썼습니다"
PHOTO_CHECK_MARK = "사진 검사:"
PHOTO_WARNING_MARKS = ("대체 사진을 썼습니다", "오늘 사진 한도", PHOTO_CHECK_MARK)


def is_photo_warning(warning: str) -> bool:
    """글이 아니라 표지 사진에 관한 경고인가. 글을 고쳐도 남고, 사진을 새로 만들면 다시 정해진다."""
    return any(m in warning for m in PHOTO_WARNING_MARKS)


def photo_warnings(post, limit_hit: bool, limit: int) -> list[str]:
    out = []
    if post.cover_photo_source == "fallback":
        out.append(COVER_FALLBACK)
    if limit_hit:
        out.append(f"오늘 사진 한도({limit}장)에 도달해 표지는 대체 사진입니다")
    return out
