"""주제 뱅크: 카테고리 균형, 중복 방지, AI 주제 추천."""
from __future__ import annotations

import difflib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

CATEGORIES = ["음식·영양제", "운동·다이어트", "수면·스트레스·멘탈", "중장년·시니어 건강", "신기한 과학 상식"]
DUP_RATIO = 0.85
_BULLET = re.compile(r"^\s*(\d+\s*[.)]|[-*•·])\s*")


@dataclass
class Topic:
    text: str
    category: str


def _norm(text: str) -> str:
    return re.sub(r"[^\w]", "", text).lower()


class TopicBank:
    def __init__(self, path: Path, seed_path: Path):
        self.path = Path(path)
        self.seed_path = Path(seed_path)

    def _load(self) -> dict:
        if self.path.exists():
            return json.loads(self.path.read_text(encoding="utf-8"))
        seed = yaml.safe_load(self.seed_path.read_text(encoding="utf-8")) or {}
        return {"pool": {c: list(seed.get(c, [])) for c in CATEGORIES}, "used": []}

    def _save(self, state: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    @staticmethod
    def _all_texts(state: dict) -> list[str]:
        return [t for ts in state["pool"].values() for t in ts] + list(state["used"])

    @staticmethod
    def _similar(a: str, b: str) -> bool:
        return difflib.SequenceMatcher(None, _norm(a), _norm(b)).ratio() >= DUP_RATIO

    def is_duplicate(self, text: str) -> bool:
        return any(self._similar(text, t) for t in self._all_texts(self._load()))

    def add_topics(self, category: str, topics: list[str]) -> int:
        state = self._load()
        added = 0
        for t in topics:
            t = t.strip()
            if not t or any(self._similar(t, x) for x in self._all_texts(state)):
                continue
            state["pool"].setdefault(category, []).append(t)
            added += 1
        self._save(state)
        return added

    def next_topics(self, n: int, recent_categories: list[str]) -> list[Topic]:
        state = self._load()
        used = set(state["used"])
        order = sorted(CATEGORIES, key=lambda c: (recent_categories.count(c), CATEGORIES.index(c)))
        queues = {c: [t for t in state["pool"].get(c, []) if t not in used] for c in order}
        picks: list[Topic] = []
        while len(picks) < n and any(queues.values()):
            for c in order:
                if len(picks) >= n:
                    break
                if queues[c]:
                    picks.append(Topic(queues[c].pop(0), c))
        return picks

    def mark_used(self, text: str) -> None:
        state = self._load()
        for ts in state["pool"].values():
            if text in ts:
                ts.remove(text)
        if text not in state["used"]:
            state["used"].append(text)
        self._save(state)

    def pool_size(self, category: str) -> int:
        state = self._load()
        used = set(state["used"])
        return len([t for t in state["pool"].get(category, []) if t not in used])

    def suggest(self, chain, category: str, n: int) -> list[str]:
        prompt = (
            f"한국어 인스타그램 건강 카드뉴스 주제를 '{category}' 카테고리에서 {n}개 제안해줘. "
            "과장·치료 보장 표현 없이, 흥미롭고 사실에 근거한 주제로. 한 줄에 주제 하나만, 설명 없이."
        )
        text, _ = chain.generate(prompt)
        existing = self._all_texts(self._load())
        out: list[str] = []
        for line in text.splitlines():
            t = _BULLET.sub("", line).strip()
            if not t or any(self._similar(t, x) for x in existing + out):
                continue
            out.append(t)
            if len(out) >= n:
                break
        return out
