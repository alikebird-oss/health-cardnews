"""Claude 로그인 지켜보기: 끝났거나 곧 끝나면 화면에 알리고, 다시 로그인하면 알아챈다."""
from __future__ import annotations

import json
import subprocess
import threading
import time
from datetime import datetime

WARN_DAYS = 5
FRESH = 120  # 초. 이보다 오래된 결과면 화면을 열 때 다시 확인한다
FRESH_WAITING = 4  # 로그인 창을 연 뒤에는 자주 확인한다
GIVE_UP = 600  # 로그인 창을 열고 이만큼 지나면 기다리는 표시를 거둔다


def read_claude_status(exe: str, runner=subprocess.run) -> dict | None:
    """`claude auth status` 결과. 확인할 수 없으면 None(모르는 것을 끝났다고 알리지 않는다)."""
    from ..engines import isolated_dir
    try:
        res = runner([exe, "auth", "status"], capture_output=True, text=True, encoding="utf-8",
                     errors="replace", timeout=30, cwd=isolated_dir(), stdin=subprocess.DEVNULL,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        d = json.loads(res.stdout)  # 로그인이 끝났으면 종료 코드가 1이어도 내용은 나온다
        return d if isinstance(d, dict) and isinstance(d.get("loggedIn"), bool) else None
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return None


def _when(t: datetime) -> str:
    hour = t.hour % 12 or 12
    return f"{t.month}월 {t.day}일 {'오전' if t.hour < 12 else '오후'} {hour}시" + (f" {t.minute}분" if t.minute else "")


class LoginWatch:
    def __init__(self, reader, now, tz, clock=time.monotonic):
        self.reader, self.now, self.tz, self.clock = reader, now, tz, clock
        self._lock = threading.Lock()
        self._status: dict | None = None
        self._at: float | None = None
        self._thread: threading.Thread | None = None
        self._opened: float | None = None  # 로그인 창을 연 때
        self._before: dict | None = None

    def refresh(self, wait: float = 0, force: bool = False) -> None:
        """오래된 결과면 뒤에서 다시 확인한다. 아직 결과가 없을 때만 잠깐 기다린다."""
        if self.reader is None:
            return
        with self._lock:
            old = FRESH if self._opened is None else FRESH_WAITING
            stale = force or self._at is None or self.clock() - self._at > old
            if stale and (self._thread is None or not self._thread.is_alive()):
                self._thread = threading.Thread(target=self._read, daemon=True)
                self._thread.start()
            thread = self._thread
        if thread is not None and (force or self._at is None):
            thread.join(wait)

    def _read(self) -> None:
        status = self.reader()
        with self._lock:
            self._status, self._at = status, self.clock()
            if self._opened is not None and status and status["loggedIn"] and (
                    not (self._before or {}).get("loggedIn")
                    or status.get("loginExpiresAt") != self._before.get("loginExpiresAt")):
                self._opened = None

    def opened(self) -> None:
        with self._lock:
            self._opened, self._before = self.clock(), self._status

    def waiting(self) -> bool:
        with self._lock:
            if self._opened is not None and self.clock() - self._opened > GIVE_UP:
                self._opened = None
            return self._opened is not None

    def warning(self) -> dict | None:
        """{'ended': 끝났는지, 'text': 안내} 또는 알릴 것이 없으면 None."""
        s = self._status
        if not s:
            return None
        ended = {"ended": True, "text": "Claude 로그인이 끝나서 새 글을 만들거나 고칠 수 없어요. 이미 예약해 보낸 글은 그대로 올라가요."}
        if not s["loggedIn"]:
            return ended
        try:
            end = datetime.fromisoformat(s["loginExpiresAt"].replace("Z", "+00:00")).astimezone(self.tz)
        except (KeyError, AttributeError, ValueError):
            return None
        left = end - self.now()
        if left.total_seconds() <= 0:
            return ended
        if left.days >= WARN_DAYS:
            return None
        days = (end.date() - self.now().astimezone(self.tz).date()).days
        return {"ended": False, "text": f"Claude 로그인이 {'오늘' if days == 0 else f'{days}일 뒤'}({_when(end)})에 끝나요. "
                                        "미리 다시 로그인해 두면 글 만들기가 멈추지 않아요."}
