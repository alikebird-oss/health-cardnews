"""글 작성 엔진: 로그인된 Claude/ChatGPT(Codex) CLI, Gemini 무료 API, 그리고 순환·대체 체인.

확인한 호출 방식 (2026-11-30):
- Claude: `claude -p --output-format text --no-session-persistence --tools ""` + 프롬프트는 표준입력.
  (`--tools ""`로 도구를 모두 꺼서 글만 쓰게 한다.)
  (`claude -p --help`로 확인. -p는 비대화형 출력 후 종료.)
- Codex: `codex exec --skip-git-repo-check -` + 프롬프트는 표준입력.
  (이 노트북에 codex가 아직 없어 미확인. 설치 후 `codex exec --help`로 확인할 것.)
- Gemini: POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent,
  키는 x-goog-api-key 헤더. 모델명은 settings.yaml의 gemini_model.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Protocol

import requests

_LIMIT = re.compile(r"(usage|rate)[ _-]?limit|limit reached|quota|too many requests", re.I)
_LOGIN = re.compile(r"failed to authenticate|not logged in|auth login|please run /login|invalid authentication", re.I)
LOGIN_ENDED = "로그인이 끝났습니다"


class EngineError(Exception):
    pass


class AllEnginesFailed(Exception):
    def __init__(self, errors: dict[str, str]):
        self.errors = errors
        if LOGIN_ENDED in errors.get("claude", ""):
            super().__init__("Claude 로그인이 끝나서 글을 쓸 수 없어요. 다시 로그인한 뒤 한 번 더 눌러 주세요.")
            return
        detail = "; ".join(f"{k}: {v}" for k, v in errors.items()) or "사용 가능한 엔진이 없습니다"
        super().__init__(f"모든 글 엔진이 실패했습니다 ({detail})")


class TextEngine(Protocol):
    name: str

    def generate(self, prompt: str, timeout: int = 180) -> str: ...


def _check_output(name: str, text: str) -> str:
    if not text or not text.strip():
        raise EngineError(f"{name}: 빈 응답")
    if _LIMIT.search(text[:500]):
        raise EngineError(f"{name}: 사용 한도에 도달했습니다")
    return text.strip()


def isolated_dir() -> str:
    """프로젝트 폴더(.env 등)가 아닌 빈 임시 폴더. CLI 에이전트가 남의 글을 읽을 때 손닿는 파일이 없게 한다."""
    d = Path(tempfile.gettempdir()) / "cardnews-empty"
    d.mkdir(exist_ok=True)
    if any(d.iterdir()):
        d = Path(tempfile.mkdtemp(prefix="cardnews-empty-"))
    return str(d)


class _CliEngine:
    name = ""
    args: list[str] = []

    def __init__(self, runner=subprocess.run, exe: str | None = None):
        self.runner = runner
        self.exe = exe or shutil.which(self.name) or self.name

    def generate(self, prompt: str, timeout: int = 180) -> str:
        try:
            res = self.runner([self.exe, *self.args], input=prompt, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout, cwd=isolated_dir())
        except subprocess.TimeoutExpired as e:
            raise EngineError(f"{self.name}: 시간 초과({timeout}초)") from e
        except OSError as e:
            raise EngineError(f"{self.name}: 실행할 수 없습니다 ({e})") from e
        if res.returncode != 0:
            msg = (res.stderr or res.stdout or "").strip()[:300]
            if _LIMIT.search(msg):
                raise EngineError(f"{self.name}: 사용 한도에 도달했습니다")
            if _LOGIN.search(msg):
                raise EngineError(f"{self.name}: {LOGIN_ENDED}")
            raise EngineError(f"{self.name}: 종료 코드 {res.returncode} {msg}")
        return _check_output(self.name, res.stdout)


class ClaudeCliEngine(_CliEngine):
    name = "claude"
    args = ["-p", "--output-format", "text", "--no-session-persistence", "--tools", ""]


class CodexCliEngine(_CliEngine):
    name = "codex"
    args = ["exec", "--skip-git-repo-check", "-"]


class GeminiEngine:
    name = "gemini"
    URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def __init__(self, api_key: str, model: str, http=requests):
        self.api_key, self.model, self.http = api_key, model, http

    def generate(self, prompt: str, timeout: int = 180) -> str:
        try:
            r = self.http.post(self.URL.format(model=self.model),
                               headers={"x-goog-api-key": self.api_key, "Content-Type": "application/json"},
                               json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=timeout)
        except requests.RequestException as e:
            raise EngineError(f"gemini: 연결 실패 ({e.__class__.__name__})") from e
        if r.status_code == 429:
            raise EngineError("gemini: 무료 사용 한도에 도달했습니다")
        if r.status_code != 200:
            raise EngineError(f"gemini: HTTP {r.status_code}")
        try:
            text = "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError, ValueError) as e:
            raise EngineError("gemini: 응답 형식을 읽을 수 없습니다") from e
        return _check_output(self.name, text)


class EngineChain:
    def __init__(self, engines: list):
        self.engines = list(engines)

    def generate(self, prompt: str, start: int = 0) -> tuple[str, str]:
        errors: dict[str, str] = {}
        n = len(self.engines)
        for i in range(n):
            eng = self.engines[(start + i) % n]
            try:
                return eng.generate(prompt), eng.name
            except EngineError as e:
                errors[eng.name] = str(e)
        raise AllEnginesFailed(errors)


def build_chain(settings, env: dict, which=shutil.which) -> EngineChain:
    engines = []
    for name in settings.engines:
        if name == "claude" and which("claude"):
            engines.append(ClaudeCliEngine(exe=which("claude")))
        elif name == "codex" and which("codex"):
            engines.append(CodexCliEngine(exe=which("codex")))
        elif name == "gemini" and env.get("GEMINI_API_KEY"):
            engines.append(GeminiEngine(env["GEMINI_API_KEY"], settings.gemini_model))
    if not engines:
        raise AllEnginesFailed({})
    return EngineChain(engines)
