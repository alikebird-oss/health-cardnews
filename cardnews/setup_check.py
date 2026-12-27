"""연결 상태 점검. 각 항목은 이름, 통과 여부, 초보자용 한국어 안내를 돌려준다."""
from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .tokens import WARN_DAYS, TokenInfo, days_left

MIN_POOL = 3  # 표지는 AI가 그린다. 배경은 AI가 못 그렸을 때 쓰는 예비용이다


@dataclass
class CheckResult:
    name: str
    ok: bool
    hint: str


def run_checks(settings, env: dict, which=shutil.which, runner=subprocess.run, now: datetime | None = None,
               pool_size: int | None = None, token_info: TokenInfo | None = None) -> list[CheckResult]:
    now = now or datetime.now().astimezone()
    out: list[CheckResult] = []

    py_ok = sys.version_info >= (3, 11)
    out.append(CheckResult("Python", py_ok, "" if py_ok else "Python 3.11 이상을 설치해 주세요."))

    fonts_ok = all(Path(f).exists() for f in (settings.font_regular, settings.font_bold))
    out.append(CheckResult("한글 폰트", fonts_ok, "" if fonts_ok else "맑은 고딕 폰트를 찾을 수 없습니다. settings.yaml의 폰트 경로를 확인해 주세요."))

    claude = which("claude")
    out.append(CheckResult("Claude 로그인", bool(claude),
                           "설치됨 · 실제 로그인은 연결 설정의 'Claude 로그인' 단계에서 '다시 확인'으로 점검" if claude else "Claude 프로그램(claude)이 설치되지 않았거나 찾을 수 없습니다. 연결 설정에서 설치·로그인을 진행해 주세요."))

    codex = which("codex")
    out.append(CheckResult("ChatGPT(Codex) 로그인", bool(codex),
                           "설치됨 · 실제 로그인은 연결 설정의 'ChatGPT 연결' 단계에서 점검" if codex else "ChatGPT용 Codex 프로그램이 없습니다. 연결 설정에서 설치·로그인하면 글 엔진이 하나 더 생깁니다. (없어도 Claude로 동작)"))

    has_gemini = bool(env.get("GEMINI_API_KEY"))
    out.append(CheckResult("Gemini 키(선택)", True, "등록됨" if has_gemini else "선택 사항입니다. 넣어두면 다른 엔진 한도가 찼을 때 대신 씁니다."))

    git = which("git")
    out.append(CheckResult("git", bool(git), "" if git else "Git for Windows를 설치해 주세요."))

    gh = which("gh")
    out.append(CheckResult("GitHub 도구(gh)", bool(gh), "" if gh else "GitHub CLI(gh)를 설치해 주세요. 연결 설정에서 안내합니다."))

    repo_ok, repo_hint = False, "연결 설정에서 GitHub 저장소를 만들어 주세요."
    if settings.github_repo:
        res = runner(["git", "remote", "get-url", "origin"], capture_output=True, text=True)
        repo_ok = res.returncode == 0 and settings.github_repo.lower() in (res.stdout or "").lower()
        repo_hint = "" if repo_ok else f"settings.yaml에는 {settings.github_repo}가 있지만 이 폴더가 그 저장소에 연결되어 있지 않습니다."
    out.append(CheckResult("GitHub 저장소", repo_ok, repo_hint))

    if pool_size is not None:
        pool_ok = pool_size >= MIN_POOL
        out.append(CheckResult("배경 풀", pool_ok, f"쓸 수 있는 배경 {pool_size}장" +
                               ("" if pool_ok else f" (최소 {MIN_POOL}장 권장, ChatGPT 앱에서 만들어 폴더에 넣어 주세요)")))

    if token_info is None:
        out.append(CheckResult("인스타 토큰", False, "아직 인스타 계정을 연결하지 않았습니다. 연결 설정에서 진행해 주세요."))
    else:
        left = days_left(token_info, now)
        ok = left > WARN_DAYS
        out.append(CheckResult("인스타 토큰", ok, f"만료까지 {left}일" + ("" if ok else " 남았습니다. 자동 갱신을 확인하거나 연결 설정에서 토큰을 다시 넣어 주세요.")))
    return out
