"""사진 작업자: 사진형 게시물의 사진을 백그라운드에서 한 장씩 만들고 카드를 다시 그린다.

스레드는 하나뿐이다(사진 생성은 한 번에 하나). 매 장마다 저장소에서 게시물을 다시 읽어
사진 필드만 바꾸므로, 그사이 사용자가 고친 글은 덮어쓰지 않는다.
"""
from __future__ import annotations

import queue
import subprocess
import threading
import traceback
from pathlib import Path

from ..imagegen import PhotoUsage, find_codex, make_slot_photo, photo_warnings
from ..models import Post
from ..renderer import render

WORKABLE = ("draft", "approved", "failed")
PHOTO_WARNING_MARKS = ("대체 사진을 썼습니다", "오늘 사진 한도")


def merge_photo_fields(dst: Post, src: Post) -> None:
    """src의 사진 관련 필드만 dst로 복사한다(글은 그대로)."""
    dst.cover_photo, dst.cover_photo_source = src.cover_photo, src.cover_photo_source
    dst.photos_state = src.photos_state
    for d, s in zip(dst.cards, src.cards):
        d.photo, d.photo_source = s.photo, s.photo_source


def _copy_slot(dst: Post, src: Post, slot: int) -> None:
    if slot == 0:
        dst.cover_photo, dst.cover_photo_source = src.cover_photo, src.cover_photo_source
    elif slot <= len(dst.cards) and slot <= len(src.cards):
        d, s = dst.cards[slot - 1], src.cards[slot - 1]
        d.photo, d.photo_source = s.photo, s.photo_source


class PhotoWorker:
    def __init__(self, store, settings, pool, today_fn, runner=subprocess.run, exe_fn=find_codex):
        self.store, self.settings, self.pool = store, settings, pool
        self.today_fn, self.runner, self.exe_fn = today_fn, runner, exe_fn
        self.queue: queue.Queue = queue.Queue()
        self.usage = PhotoUsage(Path(settings.data_dir) / "photo_usage.json", settings.image_daily_limit)
        self._progress: dict[str, tuple[int, int]] = {}
        self._thread: threading.Thread | None = None

    def enqueue(self, post_id: str, slot: int | None = None) -> None:
        self.queue.put((post_id, slot))

    def resume_pending(self) -> None:
        for p in self.store.list():
            if p.photos_state in ("pending", "running") and p.status in WORKABLE:
                self.enqueue(p.id, None)

    def progress(self, post_id: str) -> tuple[int, int] | None:
        return self._progress.get(post_id)

    def start(self) -> None:
        if self._thread is not None:
            return
        self.resume_pending()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while True:
            post_id, slot = self.queue.get()
            try:
                self.process(post_id, slot)
            except Exception:  # 한 게시물이 실패해도 작업자는 계속 돈다
                traceback.print_exc()
                self._progress.pop(post_id, None)

    def _get(self, post_id: str) -> Post | None:
        try:
            return self.store.get(post_id)
        except KeyError:
            return None

    def process(self, post_id: str, slot: int | None) -> None:
        with self.store.lock:
            post = self._get(post_id)
            if post is None or post.status not in WORKABLE or not post.is_photo_post:
                return
            post.photos_state = "running"
            self.store.update(post)
        slots = [slot] if slot is not None else list(range(len(post.cards) + 1))
        exe = self.exe_fn()
        limit_hit = False
        self._progress[post_id] = (0, len(slots))
        try:
            for k, s in enumerate(slots):
                current = self._get(post_id)
                if current is None or current.status not in WORKABLE:
                    return
                if s > len(current.cards):
                    continue
                work = Post.from_dict(current.to_dict())
                limit_hit |= make_slot_photo(work, s, self.settings, self.pool, self.usage, self.today_fn(),
                                             exe, runner=self.runner)
                with self.store.lock:
                    latest = self._get(post_id)
                    if latest is None or latest.status not in WORKABLE:
                        return
                    _copy_slot(latest, work, s)
                    self.store.update(latest)
                self._progress[post_id] = (k + 1, len(slots))
            with self.store.lock:
                latest = self._get(post_id)
                if latest is None or latest.status not in WORKABLE:
                    return
                res = render(latest, self.pool, self.settings,
                             Path(self.settings.data_dir) / "images" / latest.id)
                latest.image_files = [str(f) for f in res.files]
                latest.warnings = [w for w in latest.warnings
                                   if not any(m in w for m in PHOTO_WARNING_MARKS)]
                latest.warnings += photo_warnings(latest, limit_hit, self.settings.image_daily_limit)
                latest.photos_state = "done"
                self.store.update(latest)
        finally:
            self._progress.pop(post_id, None)
