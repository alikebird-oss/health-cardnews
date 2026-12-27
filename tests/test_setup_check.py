from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from cardnews.config import Settings
from cardnews.setup_check import CheckResult, run_checks
from cardnews.tokens import TokenInfo

KST = ZoneInfo("Asia/Seoul")
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=KST)


def ok_runner(cmd, **kw):
    return SimpleNamespace(returncode=0, stdout="https://github.com/me/repo.git\n", stderr="")


def by_name(results):
    return {r.name: r for r in results}


def test_run_checks_reports_missing_claude_with_korean_hint():
    which = lambda n: None if n == "claude" else f"C:/bin/{n}.exe"
    r = by_name(run_checks(Settings(github_repo="me/repo"), env={}, which=which, runner=ok_runner, now=NOW,
                           pool_size=20, token_info=TokenInfo(NOW, NOW + timedelta(days=50))))
    assert r["Claude 로그인"].ok is False
    assert "설치" in r["Claude 로그인"].hint or "로그인" in r["Claude 로그인"].hint


def test_run_checks_all_ok_with_fakes():
    results = run_checks(Settings(github_repo="me/repo"), env={"GEMINI_API_KEY": "k"},
                         which=lambda n: f"C:/bin/{n}.exe", runner=ok_runner, now=NOW, pool_size=20,
                         token_info=TokenInfo(NOW, NOW + timedelta(days=50)))
    assert all(isinstance(r, CheckResult) for r in results)
    bad = [r.name for r in results if not r.ok]
    assert bad == [], bad


def test_run_checks_flags_small_pool_missing_repo_and_expiring_token():
    r = by_name(run_checks(Settings(), env={}, which=lambda n: f"C:/bin/{n}.exe", runner=ok_runner, now=NOW,
                           pool_size=2, token_info=TokenInfo(NOW, NOW + timedelta(days=5))))
    assert not r["배경 풀"].ok and "2장" in r["배경 풀"].hint
    assert not r["GitHub 저장소"].ok
    assert not r["인스타 토큰"].ok and "5" in r["인스타 토큰"].hint


def test_gemini_key_is_optional():
    r = by_name(run_checks(Settings(github_repo="me/repo"), env={}, which=lambda n: f"C:/bin/{n}.exe",
                           runner=ok_runner, now=NOW, pool_size=20, token_info=TokenInfo(NOW, NOW + timedelta(days=50))))
    assert r["Gemini 키(선택)"].ok
