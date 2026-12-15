"""사진 작업자: 사진형 게시물의 표지 사진을 백그라운드에서 만들고 카드를 다시 그린다.

스레드는 하나뿐이다(사진 생성은 한 번에 하나). 사진을 만든 뒤 저장소에서 게시물을 다시 읽어
사진 필드만 바꾸므로, 그사이 사용자가 고친 글은 덮어쓰지 않는다.
"""
from __future__ import annotations

import queue
import subprocess
import threading
import traceback
from pathlib import Path

from ..imagegen import PhotoUsage, find_agy, find_codex, make_cover_photo, photo_warnings
from ..models import Post
from ..renderer import render

WORKABLE = ("draft", "approved", "failed")
PHOTO_WARNING_MARKS = ("대체 사진을 썼습니다", "오늘 사진 한도")


def merge_photo_fields(dst: Post, src: Post) -> None:
    """src의 사진 관련 필드만 dst로 복사한다(글은 그대로)."""
    dst.cover_photo, dst.cover_photo_source = src.cover_photo, src.cover_photo_source
    dst.photos_state = src.photos_state


class PhotoWorker:
    def __init__(self, store, settings, pool, today_fn, runner=subprocess.run, exe_fn=find_codex,
                 agy_fn=find_agy, agy_runner=subprocess.run):
        self.store, self.settings, self.pool = store, settings, pool
        self.today_fn, self.runner, self.exe_fn = today_fn, runner, exe_fn
        self.agy_fn, self.agy_runner = agy_fn, agy_runner
        self.brain, self.settle = None, 30  # agy 그림 폴더(None=기본), 그림을 기다리는 초
        self.queue: queue.Queue = queue.Queue()
        self.usage = PhotoUsage(Path(settings.data_dir) / "photo_usage.json", settings.image_daily_limit)
        self._progress: dict[str, tuple[int, int]] = {}
        self._thread: threading.Thread | None = None

    def enqueue(self, post_id: str) -> None:
        self.queue.put(post_id)

    def resume_pending(self) -> None:
        for p in self.store.list():
            if p.photos_state in ("pending", "running") and p.status in WORKABLE:
                self.enqueue(p.id)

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
            post_id = self.queue.get()
            try:
                self.process(post_id)
            except Exception:  # 한 게시물이 실패해도 작업자는 계속 돈다
                traceback.print_exc()
                self._progress.pop(post_id, None)

    def _get(self, post_id: str) -> Post | None:
        try:
            return self.store.get(post_id)
        except KeyError:
            return None

    def process(self, post_id: str) -> None:
        with self.store.lock:
            post = self._get(post_id)
            if post is None or post.status not in WORKABLE or not post.is_photo_post:
                return
            post.photos_state = "running"
            self.store.update(post)
        self._progress[post_id] = (0, 1)
        try:
            work = Post.from_dict(post.to_dict())
            limit_hit = make_cover_photo(work, self.settings, self.pool, self.usage, self.today_fn(),
                                         self.exe_fn(), runner=self.runner, agy=self.agy_fn(),
                                         agy_runner=self.agy_runner, brain=self.brain, settle=self.settle)
            with self.store.lock:
                latest = self._get(post_id)
                if latest is None or latest.status not in WORKABLE:
                    return
                latest.cover_photo, latest.cover_photo_source = work.cover_photo, work.cover_photo_source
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
