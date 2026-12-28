"""data/posts.json 저장소. 쓰기는 임시 파일 + os.replace로 원자적으로."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from .models import Post, check_transition


class StoreError(Exception):
    pass


def _replace(tmp: Path, path: Path, tries: int = 40) -> None:
    """Windows는 다른 프로그램(백신 등)이 읽는 중인 파일을 못 바꾸게 막는다. 잠깐씩 기다리며 다시 해 본다(약 2초)."""
    for left in range(tries, 0, -1):
        try:
            return os.replace(tmp, path)
        except PermissionError:
            if left == 1:
                raise
            time.sleep(0.05)


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.RLock()  # 사진 작업자 스레드와 화면 요청이 동시에 읽고 쓰지 않게

    def _load(self) -> dict[str, dict]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise StoreError(f"{self.path} 파일이 손상되었습니다: {e}") from e
        return {d["id"]: d for d in data}

    def _save(self, posts: dict[str, dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(list(posts.values()), ensure_ascii=False, indent=2), encoding="utf-8")
        _replace(tmp, self.path)

    def add(self, post: Post) -> None:
        with self.lock:
            posts = self._load()
            if post.id in posts:
                raise ValueError(f"이미 있는 게시물 id입니다: {post.id}")
            posts[post.id] = post.to_dict()
            self._save(posts)

    def get(self, id: str) -> Post:
        with self.lock:
            posts = self._load()
        if id not in posts:
            raise KeyError(id)
        return Post.from_dict(posts[id])

    def update(self, post: Post) -> None:
        with self.lock:
            posts = self._load()
            if post.id not in posts:
                raise KeyError(post.id)
            posts[post.id] = post.to_dict()
            self._save(posts)

    def list(self, status: str | None = None) -> list[Post]:
        with self.lock:
            posts = self._load()
        return [Post.from_dict(d) for d in posts.values()
                if status is None or d["status"] == status]

    def transition(self, id: str, new_status: str) -> Post:
        with self.lock:
            return self._transition(id, new_status)

    def _transition(self, id: str, new_status: str) -> Post:
        post = self.get(id)
        check_transition(post.status, new_status)
        if post.status == "failed" and new_status == "approved":
            post.attempts += 1  # 다시 올리기: 클라우드의 이전 실패 결과보다 새 시도임을 표시
        post.status = new_status
        self.update(post)
        return post
