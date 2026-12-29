"""경고 고치기 작업자: 글 경고를 뒤에서 하나씩 고친다. 그동안 화면은 막히지 않는다.

고치는 사이 사용자가 글을 바꾸거나 승인·버리기를 했으면 AI가 고친 것은 버리고 사용자의 글을 지킨다.
"""
from __future__ import annotations

import threading
import traceback

from ..autofix import fix_post
from ..engines import AllEnginesFailed
from ..imagegen import is_photo_warning
from .photo_worker import merge_photo_fields

NO_ANSWER = "⚠ AI가 응답하지 않아 경고를 고치지 못했습니다. '연결 설정'에서 Claude 로그인을 확인하거나, 잠시 뒤 다시 눌러 주세요."
ALL_FIXED = "✅ 경고를 모두 고쳤습니다. 고친 글을 읽어 보고 승인해 주세요."
KEPT_YOURS = "그사이 글이 바뀌어서 AI가 고친 내용은 넣지 않았습니다. 필요하면 다시 눌러 주세요."


def text_warnings(post) -> list[str]:
    return [w for w in post.warnings if not is_photo_warning(w)]


def _text(post) -> tuple:
    return post.title, post.caption, list(post.points), [(c.heading, c.body) for c in post.cards]


class TextFixer:
    def __init__(self, store, chain_factory, rerender, extra_check=None):
        self.store, self.chain_factory, self.rerender, self.extra_check = store, chain_factory, rerender, extra_check
        self._lock = threading.Lock()
        self._waiting: list[str] = []  # 맨 앞이 지금 고치는 글
        self._results: dict[str, str] = {}
        self._thread: threading.Thread | None = None

    def enqueue(self, post_id: str) -> bool:
        with self._lock:
            self._results.pop(post_id, None)
            if post_id in self._waiting:
                return False
            self._waiting.append(post_id)
            if len(self._waiting) == 1:
                self._thread = threading.Thread(target=self._loop, daemon=True)
                self._thread.start()
            return True

    def order(self) -> list[str]:
        with self._lock:
            return list(self._waiting)

    def result(self, post_id: str) -> str:
        return self._results.get(post_id, "")

    def forget(self, post_id: str) -> None:
        self._results.pop(post_id, None)

    def join(self, timeout: float = 30) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _loop(self) -> None:
        while True:
            with self._lock:
                post_id = self._waiting[0]
            try:
                message = self._fix(post_id)
            except Exception:  # 한 글이 실패해도 다음 글은 계속 고친다
                traceback.print_exc()
                message = "⚠ 경고를 고치다가 문제가 생겼습니다. 잠시 뒤 다시 눌러 주세요."
            with self._lock:
                self._results[post_id] = message
                self._waiting.pop(0)
                if not self._waiting:
                    return

    def _fix(self, post_id: str) -> str:
        post = self.store.get(post_id)
        if post.status != "draft":
            return ""
        before = _text(post)
        try:
            _, rounds = fix_post(self.chain_factory(), post, extra_check=self.extra_check)
        except AllEnginesFailed:
            return NO_ANSWER
        left = len(text_warnings(post))
        with self.store.lock:
            latest = self.store.get(post_id)
            if latest.status != "draft" or _text(latest) != before:
                return KEPT_YOURS
            merge_photo_fields(post, latest)  # 고치는 사이 나온 사진은 그대로 둔다
            for name in ("title", "caption", "points", "cards", "warnings"):
                setattr(latest, name, getattr(post, name))
            self.rerender(latest)
            self.store.update(latest)
        if not left:
            return ALL_FIXED
        return f"⚠ {rounds}번 고쳤지만 경고가 {left}개 남았습니다. 한 번 더 누르거나 '글 고치기'에서 직접 다듬어 주세요."
