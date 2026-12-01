"""배경 이미지 마크(글씨·로고·워터마크) 자동 검사.

1차: 로그인된 Claude CLI에 이미지 파일 읽기(Read 도구)만 허용하고 판독을 요청한다.
     `claude -p --tools Read --allowedTools Read --permission-mode dontAsk --add-dir <폴더>` (claude -p --help로 확인)
     Claude가 실패하면 Codex `codex exec --skip-git-repo-check -i <이미지> -` (codex 미설치로 플래그 미확인).
2차: 둘 다 안 되면 모서리 엣지 밀도 휴리스틱.
결과는 파일 내용 해시로 캐시하고, 사용자가 화면에서 바꾼 판정(manual)은 다시 덮어쓰지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import statistics
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from PIL import Image, ImageFilter, ImageStat

from .engines import isolated_dir

PROMPT = ("이미지 파일 {path} 을 열어서 보고 판단해. 이미지 안에 글자, 숫자, 로고, 워터마크, 서명, "
          "AI 생성 표시(반짝이 모양 마크 등)가 하나라도 보이면 has_mark를 true로. "
          'JSON 하나만 출력해: {{"has_mark": true 또는 false, "reason": "한국어 한 문장"}}')
MIN_EDGE = 6.0


@dataclass
class ScreenResult:
    name: str
    has_mark: bool
    method: str
    reason: str


def corner_anomaly(path: Path, patch_ratio: float = 0.12, factor: float = 3.0) -> tuple[bool, str]:
    with Image.open(path) as im:
        g = im.convert("L")
        g.thumbnail((512, 512))
    edges = g.filter(ImageFilter.FIND_EDGES)
    edges = edges.crop((2, 2, edges.width - 2, edges.height - 2))  # 필터가 만드는 테두리 선 제거
    w, h = edges.size
    pw, ph = max(1, int(w * patch_ratio)), max(1, int(h * patch_ratio))

    def mean(box):
        return ImageStat.Stat(edges.crop(box)).mean[0]

    cells = []
    for gx in range(5):
        for gy in range(5):
            x0, y0 = gx * w // 5, gy * h // 5
            cells.append(mean((x0, y0, x0 + w // 5, y0 + h // 5)))
    base = statistics.median(cells)
    corners = {"왼쪽 위": (0, 0, pw, ph), "오른쪽 위": (w - pw, 0, w, ph),
               "왼쪽 아래": (0, h - ph, pw, h), "오른쪽 아래": (w - pw, h - ph, w, h)}
    for label, box in corners.items():
        m = mean(box)
        if m > max(base * factor, MIN_EDGE):
            return True, f"{label} 모서리에 글씨나 로고로 보이는 무늬가 있습니다"
    return False, "모서리에 특이한 무늬가 없습니다"


def parse_json_with(text: str, check) -> dict | None:
    cleaned = re.sub(r"```(?:json)?", "", text or "")
    decoder = json.JSONDecoder()
    for m in re.finditer(r"\{", cleaned):
        try:
            obj, _ = decoder.raw_decode(cleaned[m.start():])
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and check(obj):
            return obj
    return None


def ask_about_image(path: Path, prompt_template: str, check, runner=subprocess.run, which=shutil.which,
                    timeout: int = 180) -> dict | None:
    """로그인된 Claude(읽기 도구만 허용) → 실패 시 Codex(이미지 첨부)에 이미지에 대해 묻고 JSON을 받는다."""
    path = Path(path).resolve()
    attempts = []
    claude = which("claude")
    if claude:
        attempts.append(([claude, "-p", "--output-format", "text", "--no-session-persistence",
                          "--tools", "Read", "--allowedTools", "Read", "--permission-mode", "dontAsk",
                          "--add-dir", str(path.parent)], prompt_template.format(path=str(path))))
    codex = which("codex")
    if codex:
        attempts.append(([codex, "exec", "--skip-git-repo-check", "-i", str(path), "-"],
                         prompt_template.format(path="(첨부한 이미지)")))
    for cmd, prompt in attempts:
        try:
            res = runner(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                         errors="replace", timeout=timeout, cwd=isolated_dir())
        except (subprocess.TimeoutExpired, OSError):
            continue
        if res.returncode != 0:
            continue
        obj = parse_json_with(res.stdout, check)
        if obj is not None:
            return obj
    return None


def ai_screen(path: Path, runner=subprocess.run, which=shutil.which) -> ScreenResult | None:
    obj = ask_about_image(path, PROMPT, lambda o: isinstance(o.get("has_mark"), bool), runner, which)
    if obj is None:
        return None
    return ScreenResult(Path(path).name, obj["has_mark"], "ai", str(obj.get("reason", "")).strip())


def _hash(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class MarkScreener:
    def __init__(self, cache_path: Path, ai=ai_screen, heuristic=corner_anomaly):
        self.cache_path = Path(cache_path)
        self.ai = ai
        self.heuristic = heuristic

    def _load(self) -> dict:
        if self.cache_path.exists():
            try:
                return json.loads(self.cache_path.read_text(encoding="utf-8"))
            except ValueError:
                return {}
        return {}

    def _save(self, cache: dict) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_path.with_name(self.cache_path.name + ".tmp")
        tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.cache_path)

    def result_for(self, path: Path) -> ScreenResult | None:
        entry = self._load().get(_hash(path))
        if not entry:
            return None
        return ScreenResult(Path(path).name, entry["has_mark"], entry["method"], entry["reason"])

    def screen(self, path: Path) -> ScreenResult:
        path = Path(path)
        cached = self.result_for(path)
        if cached:
            return cached
        result = self.ai(path)
        if result is None:
            flagged, reason = self.heuristic(path)
            result = ScreenResult(path.name, flagged, "heuristic", reason)
        cache = self._load()
        cache[_hash(path)] = asdict(result)
        self._save(cache)
        return result

    def screen_new(self, paths: list[Path]) -> list[ScreenResult]:
        return [self.screen(p) for p in paths]

    def override(self, name: str, has_mark: bool) -> None:
        cache = self._load()
        for entry in cache.values():
            if entry["name"] == name:
                entry.update(has_mark=has_mark, method="manual", reason="사용자가 직접 판정")
        self._save(cache)
