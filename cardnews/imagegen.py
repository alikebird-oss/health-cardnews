"""사진형 카드의 사진 만들기: Codex CLI(`$imagegen`)를 한 번씩 실행해 카드별 사진을 만든다.

노트북에서만 돈다(사용자의 ChatGPT 로그인). 실패하거나 하루 한도를 넘으면 배경 풀 사진으로 대신한다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import date
from pathlib import Path

from PIL import Image

PHOTO_SUFFIX = " 에디토리얼 음식·사물 사진, 자연광, 깔끔한 배경, 글자·로고·워터마크·사람 얼굴 없음, 세로 4:5 비율."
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


def photo_dir(settings, post_id: str) -> Path:
    return Path(settings.data_dir) / "photos" / post_id


def generate_photo(prompt: str, out_path: Path, exe: str, timeout: int, runner=subprocess.run) -> bool:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    request = f"$imagegen {prompt}{PHOTO_SUFFIX} 만든 이미지를 현재 폴더에 {out_path.name} 로 저장해 줘."
    cmd = [exe, "exec", "--skip-git-repo-check", "-s", "workspace-write", "-"]
    try:
        runner(cmd, input=request, cwd=str(out_path.parent), capture_output=True, text=True,
               encoding="utf-8", errors="replace", timeout=timeout)
    except (subprocess.TimeoutExpired, OSError, subprocess.SubprocessError):
        return False
    if not out_path.exists():
        return False
    try:
        with Image.open(out_path) as im:
            im.verify()
        return True
    except Exception:
        out_path.unlink(missing_ok=True)
        return False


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


def _set_slot(post, slot: int, name: str, source: str) -> None:
    if slot == 0:
        post.cover_photo, post.cover_photo_source = name, source
    else:
        card = post.cards[slot - 1]
        card.photo, card.photo_source = name, source


def _prompt_of(post, slot: int) -> str:
    return post.cover_photo_prompt if slot == 0 else post.cards[slot - 1].photo_prompt


def make_slot_photo(post, slot: int, settings, pool, usage: PhotoUsage, today: date, exe: str | None,
                    runner=subprocess.run) -> bool:
    """slot 0 = 표지, slot k = post.cards[k-1]. 사진 칸 필드를 채운다. 하루 한도에 걸렸으면 True."""
    folder = photo_dir(settings, post.id)
    folder.mkdir(parents=True, exist_ok=True)
    prompt = _prompt_of(post, slot).strip()
    limit_hit = False
    if prompt and exe:
        if usage.take(today):
            out = folder / f"slot_{slot:02d}.png"
            for _ in range(ATTEMPTS):
                if generate_photo(prompt, out, exe, settings.image_timeout, runner=runner):
                    _set_slot(post, slot, out.name, "codex")
                    return False
        else:
            limit_hit = True
    picked = pool.pick() if pool is not None else None
    if picked is not None:
        name = f"slot_{slot:02d}{picked.suffix.lower()}"
        shutil.copyfile(picked, folder / name)
        pool.mark_used(picked.name)
        _set_slot(post, slot, name, "fallback")
    else:
        _set_slot(post, slot, "", "fallback")
    return limit_hit


def photo_warnings(post, limit_hit: bool, limit: int) -> list[str]:
    sources = [post.cover_photo_source] + [c.photo_source for c in post.cards]
    fallback = sum(1 for s in sources if s == "fallback")
    out = []
    if fallback:
        out.append(f"사진 {fallback}장을 만들지 못해 대체 사진을 썼습니다")
    if limit_hit:
        out.append(f"오늘 사진 한도({limit}장)에 도달해 남은 카드는 대체 사진입니다")
    return out
