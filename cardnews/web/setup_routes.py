"""/setup 상태 점검 페이지와 토큰 경고 배너."""
from __future__ import annotations

from pathlib import Path

from flask import render_template

from ..refresh_job import STATUS_NAME, load_token_status
from ..setup_check import run_checks
from ..tokens import days_left, load_token_info, needs_warning


def current_token_info(deps):
    """마법사가 저장한 날짜(data/token.json)와 클라우드 갱신 결과 중 더 최근 것을 쓴다."""
    local = load_token_info(deps.settings.data_dir / "token.json")
    cloud, _, _ = load_token_status(Path(deps.settings.publish_dir) / STATUS_NAME)
    candidates = [i for i in (local, cloud) if i is not None]
    return max(candidates, key=lambda i: i.expires_at) if candidates else None


def token_warning(deps) -> str | None:
    now = deps.now()
    _, ok, error = load_token_status(Path(deps.settings.publish_dir) / STATUS_NAME)
    info = current_token_info(deps)
    if ok is False:
        left = f" 만료까지 {days_left(info, now)}일 남았습니다." if info else ""
        return f"인스타 토큰 자동 갱신 실패: {error}.{left}"
    if info is not None and needs_warning(info, now):
        return f"인스타 토큰 만료까지 {days_left(info, now)}일 남았습니다. 자동 갱신이 되지 않으면 게시가 멈춥니다."
    return None


def register(app, deps) -> None:
    @app.get("/setup")
    def setup_page():
        results = run_checks(deps.settings, deps.env(), now=deps.now(), pool_size=deps.pool.size(),
                             token_info=current_token_info(deps))
        return render_template("setup.html", results=results)
