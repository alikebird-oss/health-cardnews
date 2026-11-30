"""/setup 상태 점검 페이지와 토큰 경고 배너."""
from __future__ import annotations

from flask import render_template

from ..setup_check import run_checks
from ..tokens import days_left, load_token_info, needs_warning


def current_token_info(deps):
    return load_token_info(deps.settings.data_dir / "token.json")


def token_warning(deps) -> str | None:
    info = current_token_info(deps)
    if info is None:
        return None
    now = deps.now()
    if needs_warning(info, now):
        return f"인스타 토큰 만료까지 {days_left(info, now)}일 남았습니다. 자동 갱신이 되지 않으면 게시가 멈춥니다."
    return None


def register(app, deps) -> None:
    @app.get("/setup")
    def setup_page():
        results = run_checks(deps.settings, deps.env(), now=deps.now(), pool_size=deps.pool.size(),
                             token_info=current_token_info(deps))
        return render_template("setup.html", results=results)
