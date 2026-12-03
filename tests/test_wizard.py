import subprocess
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from cardnews.backgrounds import BackgroundPool
from cardnews.config import Settings, load_settings
from cardnews.pipeline import StageTracker
from cardnews.store import Store
from cardnews.topics import TopicBank
from cardnews.web.app import Deps, create_app
from cardnews.wizard import (STEPS, Wizard, WizardState, create_repo, open_console, save_env_value,
                             verify_instagram)

KST = ZoneInfo("Asia/Seoul")
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=KST)


def proc(code=0, out="", err=""):
    return SimpleNamespace(returncode=code, stdout=out, stderr=err)


class Http:
    def __init__(self, ok=True, accounts=None):
        self.ok = ok
        self.accounts = accounts if accounts is not None else [{"id": "17841400000000001", "username": "health_daily"}]

    def get(self, url, params=None, headers=None, timeout=None):
        self.last = (url, dict(params or {}), headers)
        if self.ok:
            return SimpleNamespace(status_code=200, json=lambda: {"data": self.accounts})
        return SimpleNamespace(status_code=400, json=lambda: {"error": {"message": "Invalid OAuth access token"}})


def test_state_resumes_at_first_incomplete_step(tmp_path):
    st = WizardState(tmp_path / "w.json")
    assert st.current() == STEPS[0]
    st.complete("check")
    st.complete("claude")
    assert WizardState(tmp_path / "w.json").current() == "codex"
    assert st.completed() == ["check", "claude"]


def test_open_console_uses_new_console_window():
    calls = []
    open_console(["codex", "login"], popen=lambda cmd, **kw: calls.append((cmd, kw)))
    cmd, kw = calls[0]
    assert cmd == ["codex", "login"]
    assert kw["creationflags"] & getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10)


def test_save_env_value_replaces_only_that_key(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# 주석\nGEMINI_API_KEY=old\nOTHER=1\n", encoding="utf-8")
    save_env_value(env, "GEMINI_API_KEY", "new")
    assert env.read_text(encoding="utf-8") == "# 주석\nGEMINI_API_KEY=new\nOTHER=1\n"
    save_env_value(tmp_path / "fresh.env", "GEMINI_API_KEY", "k")
    assert (tmp_path / "fresh.env").read_text(encoding="utf-8") == "GEMINI_API_KEY=k\n"


def test_create_repo_returns_owner_name():
    calls = []

    def runner(cmd, **kw):
        calls.append(cmd)
        if cmd[:3] == ["gh", "repo", "create"]:
            return proc(0, "https://github.com/me/cardnews\n")
        if cmd[:3] == ["gh", "repo", "view"]:
            return proc(0, "me/cardnews\n")
        return proc(0)
    assert create_repo("cardnews", runner=runner) == "me/cardnews"
    create = [c for c in calls if c[:3] == ["gh", "repo", "create"]][0]
    assert "--public" in create and "--push" in create


def test_create_repo_existing_repo_only_sets_remote():
    calls = []

    def runner(cmd, **kw):
        calls.append(cmd)
        if cmd[:3] == ["gh", "repo", "create"]:
            return proc(1, "", "GraphQL: Name already exists on this account")
        if cmd[:3] == ["gh", "repo", "view"]:
            return proc(0, "me/cardnews\n")
        if cmd[:3] == ["git", "remote", "get-url"]:
            return proc(2, "", "No such remote")
        return proc(0)
    assert create_repo("cardnews", runner=runner) == "me/cardnews"
    assert ["git", "remote", "add", "origin", "https://github.com/me/cardnews.git"] in calls
    assert any(c[:2] == ["git", "push"] for c in calls)


def test_verify_instagram_finds_account_id_and_username_from_token_alone():
    http = Http()
    assert verify_instagram("TOKEN", "v27.0", http=http) == ("17841400000000001", "health_daily")
    url, params, headers = http.last
    assert url == "https://graph.facebook.com/v27.0/me/assigned_instagram_accounts"
    assert params == {"fields": "id,username"} and headers["Authorization"] == "Bearer TOKEN"


def test_verify_instagram_picks_requested_username_when_several_accounts():
    http = Http(accounts=[{"id": "1", "username": "a_channel"}, {"id": "2", "username": "body_facts.zip"}])
    assert verify_instagram("T", "v27.0", http=http, username="@body_facts.zip") == ("2", "body_facts.zip")


def test_verify_instagram_several_accounts_without_username_lists_them():
    http = Http(accounts=[{"id": "1", "username": "a_channel"}, {"id": "2", "username": "b_channel"}])
    with pytest.raises(ValueError) as ei:
        verify_instagram("T", "v27.0", http=http)
    assert "a_channel" in str(ei.value) and "b_channel" in str(ei.value)


def test_verify_instagram_no_account_shows_tester_hint():
    with pytest.raises(ValueError, match="테스터"):
        verify_instagram("T", "v27.0", http=Http(accounts=[]))


def test_verify_instagram_bad_token_shows_korean_error():
    with pytest.raises(ValueError) as ei:
        verify_instagram("TOKEN", "v27.0", http=Http(ok=False))
    assert "토큰" in str(ei.value) and "TOKEN" not in str(ei.value).replace("토큰", "")


@pytest.fixture
def app_ctx(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "settings.yaml").write_text('daily_cap: 8\ngithub_repo: ""\n', encoding="utf-8")
    s = Settings(data_dir=tmp_path / "data", pool_dir=tmp_path / "bg")
    (tmp_path / "bg").mkdir()
    seed = tmp_path / "seed.yaml"
    seed.write_text("{}", encoding="utf-8")
    secrets, consoles, runs = {}, [], []

    def runner(cmd, **kw):
        runs.append(cmd)
        if cmd[:3] == ["gh", "repo", "create"]:
            return proc(0, "https://github.com/me/cardnews\n")
        if cmd[:3] == ["gh", "repo", "view"]:
            return proc(0, "me/cardnews\n")
        return proc(0)

    wiz = Wizard(settings_path=tmp_path / "settings.yaml", env_path=tmp_path / ".env",
                 state=WizardState(tmp_path / "data" / "wizard.json"), runner=runner,
                 popen=lambda cmd, **kw: consoles.append(cmd), http=Http(),
                 which=lambda n: None if n == "gh_missing" else f"C:/bin/{n}.exe",
                 set_secret=lambda name, value, repo: secrets.__setitem__(name, (value, repo)),
                 engine_check=lambda name: (True, "응답 확인"), open_folder=lambda p: consoles.append(["open", str(p)]))
    deps = Deps(settings=s, store=Store(s.data_dir / "posts.json"), bank=TopicBank(s.data_dir / "t.json", seed),
                chain_factory=lambda: None, pool=BackgroundPool(tmp_path / "bg", s.data_dir / "bg.json"),
                tracker=StageTracker(s.data_dir / "p.json"), now=lambda: NOW, wizard=wiz)
    return SimpleNamespace(client=create_app(deps).test_client(), wiz=wiz, secrets=secrets, consoles=consoles,
                           runs=runs, root=tmp_path, deps=deps)


def test_wizard_page_shows_current_step(app_ctx):
    html = app_ctx.client.get("/wizard").get_data(as_text=True)
    assert "프로그램 점검" in html


def test_claude_step_login_button_opens_console_and_recheck_completes(app_ctx):
    c = app_ctx.client
    c.post("/wizard/claude", data={"action": "login"})
    assert app_ctx.consoles[0][0].endswith("claude.exe")
    c.post("/wizard/claude", data={"action": "check"})
    assert "claude" in app_ctx.wiz.state.completed()


def test_gemini_step_saves_key_to_env_or_can_be_skipped(app_ctx):
    c = app_ctx.client
    c.post("/wizard/gemini", data={"action": "skip"})
    assert "gemini" in app_ctx.wiz.state.completed()
    c.post("/wizard/gemini", data={"action": "save", "key": "AIzaKEY"})
    assert "GEMINI_API_KEY=AIzaKEY" in (app_ctx.root / ".env").read_text(encoding="utf-8")


def test_github_step_creates_repo_and_updates_settings(app_ctx):
    app_ctx.client.post("/wizard/github", data={"action": "create", "name": "cardnews"})
    assert load_settings(app_ctx.root / "settings.yaml").github_repo == "me/cardnews"
    assert "github" in app_ctx.wiz.state.completed()


def test_github_step_shows_install_hint_when_gh_missing(app_ctx):
    app_ctx.wiz.which = lambda n: None
    html = app_ctx.client.get("/wizard?step=github").get_data(as_text=True)
    assert "GitHub CLI" in html and "설치" in html


def test_instagram_step_token_only_registers_two_secrets_and_writes_no_file(app_ctx):
    (app_ctx.root / "settings.yaml").write_text('github_repo: "me/cardnews"\n', encoding="utf-8")
    r = app_ctx.client.post("/wizard/instagram", data={"ig_token": "IGTOKEN_SECRET"}, follow_redirects=True)
    assert "health_daily" in r.get_data(as_text=True)
    assert set(app_ctx.secrets) == {"IG_USER_ID", "IG_ACCESS_TOKEN"}
    assert app_ctx.secrets["IG_USER_ID"] == ("17841400000000001", "me/cardnews")
    assert app_ctx.secrets["IG_ACCESS_TOKEN"] == ("IGTOKEN_SECRET", "me/cardnews")
    for f in app_ctx.root.rglob("*"):
        if f.is_file():
            assert b"IGTOKEN_SECRET" not in f.read_bytes(), f
    assert (app_ctx.root / "data" / "token.json").exists()


def test_instagram_step_records_no_expiry_for_system_user_token(app_ctx):
    from datetime import timedelta
    from cardnews.tokens import days_left, load_token_info, needs_warning
    (app_ctx.root / "settings.yaml").write_text('github_repo: "me/cardnews"\n', encoding="utf-8")
    app_ctx.client.post("/wizard/instagram", data={"ig_token": "T"})
    info = load_token_info(app_ctx.deps.settings.data_dir / "token.json")
    assert days_left(info, NOW) > 3000 and not needs_warning(info, NOW)


def test_instagram_step_requires_github_first(app_ctx):
    r = app_ctx.client.post("/wizard/instagram", data={"ig_token": "t"})
    assert r.status_code == 400 and "GitHub" in r.get_data(as_text=True)
    assert app_ctx.secrets == {}


def test_backgrounds_step_opens_folder(app_ctx):
    app_ctx.client.post("/wizard/backgrounds", data={"action": "open"})
    assert app_ctx.consoles[-1][0] == "open"


def test_done_step_runs_all_checks(app_ctx):
    html = app_ctx.client.get("/wizard?step=done").get_data(as_text=True)
    assert "한글 폰트" in html and "GitHub 저장소" in html


def test_search_step_verifies_and_stores_token_in_keyring_only(app_ctx):
    stored = {}
    app_ctx.wiz.secret_set = lambda name, value: stored.__setitem__(name, value)
    checked = []
    app_ctx.wiz.discovery_check = lambda ig_id, token, username: checked.append((ig_id, token, username)) or 7
    r = app_ctx.client.post("/wizard/search", data={"action": "save", "search_ig_user_id": "1784",
                                                    "fb_token": "FB_SECRET_TOKEN", "own_username": "@my_health",
                                                    "competitors": "health_kr, daily.health"},
                            follow_redirects=True)
    assert checked == [("1784", "FB_SECRET_TOKEN", "my_health")]
    assert stored == {"fb_token": "FB_SECRET_TOKEN"}
    s = load_settings(app_ctx.root / "settings.yaml")
    assert s.search_ig_user_id == "1784" and s.competitors == ["health_kr", "daily.health"]
    assert "search" in app_ctx.wiz.state.completed()
    for f in app_ctx.root.rglob("*"):
        if f.is_file():
            assert b"FB_SECRET_TOKEN" not in f.read_bytes(), f
    assert "검색 연결" in r.get_data(as_text=True)


def test_search_step_bad_token_shows_error_and_stores_nothing(app_ctx):
    stored = {}
    app_ctx.wiz.secret_set = lambda name, value: stored.__setitem__(name, value)

    def bad(ig_id, token, username):
        raise ValueError("검색 실패: Invalid OAuth access token")
    app_ctx.wiz.discovery_check = bad
    r = app_ctx.client.post("/wizard/search", data={"action": "save", "search_ig_user_id": "1", "fb_token": "T",
                                                    "own_username": "me", "competitors": ""})
    assert r.status_code == 400 and "검색 실패" in r.get_data(as_text=True)
    assert stored == {}


def test_search_step_can_be_skipped(app_ctx):
    app_ctx.client.post("/wizard/search", data={"action": "skip"})
    assert "search" in app_ctx.wiz.state.completed()


def test_default_secret_exists_reads_gh_secret_list():
    from cardnews.wizard import default_secret_exists
    runner = lambda cmd, **kw: SimpleNamespace(returncode=0, stdout="GH_SECRETS_PAT\t2026-12-02T12:44:18Z\n", stderr="")
    assert default_secret_exists("GH_SECRETS_PAT", "me/repo", runner=runner) is True
    assert default_secret_exists("IG_ACCESS_TOKEN", "me/repo", runner=runner) is False
