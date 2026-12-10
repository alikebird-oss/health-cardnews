"""ego 브라우저 조사 실행기: 템플릿에 설정을 넣어 ego-browser 로 돌리고, 결과를 후보 목록에 합친다."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from .ego_import import import_ego_file
from .trends import TrendStore

TEMPLATE = Path(__file__).resolve().parent.parent / "tools" / "ego_collect.mjs"
_USERNAME = re.compile(r"^[A-Za-z0-9._]{1,30}$")
MAX_CHANNELS = 10  # 계정 보호: 한 번에 훑는 채널 수 상한


class EgoError(Exception):
    pass


def find_ego() -> str | None:
    found = shutil.which("ego-browser")
    if found:
        return found
    fallback = Path.home() / ".local" / "share" / "ego" / "active_version_dir" / "ego-browser.exe"
    return str(fallback) if fallback.exists() else None


def build_script(channels: list[str], data_dir: Path, now: datetime, per_channel: int = 5,
                 caption_top: int = 4, template: Path = TEMPLATE) -> tuple[Path, Path]:
    """실행할 .mjs 파일과 결과 파일 경로를 만든다."""
    names = [c.strip().lstrip("@") for c in channels]
    names = [c for c in names if _USERNAME.match(c)][:MAX_CHANNELS]
    if not names:
        raise EgoError("조사할 채널 아이디가 없습니다.")
    data_dir = Path(data_dir)
    runs = data_dir / "ego_runs"
    runs.mkdir(parents=True, exist_ok=True)
    out = data_dir / "ego_results.json"
    config = {"channels": names, "per_channel": per_channel, "caption_top": caption_top,
              "out_path": out.resolve().as_posix(), "scraped_at": now.isoformat()}
    script = runs / f"collect-{now.strftime('%Y%m%d-%H%M%S')}.mjs"
    script.write_text(template.read_text(encoding="utf-8").replace("__CONFIG__", json.dumps(config, ensure_ascii=False)),
                      encoding="utf-8")
    return script, out


def run_collect(channels: list[str], data_dir: Path, store: TrendStore, now: datetime,
                runner=subprocess.run, ego_path: str | None = None, timeout: int = 900) -> tuple[int, str]:
    """조사를 돌리고 (새 후보 수, 안내 문구)를 돌려준다."""
    exe = ego_path or find_ego()
    if not exe:
        raise EgoError("ego 브라우저를 찾지 못했습니다. ego 브라우저를 설치하고 한 번 실행해 주세요.")
    script, out = build_script(channels, data_dir, now)
    if out.exists():
        out.unlink()
    env = {**os.environ}
    res = runner([exe, "nodejs", "-e", f"await import('{script.resolve().as_uri()}')"],
                 capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env)
    if not out.exists():
        tail = (res.stderr or res.stdout or "").strip()[-200:]
        raise EgoError(f"조사가 끝나지 않았습니다. ego 브라우저가 켜져 있고 인스타에 로그인되어 있는지 확인해 주세요. ({tail})")
    new = import_ego_file(store, out, now)
    try:
        data = json.loads(out.read_text(encoding="utf-8"))
    except ValueError:
        data = {}
    msg = f"조사한 게시물에서 새 후보 {new}개를 찾았습니다."
    if data.get("stopped"):
        msg += " 인스타가 로그인/보안 확인을 요구해서 중간에 멈췄습니다. ego 브라우저에서 확인해 주세요."
    if data.get("notes"):
        msg += " 못 읽은 채널: " + ", ".join(n.get("channel", "?") for n in data["notes"])
    return new, msg
