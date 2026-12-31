import json
from datetime import timedelta
from types import SimpleNamespace as NS

import pytest

from cardnews.engines import AllEnginesFailed, ClaudeCliEngine, EngineChain
from cardnews.web.app import create_app
from cardnews.web.login_watch import LoginWatch, read_claude_status
from tests.test_web import NOW, ctx  # noqa: F401

EXPIRED = ("Failed to authenticate: this login reached its time limit and cannot be renewed. "
           "Run `claude auth login` to sign in again")


def status(days=None, logged_in=True):
    end = (NOW + timedelta(days=days)).isoformat() if days is not None else None
    return {"loggedIn": logged_in, "loginExpiresAt": end}


def client(deps, state):
    opened = []
    deps.login_status = lambda: state["now"]
    deps.open_login = lambda: opened.append(1)
    app = create_app(deps)
    return app.test_client(), app.config["LOGIN_WATCH"], opened


def test_expired_login_gives_plain_korean_message():
    eng = ClaudeCliEngine(runner=lambda *a, **k: NS(returncode=1, stdout=EXPIRED, stderr=""), exe="claude")
    with pytest.raises(AllEnginesFailed) as e:
        EngineChain([eng]).generate("글")
    assert "Claude 로그인이 끝나서" in str(e.value) and "authenticate" not in str(e.value)


def test_status_is_read_even_when_logged_out_and_unknown_is_none():
    out = lambda text: (lambda *a, **k: NS(returncode=1, stdout=text, stderr=""))  # noqa: E731
    assert read_claude_status("c", out(json.dumps({"loggedIn": False})))["loggedIn"] is False
    assert read_claude_status("c", out("이상한 글")) is None
    assert read_claude_status("c", out("[]")) is None


@pytest.mark.parametrize("state,shown,ended", [
    (status(29), False, None), (status(6), False, None), (status(3), True, False), (status(-1), True, True),
    (status(logged_in=False), True, True), (status(), False, None), (None, False, None)])
def test_warning_only_when_near_or_ended(state, shown, ended):
    from zoneinfo import ZoneInfo
    w = LoginWatch(lambda: state, lambda: NOW, ZoneInfo("Asia/Seoul"))
    w.refresh(wait=5)
    assert bool(w.warning()) == shown and (not shown or w.warning()["ended"] == ended)


def test_login_button_waits_and_disappears_after_signing_in(ctx):
    state = {"now": status(logged_in=False)}
    c, watch, opened = client(ctx[0], state)
    assert "Claude 로그인이 끝나서" in c.get("/").get_data(as_text=True)
    page = c.post("/claude-login", follow_redirects=True).get_data(as_text=True)
    assert opened == [1] and 'data-wait="login"' in page
    assert "login" in c.get("/waiting").get_json()
    state["now"] = status(30)
    watch.refresh(wait=5, force=True)
    assert "login" not in c.get("/waiting").get_json()
    assert "/claude-login" not in c.get("/").get_data(as_text=True)


def test_early_login_waits_for_new_end_date_and_gives_up_after_a_while(ctx):
    state = {"now": status(2)}
    c, watch, _ = client(ctx[0], state)
    assert "2일 뒤" in c.get("/").get_data(as_text=True)
    c.post("/claude-login")
    watch.refresh(wait=5, force=True)
    assert watch.waiting()  # 아직 옛 로그인 그대로
    watch._opened -= 601
    assert not watch.waiting()


def test_error_page_has_login_button(ctx):
    from cardnews.web.app import UserError
    c, _, _ = client(ctx[0], {"now": status(30)})
    app = c.application
    with app.test_request_context():
        html, code = app.handle_user_exception(UserError("Claude 로그인이 끝나서 글을 쓸 수 없어요."))
        assert code == 400 and 'action="/claude-login"' in html
        assert 'action="/claude-login"' not in app.handle_user_exception(UserError("다른 문제"))[0]
