"""배경 풀: 사용자가 ChatGPT 앱에서 만들어 폴더에 넣은 글씨 없는 배경 이미지."""
from __future__ import annotations

import json
import os
import random
from pathlib import Path

from PIL import Image

EXTS = {".jpg", ".jpeg", ".png", ".webp"}
MIN_SHORT_SIDE = 768


class BackgroundPool:
    def __init__(self, pool_dir: Path, history_path: Path, screener=None):
        self.pool_dir = Path(pool_dir)
        self.history_path = Path(history_path)
        self.screener = screener

    def _history(self) -> dict:
        if self.history_path.exists():
            return json.loads(self.history_path.read_text(encoding="utf-8"))
        return {"used": [], "excluded": []}

    def _save(self, h: dict) -> None:
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.history_path.with_name(self.history_path.name + ".tmp")
        tmp.write_text(json.dumps(h, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.history_path)

    @staticmethod
    def _usable(path: Path) -> bool:
        try:
            with Image.open(path) as im:
                im.verify()
            with Image.open(path) as im:
                return min(im.size) >= MIN_SHORT_SIDE
        except Exception:
            return False

    def _candidates(self) -> list[Path]:
        if not self.pool_dir.exists():
            return []
        excluded = set(self._history()["excluded"])
        return [p for p in sorted(self.pool_dir.iterdir())
                if p.suffix.lower() in EXTS and p.name not in excluded and self._usable(p)]

    def list_images(self) -> list[Path]:
        out = self._candidates()
        if self.screener is not None:  # 검사가 끝났고 마크가 없는 것만 사용
            results = [(p, self.screener.result_for(p)) for p in out]
            out = [p for p, r in results if r is not None and not r.has_mark]
        return out

    def pending(self) -> list[Path]:
        if self.screener is None:
            return []
        return [p for p in self._candidates() if self.screener.result_for(p) is None]

    def size(self) -> int:
        return len(self.list_images())

    def pick(self, recent: int = 10) -> Path | None:
        images = self.list_images()
        if not images:
            return None
        used = self._history()["used"]
        recent_set = set(used[-recent:])
        fresh = [p for p in images if p.name not in recent_set]
        if fresh:
            return random.choice(fresh)
        order = {name: i for i, name in enumerate(used)}
        return min(images, key=lambda p: order.get(p.name, -1))

    def mark_used(self, name: str) -> None:
        h = self._history()
        if name in h["used"]:
            h["used"].remove(name)
        h["used"].append(name)
        self._save(h)

    def exclude(self, name: str) -> None:
        h = self._history()
        if name not in h["excluded"]:
            h["excluded"].append(name)
        self._save(h)

    def flagged(self) -> list:
        if self.screener is None:
            return []
        results = [self.screener.result_for(p) for p in self._candidates()]
        return [r for r in results if r is not None and r.has_mark]
