"""사진 작업자: 사진형 게시물의 표지 사진을 백그라운드에서 만들고 카드를 다시 그린다.

스레드는 하나뿐이다(사진 생성은 한 번에 하나). 사진을 만든 뒤 저장소에서 게시물을 다시 읽어
사진 필드만 바꾸므로, 그사이 사용자가 고친 글은 덮어쓰지 않는다.
"""
from __future__ import annotations

import queue
import subprocess
import tempfile
import threading
import traceback
from pathlib import Path

from ..imagegen import (PHOTO_CHECK_MARK, PhotoUsage, find_agy, find_codex, generate_photo, is_photo_warning,
                        make_cover_photo, photo_dir, photo_warnings)
from ..models import Post
from ..photo_check import UNCHECKED, redraw_prompt
from ..renderer import render

WORKABLE = ("draft", "approved", "failed")


def merge_photo_fields(dst: Post, src: Post) -> None:
    """src의 사진 관련 필드와 사진 경고만 dst로 복사한다(글은 그대로)."""
    dst.cover_photo, dst.cover_photo_source = src.cover_photo, src.cover_photo_source
    dst.photos_state = src.photos_state
    dst.warnings = ([w for w in dst.warnings if not is_photo_warning(w)]
                    + [w for w in src.warnings if is_photo_warning(w)])


class PhotoWorker:
    def __init__(self, store, settings, pool, today_fn, runner=subprocess.run, exe_fn=find_codex,
                 agy_fn=find_agy, agy_runner=subprocess.run, check=None):
        self.store, self.settings, self.pool = store, settings, pool
        self.today_fn, self.runner, self.exe_fn = today_fn, runner, exe_fn
        self.agy_fn, self.agy_runner = agy_fn, agy_runner
        self.check = check  # 표지 검사 함수(원본 사진, 카드 파일, 게시물) -> 문제 목록 | None. 없으면 검사하지 않는다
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

    def order(self) -> list[str]:
        """차례를 기다리는 게시물 id(만드는 순서대로)."""
        return list(self.queue.queue)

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

    def _problems(self, post: Post) -> list[str] | None:
        """제목까지 얹은 표지를 임시로 그려 검사한다."""
        with tempfile.TemporaryDirectory() as tmp:
            card = render(post, self.pool, self.settings, Path(tmp)).files[0]
            return self.check(photo_dir(self.settings, post.id) / post.cover_photo, Path(card), post)

    def _checked_warnings(self, work: Post) -> list[str]:
        """표지를 검사하고, 문제가 있으면 한 번만 다시 그려 나은 쪽을 남긴다. 남은 문제를 경고로 돌려준다."""
        if self.check is None or work.cover_photo_source == "fallback":
            return []
        problems = self._problems(work)
        if problems is None:
            return [UNCHECKED]
        latest = self._get(work.id)
        exe = self.exe_fn()
        if (problems and work.cover_photo_source == "codex" and exe and latest is not None
                and latest.status in WORKABLE and self.usage.take(self.today_fn())):
            photo = photo_dir(self.settings, work.id) / work.cover_photo
            first = photo.read_bytes()
            if generate_photo(redraw_prompt(work.cover_photo_prompt, problems), photo, exe,
                              self.settings.image_timeout, runner=self.runner):
                again = self._problems(work)
                if again is None or len(again) > len(problems):
                    photo.write_bytes(first)  # 나아졌다고 볼 수 없으면 처음 사진을 쓴다
                else:
                    problems = again
        return [f"{PHOTO_CHECK_MARK} {p}" for p in problems]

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
            checked = self._checked_warnings(work)
            with self.store.lock:
                latest = self._get(post_id)
                if latest is None or latest.status not in WORKABLE:
                    return
                latest.cover_photo, latest.cover_photo_source = work.cover_photo, work.cover_photo_source
                res = render(latest, self.pool, self.settings,
                             Path(self.settings.data_dir) / "images" / latest.id)
                latest.image_files = [str(f) for f in res.files]
                latest.warnings = [w for w in latest.warnings if not is_photo_warning(w)]
                latest.warnings += photo_warnings(latest, limit_hit, self.settings.image_daily_limit) + checked
                latest.photos_state = "done"
                self.store.update(latest)
        finally:
            self._progress.pop(post_id, None)
