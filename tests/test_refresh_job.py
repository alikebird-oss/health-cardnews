import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from cardnews import refresh_job
from cardnews.refresh_job import gh_set_secret, load_token_status, run
from cardnews.tokens import TokenError

KST = ZoneInfo("Asia/Seoul")
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=KST)


class Http:
    def __init__(self, ok=True):
        self.ok = ok

    def get(self, url, params=None, timeout=None):
        if self.ok:
            return SimpleNamespace(status_code=200, json=lambda: {"access_token": "NEWTOKEN", "expires_in": 5184000})
        return SimpleNamespace(status_code=400, json=lambda: {"error": {"message": "Session has expired OLDTOKEN"}})


def test_successful_refresh_sets_secret_and_writes_status_without_token(tmp_path):
    sets = []
    status = run("OLDTOKEN", "v27.0", tmp_path / "_token_status.json", lambda n, v: sets.append((n, v)), NOW, http=Http())
    assert sets == [("IG_ACCESS_TOKEN", "NEWTOKEN")]
    assert status["ok"] is True
    data = json.loads((tmp_path / "_token_status.json").read_text(encoding="utf-8"))
    assert datetime.fromisoformat(data["expires_at"]) == NOW + timedelta(seconds=5184000)


def test_failed_refresh_keeps_secret_and_records_error(tmp_path):
    sets = []
    status = run("OLDTOKEN", "v27.0", tmp_path / "s.json", lambda n, v: sets.append((n, v)), NOW, http=Http(ok=False))
    assert sets == [] and status["ok"] is False and "expired" in status["error"]


def test_failed_secret_update_is_recorded_as_failure(tmp_path):
    def boom(n, v):
        raise RuntimeError("gh failed")
    status = run("OLDTOKEN", "v27.0", tmp_path / "s.json", boom, NOW, http=Http())
    assert status["ok"] is False and "gh failed" in status["error"]


def test_status_file_never_contains_token_string(tmp_path):
    for ok in (True, False):
        run("OLDTOKEN", "v27.0", tmp_path / "s.json", lambda n, v: None, NOW, http=Http(ok))
        text = (tmp_path / "s.json").read_text(encoding="utf-8")
        assert "OLDTOKEN" not in text and "NEWTOKEN" not in text


def test_gh_set_secret_passes_value_via_stdin_not_argv():
    calls = []

    def runner(cmd, **kw):
        calls.append((cmd, kw))
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    gh_set_secret("IG_ACCESS_TOKEN", "SECRETVALUE", "me/repo", runner=runner)
    cmd, kw = calls[0]
    assert cmd[:3] == ["gh", "secret", "set"] and "--repo" in cmd and "me/repo" in cmd
    assert "SECRETVALUE" not in " ".join(cmd) and kw["input"] == "SECRETVALUE"


def test_gh_set_secret_failure_message_hides_value():
    def runner(cmd, **kw):
        return SimpleNamespace(returncode=1, stdout="", stderr="bad SECRETVALUE")
    with pytest.raises(RuntimeError) as ei:
        gh_set_secret("X", "SECRETVALUE", "me/repo", runner=runner)
    assert "SECRETVALUE" not in str(ei.value)


def test_main_masks_new_token_in_output(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "settings.yaml").write_text("", encoding="utf-8")
    monkeypatch.setenv("IG_ACCESS_TOKEN", "OLDTOKEN")
    monkeypatch.setenv("GH_TOKEN", "pat")
    monkeypatch.setenv("GITHUB_REPOSITORY", "me/repo")
    monkeypatch.setattr(refresh_job, "refresh_token", lambda t, v, http=None: {"access_token": "NEWTOKEN", "expires_in": 100})
    monkeypatch.setattr(refresh_job, "gh_set_secret", lambda n, v, r, runner=None: None)
    monkeypatch.setattr(refresh_job, "_commit_status", lambda: None)
    refresh_job.main()
    out = capsys.readouterr().out
    assert "::add-mask::NEWTOKEN" in out
    assert out.replace("::add-mask::NEWTOKEN", "").count("NEWTOKEN") == 0


def test_load_token_status_reads_dates_and_flag(tmp_path):
    run("OLD", "v27.0", tmp_path / "s.json", lambda n, v: None, NOW, http=Http())
    info, ok, err = load_token_status(tmp_path / "s.json")
    assert ok is True and err is None and info.expires_at > NOW
    assert load_token_status(tmp_path / "missing.json") == (None, None, None)
