"""클릭형 연결 마법사의 단계 로직. 화면은 web/templates/wizard.html.

인스타 토큰과 GitHub 토큰은 어떤 파일에도 쓰지 않고 `gh secret set`의 표준입력으로 바로 보낸다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import requests

from .engines import ClaudeCliEngine, CodexCliEngine, EngineError
from .publisher import InstagramClient, PublishError
from .refresh_job import gh_set_secret

STEPS = ["check", "claude", "codex", "gemini", "github", "instagram", "search", "backgrounds", "done"]
STEP_LABELS = {"check": "프로그램 점검", "claude": "Claude 로그인", "codex": "ChatGPT 연결", "gemini": "Gemini (선택)",
               "github": "GitHub 연결", "instagram": "인스타 연결", "search": "검색 연결(선택)",
               "backgrounds": "배경 폴더", "done": "완료"}


class WizardState:
    def __init__(self, path: Path):
        self.path = Path(path)

    def completed(self) -> list[str]:
        try:
            done = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [s for s in STEPS if s in done]

    def complete(self, step: str) -> None:
        done = self.completed()
        if step not in done:
            done.append(step)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(done), encoding="utf-8")

    def current(self) -> str:
        done = set(self.completed())
        return next((s for s in STEPS if s not in done), "done")


def open_console(command: list[str], popen=subprocess.Popen) -> None:
    popen(command, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10))


def save_env_value(env_path: Path, key: str, value: str) -> None:
    env_path = Path(env_path)
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    out, found = [], False
    for line in lines:
        if re.match(rf"^\s*{re.escape(key)}\s*=", line):
            out.append(f"{key}={value}")
            found = True
        else:
            out.append(line)
    if not found:
        out.append(f"{key}={value}")
    env_path.write_text("\n".join(out) + "\n", encoding="utf-8")


def update_setting(settings_path: Path, key: str, value: str) -> None:
    path = Path(settings_path)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    line = f'{key}: "{value}"'
    if re.search(rf"^{re.escape(key)}:.*$", text, flags=re.M):
        text = re.sub(rf"^{re.escape(key)}:.*$", line, text, flags=re.M)
    else:
        text = text.rstrip("\n") + ("\n" if text else "") + line + "\n"
    path.write_text(text, encoding="utf-8")


def update_setting_list(settings_path: Path, key: str, values: list[str]) -> None:
    """settings.yaml의 목록 항목을 YAML 흐름 형식(["a", "b"])으로 바꾼다."""
    path = Path(settings_path)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    line = f"{key}: {json.dumps(values, ensure_ascii=False)}"
    if re.search(rf"^{re.escape(key)}:.*$", text, flags=re.M):
        text = re.sub(rf"^{re.escape(key)}:.*$", lambda m: line, text, flags=re.M)
    else:
        text = text.rstrip("\n") + ("\n" if text else "") + line + "\n"
    path.write_text(text, encoding="utf-8")


def _run(runner, cmd):
    return runner(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def create_repo(name: str, runner=subprocess.run) -> str:
    name = name.strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", name):
        raise ValueError("저장소 이름은 영문, 숫자, - _ . 만 쓸 수 있습니다")
    res = _run(runner, ["gh", "repo", "create", name, "--public", "--source", ".", "--remote", "origin", "--push"])
    created = res.returncode == 0
    if not created and "already exists" not in (res.stderr + res.stdout):
        raise ValueError(f"저장소를 만들지 못했습니다: {(res.stderr or res.stdout).strip()[:200]}")
    view = _run(runner, ["gh", "repo", "view", name, "--json", "nameWithOwner", "-q", ".nameWithOwner"])
    full = (view.stdout or "").strip()
    if view.returncode != 0 or "/" not in full:
        raise ValueError("저장소 정보를 확인하지 못했습니다. GitHub 로그인을 확인해 주세요.")
    if not created:
        url = f"https://github.com/{full}.git"
        has_origin = _run(runner, ["git", "remote", "get-url", "origin"]).returncode == 0
        _run(runner, ["git", "remote", "set-url" if has_origin else "add", "origin", url])
        push = _run(runner, ["git", "push", "-u", "origin", "HEAD"])
        if push.returncode != 0:
            raise ValueError(f"GitHub로 올리지 못했습니다: {(push.stderr or push.stdout).strip()[:200]}")
    return full


def verify_instagram(token: str, api_version: str, http=requests, username: str | None = None,
                     host: str = "https://graph.facebook.com") -> tuple[str, str]:
    """토큰만으로 연결된 인스타 계정을 찾아 (계정 ID, 사용자 이름)을 돌려준다."""
    try:
        accounts = InstagramClient("", token.strip(), api_version, http=http, base_url=host).assigned_accounts()
    except PublishError as e:
        raise ValueError(f"인스타 토큰을 확인하지 못했습니다. 토큰을 다시 복사해 주세요. ({e})") from None
    if not accounts:
        raise ValueError("이 토큰에 연결된 인스타 계정이 없습니다. 앱 역할에서 Instagram 테스터로 추가하고 "
                         "인스타에서 초대를 수락한 뒤, '계정 추가'로 계정을 연결했는지 확인해 주세요.")
    wanted = (username or "").strip().lstrip("@").lower()
    if wanted:
        for a in accounts:
            if str(a.get("username", "")).lower() == wanted:
                return str(a["id"]), str(a["username"])
        names = ", ".join(str(a.get("username")) for a in accounts)
        raise ValueError(f"입력한 계정({wanted})을 찾지 못했습니다. 연결된 계정: {names}")
    if len(accounts) > 1:
        names = ", ".join(str(a.get("username")) for a in accounts)
        raise ValueError(f"연결된 계정이 여러 개입니다({names}). 올릴 계정의 사용자 이름을 함께 입력해 주세요.")
    return str(accounts[0]["id"]), str(accounts[0].get("username", ""))


def register_secrets(values: dict[str, str], repo: str, set_secret=gh_set_secret) -> None:
    for name, value in values.items():
        set_secret(name, value, repo)


def default_engine_check(name: str) -> tuple[bool, str]:
    engine = ClaudeCliEngine() if name == "claude" else CodexCliEngine()
    try:
        engine.generate("'OK' 두 글자만 출력해.", timeout=120)
        return True, "응답을 받았습니다"
    except EngineError as e:
        return False, str(e)


def default_discovery_check(ig_user_id: str, fb_token: str, own_username: str) -> int:
    """내 계정을 Business Discovery로 한 번 조회해 토큰·권한이 맞는지 확인한다. 찾은 게시물 수를 돌려준다."""
    from .config import load_settings
    from .trends import DiscoveryClient, DiscoveryError

    s = load_settings(Path("settings.yaml"))
    try:
        return len(DiscoveryClient(ig_user_id, fb_token, s.api_version, host=s.fb_api_host)
                   .business_discovery(own_username, limit=3))
    except DiscoveryError as e:
        raise ValueError(str(e)) from None


def default_secret_exists(name: str, repo: str, runner=subprocess.run) -> bool:
    """GitHub 비밀 보관함에 이미 그 이름의 값이 있는지 (값은 읽지 않고 이름만 확인)."""
    gh = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"
    try:
        res = runner([gh, "secret", "list", "--repo", repo], capture_output=True, text=True,
                     encoding="utf-8", errors="replace")
    except OSError:
        return False
    if res.returncode != 0:
        return False
    return any(line.split("\t")[0].strip() == name for line in (res.stdout or "").splitlines())


def _default_secret_set(name: str, value: str) -> None:
    from .secret_store import set_secret
    set_secret(name, value)


def default_open_folder(path: Path) -> None:
    Path(path).mkdir(parents=True, exist_ok=True)
    os.startfile(str(path))  # type: ignore[attr-defined]


@dataclass
class Wizard:
    settings_path: Path = Path("settings.yaml")
    env_path: Path = Path(".env")
    state: WizardState = field(default_factory=lambda: WizardState(Path("data/wizard.json")))
    runner: Callable = subprocess.run
    popen: Callable = subprocess.Popen
    http: object = requests
    which: Callable = shutil.which
    set_secret: Callable = gh_set_secret
    engine_check: Callable = default_engine_check
    open_folder: Callable = default_open_folder
    discovery_check: Callable = default_discovery_check
    secret_set: Callable = _default_secret_set
    secret_exists: Callable = default_secret_exists
