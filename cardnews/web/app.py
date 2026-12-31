"""승인 화면 (Flask). 실행: python -m cardnews.web.app"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import socket
import threading
import time
import webbrowser
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta  # noqa: F401
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, send_file, url_for

from ..caption import paragraphs
from ..engines import AllEnginesFailed
from ..imagegen import is_photo_warning
from ..models import Card, InvalidTransition
from ..pipeline import (STAGE_LABELS, STAGES, assign_slots, generate_batch, make_post_from_reference,
                        pipeline_status)
from ..renderer import render
from ..safety import DISCLAIMER, run_safety, tidy_caption
from ..setup_check import MIN_POOL
from .login_watch import LoginWatch, read_claude_status
from .text_fixer import TextFixer, text_warnings
from . import setup_routes, wizard_routes

ACTIVE = ("approved", "publishing", "published")
PUBLISHED_SHOWN = timedelta(days=1)  # 올라간 글은 하루만 화면에 보인다(기록은 그대로 남는다)
PORT = 5000
REFRESH_EVERY = 60  # 초. 화면을 열 때 게시 결과를 다시 물어보는 최소 간격


@dataclass
class Deps:
    settings: Any
    store: Any
    bank: Any
    chain_factory: Callable[[], Any]
    pool: Any
    tracker: Any
    now: Callable[[], datetime]
    sync: Callable[[], str] | None = None
    refresh: Callable[[], int] | None = None  # 게시 결과만 받아 오기
    extra: dict | None = None
    env: Callable[[], dict] = lambda: dict(os.environ)
    wizard: Any = None
    reference_analyzer: Callable[[Path], Any] | None = None
    discovery_factory: Callable[[], Any] | None = None
    trend_store: Any = None
    photo_worker: Any = None  # 사진형 카드의 사진을 백그라운드로 만든다
    post_reader: Callable[[str], dict] | None = None  # 글이 없는 후보: 게시물 1개를 열어 글·표지 주소 읽기
    image_fetcher: Callable[[str, Path], Path | None] | None = None  # 표지 사진 받기
    login_status: Callable[[], dict | None] | None = None  # Claude 로그인이 언제 끝나는지 읽기
    open_login: Callable[[], None] | None = None  # Claude 로그인 창 열기


class UserError(Exception):
    pass


def _parse_local(value: str, tz: ZoneInfo) -> str:
    try:
        dt = datetime.fromisoformat(value)
    except ValueError as e:
        raise UserError("예약 시각 형식이 올바르지 않습니다") from e
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(tz).isoformat()


def _day_of(iso: str, tz: ZoneInfo) -> date:
    return datetime.fromisoformat(iso).astimezone(tz).date()


def create_app(deps: Deps) -> Flask:
    app = Flask(__name__)
    app.secret_key = secrets.token_hex(16)
    app.jinja_env.tests["photo_warning"] = is_photo_warning
    app.jinja_env.filters["paragraphs"] = paragraphs
    app.jinja_env.filters["tidy_caption"] = tidy_caption
    app.config["DEPS"] = deps
    tz = ZoneInfo(deps.settings.timezone)
    screening = threading.Event()
    searching = threading.Event()
    ego_running = threading.Event()
    login = LoginWatch(deps.login_status, deps.now, tz)
    app.config["LOGIN_WATCH"] = login
    if deps.trend_store is None:
        from ..trends import TrendStore
        deps.trend_store = TrendStore(Path(deps.settings.data_dir) / "trends.json")

    def discovery():
        try:
            return deps.discovery_factory() if deps.discovery_factory else None
        except Exception:
            return None

    def run_search(client) -> str:
        from ..trends import search_all
        new, errors = search_all(client, deps.settings, deps.trend_store)
        msg = f"인기 게시물 후보 {new}개를 새로 찾았습니다."
        if errors:
            msg += " 일부 실패: " + " / ".join(errors[:3])
        return msg

    def active_on(day: date, exclude_id: str | None = None):
        return [p for p in deps.store.list() if p.status in ACTIVE and p.scheduled_at
                and p.id != exclude_id and _day_of(p.scheduled_at, tz) == day]

    def next_free_slot(exclude_id: str) -> str:
        now = deps.now().astimezone(tz)
        for k in range(8):
            day = now.date() + timedelta(days=k)
            taken_posts = active_on(day, exclude_id)
            if len(taken_posts) >= deps.settings.daily_cap:
                continue
            taken = {datetime.fromisoformat(p.scheduled_at) for p in taken_posts}
            for iso in assign_slots(deps.settings.daily_cap, day, deps.settings):
                t = datetime.fromisoformat(iso)
                if t > now and t not in taken:
                    return iso
        raise UserError("앞으로 일주일 동안 빈 업로드 시간이 없습니다")

    def rerender(post, pool):
        res = render(post, pool, deps.settings, deps.settings.data_dir / "images" / post.id)
        post.image_files = [str(f) for f in res.files]
        post.background = res.background

    def queue_photos(post) -> None:
        if deps.photo_worker is not None and post.is_photo_post and post.photos_state == "pending":
            deps.photo_worker.enqueue(post.id)

    def photo_progress(pid):
        return deps.photo_worker.progress(pid) if deps.photo_worker is not None else None

    cloud = {"thread": None, "at": None, "error": False}
    cloud_lock = threading.Lock()

    def refresh_cloud(force: bool = False, wait: float = 8) -> None:
        """게시 결과를 뒤에서 받아 온다. 인터넷이 느려도 화면은 wait초까지만 기다린다."""
        if deps.refresh is None:
            return

        def work():
            try:
                deps.refresh()
                cloud["error"] = False
            except Exception:
                cloud["error"] = True
            cloud["at"] = time.monotonic()

        with cloud_lock:
            t = cloud["thread"]
            if t is None or not t.is_alive():
                if not force and cloud["at"] is not None and time.monotonic() - cloud["at"] < REFRESH_EVERY:
                    return
                t = cloud["thread"] = threading.Thread(target=work, daemon=True)
                t.start()
        t.join(wait)

    @app.before_request
    def block_already_published():
        """예약 시간이 지난 글을 바꾸려 하면, 그사이 올라갔는지 먼저 확인한다."""
        pid = (request.view_args or {}).get("pid")
        if request.method != "POST" or not pid or deps.refresh is None:
            return
        try:
            post = deps.store.get(pid)
        except KeyError:
            return
        if post.status != "approved" or not post.scheduled_at or \
                datetime.fromisoformat(post.scheduled_at) > deps.now():
            return
        refresh_cloud(force=True)
        if deps.store.get(pid).status in ("publishing", "published"):
            raise UserError("이미 인스타그램에 올라간(또는 올라가는 중인) 게시물이라 바꿀 수 없습니다.")

    def send_approved(done: str) -> None:
        """승인한 글을 바로 GitHub로 보낸다. 실패해도 승인은 남기고 분명히 알린다."""
        if deps.sync is None:
            flash(f"{done} 아직 GitHub가 연결되지 않아 자동으로 올라가지는 않습니다.")
            return
        try:
            deps.sync()
            flash(f"{done} GitHub로도 보냈습니다. 이제 프로그램과 컴퓨터를 꺼도 됩니다.")
        except Exception as e:
            flash(f"{done} ⚠ 그런데 아직 GitHub로 보내지 못했습니다. 이대로는 올라가지 않아요. "
                  f"인터넷 연결을 확인하고 '승인한 것 GitHub로 보내기'를 눌러 주세요. ({e})")

    def withdraw(was_status: str) -> None:
        """승인됐던 게시물이 승인에서 벗어나면 클라우드 예약도 바로 취소한다."""
        if was_status != "approved" or deps.sync is None:
            return
        try:
            deps.sync()
            flash("클라우드 예약도 함께 취소했습니다.")
        except Exception as e:
            flash(f"⚠ 클라우드에는 아직 승인 상태로 남아 있어 예약 시간에 올라갈 수 있습니다! "
                  f"인터넷 연결을 확인하고 'GitHub로 보내기'를 꼭 눌러 주세요. ({e})")

    def sent_ids(posts) -> set | None:
        """예약된 글 가운데 지금 승인 내용 그대로 GitHub에 있는 것. 확인할 수 없으면 None."""
        from ..sync import read_remote_post_jsons
        waiting = [p for p in posts if p.status == "approved"]
        remote = read_remote_post_jsons(Path(deps.settings.publish_dir).parent, [p.id for p in waiting]) \
            if waiting else {}
        if remote is None:
            return None
        return {p.id for p in waiting if (d := remote.get(p.id)) and d.get("status") == "approved"
                and d.get("attempt", 0) == p.attempts and d.get("scheduled_at") == p.scheduled_at}

    def cloud_still_approved(posts) -> list:
        """노트북에서는 승인이 아닌데 GitHub(원격 브랜치)에는 아직 approved로 남은 게시물.
        push가 실패하면 로컬 사본은 cancelled여도 원격은 approved일 수 있으므로 원격을 먼저 본다."""
        from ..sync import read_remote_post_jsons
        pdir = Path(deps.settings.publish_dir)
        candidates = [p for p in posts if p.status != "approved"]
        remote = read_remote_post_jsons(pdir.parent, [p.id for p in candidates]) if candidates else None
        out = []
        for p in candidates:
            data = remote.get(p.id) if remote is not None else None
            if remote is None:  # git 저장소가 아니거나 원격이 없으면 로컬 사본으로 판단
                pj = pdir / p.id / "post.json"
                try:
                    data = json.loads(pj.read_text(encoding="utf-8")) if pj.exists() else None
                except (OSError, ValueError):
                    data = None
            if data and data.get("status") == "approved":
                out.append(p)
        return out

    @app.errorhandler(UserError)
    def user_error(e):
        return render_template("message.html", message=str(e),
                               login_button=deps.open_login is not None and "Claude 로그인" in str(e)), 400

    @app.post("/claude-login")
    def claude_login():
        if deps.open_login is None:
            raise UserError("이 화면에서는 로그인 창을 열 수 없습니다")
        try:
            deps.open_login()
        except OSError as err:
            raise UserError(f"로그인 창을 열지 못했습니다 ({err})")
        login.opened()
        flash("로그인 창을 열었습니다. 브라우저에 나온 Claude 화면에서 로그인하고 승인을 눌러 주세요.")
        return redirect(url_for("index"))

    def just_published(post) -> bool:
        if post.hidden:
            return False
        return not post.scheduled_at or deps.now() - datetime.fromisoformat(post.scheduled_at) < PUBLISHED_SHOWN

    def photo_notes(posts) -> dict[str, str]:
        """사진이 아직인 게시물의 안내 문구. 사진은 한 장씩 만들므로 앞에 몇 개가 있는지 알려 준다."""
        order = deps.photo_worker.order() if hasattr(deps.photo_worker, "order") else []
        busy = [p for p in posts if p.photos_state in ("pending", "running")]
        busy.sort(key=lambda p: (p.photos_state != "running", order.index(p.id) if p.id in order else len(order)))
        temp = "지금 보이는 카드는 임시예요. 다 되면 저절로 바뀌어요."
        return {p.id: (f"📷 표지 사진을 만들고 검사하는 중 — 2~6분 걸려요. {temp}" if p.photos_state == "running" or n == 0
                       else f"⏳ 사진 차례를 기다리는 중 — 앞에 {n}개 있어요. 한 장씩 만들어요. {temp}")
                for n, p in enumerate(busy)}

    @app.get("/")
    def index():
        refresh_cloud()
        posts = sorted(deps.store.list(), key=lambda p: (p.scheduled_at or "", p.created_at))
        groups = {
            "draft": [p for p in posts if p.status == "draft"],
            "approved": [p for p in posts if p.status in ("approved", "publishing")],
            "failed": [p for p in posts if p.status == "failed"],
            "published": [p for p in posts if p.status == "published" and just_published(p)][-10:],
            "rejected": sorted((p for p in posts if p.status == "rejected"), key=lambda p: p.created_at, reverse=True),
        }
        tr = deps.tracker.get()
        status = pipeline_status(deps.store, deps.tracker)
        stages = [{"key": s, "label": STAGE_LABELS[s], "state": status[s],
                   "message": tr.get(s, {}).get("message", "")} for s in STAGES]
        pending = deps.pool.pending() if hasattr(deps.pool, "pending") else []
        if pending and not screening.is_set():
            screening.set()

            def work():
                try:
                    deps.pool.screener.screen_new(pending)
                finally:
                    screening.clear()
            threading.Thread(target=work, daemon=True).start()
        pool_size = deps.pool.size()
        flagged = deps.pool.flagged() if hasattr(deps.pool, "flagged") else []
        extra = (deps.extra or {}).get("index_context", lambda: {})()
        login.refresh(wait=3)
        extra.setdefault("login_warning", login.warning())
        extra.setdefault("login_waiting", login.waiting())
        extra.setdefault("token_warning", setup_routes.token_warning(deps))
        extra.setdefault("cloud_pending", cloud_still_approved(posts))
        extra.setdefault("sent", sent_ids(posts))
        extra.setdefault("refresh_error", cloud["error"])
        extra.setdefault("references", list_references())
        client = discovery()
        last = deps.trend_store.last_search()
        if client is not None and deps.settings.competitors and not searching.is_set() and (
                last is None or deps.now() - last > timedelta(hours=6)):
            searching.set()

            def bg_search(c=client):
                try:
                    run_search(c)
                except Exception:
                    pass
                finally:
                    searching.clear()
            threading.Thread(target=bg_search, daemon=True).start()
        extra.setdefault("search_ready", client is not None)
        extra.setdefault("searching", searching.is_set())
        extra.setdefault("ego_running", ego_running.is_set())
        extra.setdefault("trends", deps.trend_store.ranked(deps.now()))
        extra.setdefault("last_search", last)
        extra.setdefault("trend_error", deps.trend_store.last_error())
        from ..tokens import days_left, load_token_info, needs_warning
        fb_info = load_token_info(Path(deps.settings.data_dir) / "fb_token.json")
        extra.setdefault("fb_token_warning", f"검색 토큰 만료까지 {days_left(fb_info, deps.now())}일 남았습니다."
                         if fb_info and needs_warning(fb_info, deps.now()) else None)
        extra.setdefault("competitors", deps.settings.competitors)
        extra.setdefault("hashtags", deps.settings.hashtags)
        extra.setdefault("hashtag_enabled", deps.settings.hashtag_search_enabled)
        extra.setdefault("ref_dir", str(ref_dir()))
        return render_template("index.html", groups=groups, stages=stages, pool_size=pool_size,
                               pool_low=pool_size < MIN_POOL, pool_dir=str(deps.settings.pool_dir),
                               flagged=flagged, pending=len(pending), disclaimer=DISCLAIMER,
                               photo_progress=photo_progress, photo_notes=photo_notes(posts),
                               fix_notes=fix_notes(), fix_result=fixer.result,
                               fixable=sum(1 for p in groups["draft"] if text_warnings(p)), **extra)

    @app.post("/generate")
    def generate():
        try:
            n = max(1, min(int(request.form.get("n", "5")), deps.settings.daily_cap))
        except ValueError:
            raise UserError("만들 개수는 숫자로 입력해 주세요")
        try:
            chain = deps.chain_factory()
        except AllEnginesFailed:
            flash("사용할 수 있는 글 엔진이 없습니다. '연결 설정'에서 Claude 또는 ChatGPT 로그인을 확인해 주세요.")
            return redirect(url_for("index"))
        made = generate_batch(n, deps.settings, deps.store, deps.bank, chain, deps.pool, deps.tracker,
                              deps.now())
        for p in made:
            queue_photos(p)
        if len(made) < n:  # 로그인이 끝난 탓인지 바로 확인해 위쪽에 알린다
            login.refresh(wait=5, force=True)
        flash(f"카드뉴스 {len(made)}개를 만들었습니다." + ("" if len(made) == n else " 일부는 실패했습니다. 위 진행 상태를 확인하세요."))
        return redirect(url_for("index"))

    def get_post(pid):
        try:
            return deps.store.get(pid)
        except KeyError:
            abort(404)

    def apply_form(post) -> None:
        """글 고치기 칸에 적힌 내용을 게시물에 옮긴다. 화면에 없던 칸은 그대로 둔다."""
        new_title = request.form.get("title", post.title).strip()
        if new_title != post.title and new_title in post.title_options:  # 후보 제목을 고르면 서로 맞바꾼다
            post.title_options = [post.title if t == new_title else t for t in post.title_options]
        post.title = new_title
        post.caption = request.form.get("caption", post.caption).replace("\r\n", "\n").replace(DISCLAIMER, "").strip()
        f = request.form
        if post.is_photo_post and any(k.startswith("point_") for k in f):
            from ..writer import MAX_POINTS, MIN_POINTS
            points = [f.get(f"point_{i}", "").strip() for i in range(MAX_POINTS)]
            points = [x for x in points if x]
            if not MIN_POINTS <= len(points) <= MAX_POINTS:
                raise UserError(f"문장은 {MIN_POINTS}~{MAX_POINTS}개여야 합니다 (현재 {len(points)}개)")
            post.points = points
        post.cards = [replace(c, heading=f.get(f"heading_{i}", c.heading).strip(),
                              body=f.get(f"body_{i}", c.body).strip()) for i, c in enumerate(post.cards)]

    @app.post("/post/<pid>/edit")
    def edit(pid):
        post = get_post(pid)
        if post.status not in ("draft", "approved", "failed"):
            raise UserError("이미 올라가는 중이거나 올라간 게시물은 수정할 수 없습니다")
        was = post.status
        apply_form(post)
        try:
            chain = deps.chain_factory()
        except AllEnginesFailed:
            chain = None
        if chain is None:
            from ..safety import MANUAL_REVIEW, apply_disclaimer, check_post
            post.warnings = check_post(post) + [MANUAL_REVIEW]
            apply_disclaimer(post)
        else:
            run_safety(chain, post)
        post.warnings += reference_warnings(post)
        return save_edited(post, was, "수정했습니다. 다시 확인하고 승인해 주세요.")

    def reference_warnings(post) -> list[str]:
        if not post.reference:  # 참고 게시물로 만든 글은 고친 뒤에도 원문과 다시 비교
            return []
        from ..reference import load_reference_source, similarity_warnings
        return similarity_warnings(post, load_reference_source(deps.settings.data_dir, post.id))

    def save_edited(post, was: str, message: str):
        pid = post.id
        fixer.forget(pid)  # 글이 바뀌었으니 지난 고치기 결과 안내는 지운다
        with deps.store.lock:
            if post.is_photo_post:  # 고치는 사이 사진 작업자가 바꾼 사진은 그대로 둔다
                from .photo_worker import merge_photo_fields
                merge_photo_fields(post, deps.store.get(pid))
            rerender_edited(post)
            post.status = "draft"  # 수정하면 다시 승인받아야 한다
            post.scheduled_at = None
            deps.store.update(post)
        flash(message)
        withdraw(was)
        return redirect(url_for("index") + f"#post-{pid}")

    def rerender_edited(post) -> None:
        rerender(post, deps.pool if (post.background or post.is_photo_post) else None)

    fixer = TextFixer(deps.store, lambda: deps.chain_factory(), rerender_edited, reference_warnings)
    app.config["TEXT_FIXER"] = fixer

    @app.post("/post/<pid>/autofix")
    def autofix(pid):
        post = get_post(pid)
        if post.status not in ("draft", "approved", "failed"):
            raise UserError("이미 올라가는 중이거나 올라간 게시물은 수정할 수 없습니다")
        was = post.status
        apply_form(post)  # 저장을 누르지 않고 적어 둔 내용도 지킨다
        answer = save_edited(post, was, "경고를 고치고 있습니다. 1~3분 걸리고, 다 되면 저절로 바뀝니다. 그동안 다른 글을 보셔도 됩니다.")
        fixer.enqueue(pid)
        return answer

    @app.post("/posts/autofix")
    def autofix_all():
        """경고가 있는 초안을 모두 고친다. 승인한 글은 경고를 보고 승인한 것이라 건드리지 않는다."""
        n = sum(fixer.enqueue(p.id) for p in deps.store.list("draft") if text_warnings(p))
        flash(f"글 {n}개의 경고를 차례로 고치고 있습니다. 다 된 글부터 저절로 바뀝니다." if n
              else "새로 고칠 경고가 없습니다.")
        return redirect(url_for("index"))

    def fix_notes() -> dict[str, str]:
        return {pid: ("🔧 AI가 경고를 고치는 중 — 1~3분 걸려요. 다 되면 저절로 바뀌어요." if n == 0
                      else f"⏳ 경고 고치기 차례를 기다리는 중 — 앞에 {n}개 있어요. 다 되면 저절로 바뀌어요.")
                for n, pid in enumerate(fixer.order())}

    @app.post("/post/<pid>/approve")
    def approve(pid):
        post = get_post(pid)
        if post.status != "draft":
            raise UserError("초안 상태의 게시물만 승인할 수 있습니다")
        if post.photos_state in ("pending", "running"):
            raise UserError("사진을 만드는 중입니다. 다 만들어진 뒤에 승인해 주세요.")
        if pid in fixer.order():
            raise UserError("AI가 경고를 고치는 중입니다. 다 고친 뒤에 읽어 보고 승인해 주세요.")
        if post.warnings and not request.form.get("confirm_warnings"):
            raise UserError("경고가 있는 게시물입니다. 내용을 확인한 뒤 '경고를 확인했습니다'에 체크하고 승인해 주세요.")
        raw = request.form.get("scheduled_at", "").strip()
        iso = _parse_local(raw, tz) if raw else next_free_slot(pid)
        if raw and datetime.fromisoformat(iso) <= deps.now():
            raise UserError(f"{iso[:16].replace('T', ' ')}은 이미 지난 시각입니다. 앞으로 올 시각을 고르거나, 칸을 비우면 다음 빈 시간으로 예약됩니다.")
        if len(active_on(_day_of(iso, tz), pid)) >= deps.settings.daily_cap:
            raise UserError(f"그날은 이미 하루 최대 {deps.settings.daily_cap}개가 예약되어 있습니다. 다른 날짜를 골라 주세요.")
        post.scheduled_at = iso
        post.status = "approved"
        post.attempts += 1  # 클라우드의 이전 결과보다 새 승인임을 표시
        deps.store.update(post)
        send_approved(f"승인했습니다. 예약 시각은 {iso[:16].replace('T', ' ')}입니다.")
        return redirect(url_for("index"))

    @app.post("/post/<pid>/unapprove")
    def unapprove(pid):
        try:
            deps.store.transition(pid, "draft")
        except InvalidTransition as e:
            raise UserError(str(e))
        flash("승인을 취소했습니다.")
        withdraw("approved")
        return redirect(url_for("index"))

    @app.post("/post/<pid>/reject")
    def reject(pid):
        was = get_post(pid).status
        try:
            deps.store.transition(pid, "rejected")
        except InvalidTransition as e:
            raise UserError(str(e))
        flash("버렸습니다. 맨 아래 '버린 글'에서 되돌릴 수 있습니다.")
        withdraw(was)
        return redirect(url_for("index"))

    @app.post("/posts/reject")
    def reject_checked():
        """체크한 초안·실패한 글을 한번에 버린다. 예약된 글은 실수로 버리지 않게 건드리지 않는다."""
        ids, count = set(request.form.getlist("ids")), 0
        with deps.store.lock:
            for post in deps.store.list():
                if post.id in ids and post.status in ("draft", "failed"):
                    deps.store.transition(post.id, "rejected")
                    count += 1
        if not count:
            raise UserError("체크한 글이 없습니다")
        flash(f"{count}개를 버렸습니다. 맨 아래 '버린 글'에서 되돌릴 수 있습니다.")
        return redirect(url_for("index"))

    @app.post("/posts/hide")
    def hide_published():
        """올라간 글을 화면에서만 치운다. 인스타그램의 글과 올린 기록은 그대로 둔다."""
        ids, count = set(request.form.getlist("ids")), 0
        with deps.store.lock:
            for post in deps.store.list():
                if post.id in ids and post.status == "published" and not post.hidden:
                    post.hidden = True
                    deps.store.update(post)
                    count += 1
        if not count:
            raise UserError("화면에서 지울 글이 없습니다")
        flash(f"{count}개를 화면에서 지웠습니다. 인스타그램에 올라간 글은 그대로 있습니다.")
        return redirect(url_for("index"))

    @app.post("/post/<pid>/restore")
    def restore(pid):
        post = get_post(pid)
        if post.status != "rejected":
            raise UserError("버린 글만 되돌릴 수 있습니다")
        post.status, post.scheduled_at = "draft", None
        deps.store.update(post)
        queue_photos(post)  # 사진을 만들기 전에 버렸던 글이면 이어서 만든다
        flash("초안으로 되돌렸습니다.")
        return redirect(url_for("index") + f"#post-{pid}")

    @app.post("/post/<pid>/retry")
    def retry(pid):
        try:
            deps.store.transition(pid, "approved")
        except InvalidTransition as e:
            raise UserError(str(e))
        send_approved("다시 올리도록 승인했습니다.")
        return redirect(url_for("index"))

    @app.post("/post/<pid>/photo/<int:n>")
    def regenerate_photo(pid, n):
        post = get_post(pid)
        if not post.is_photo_post or deps.photo_worker is None:
            raise UserError("이 게시물은 사진을 다시 만들 수 없습니다")
        if post.status not in ("draft", "approved", "failed"):
            raise UserError("이미 올라가는 중이거나 올라간 게시물은 바꿀 수 없습니다")
        if n != 1:
            raise UserError("표지 사진만 다시 만들 수 있습니다")
        if "memo" in request.form:
            from ..photo_memo import MAX_MEMO, rewrite_photo_prompt
            memo = request.form["memo"].strip()[:MAX_MEMO]
            if not memo:
                raise UserError("사진을 어떻게 바꿀지 적어 주세요")
            try:
                chain = deps.chain_factory()
            except AllEnginesFailed:
                chain = None
            prompt = rewrite_photo_prompt(chain, post, memo)
            post = get_post(pid)  # AI가 쓰는 동안 바뀐 글을 덮어쓰지 않게 다시 읽는다
            if post.status not in ("draft", "approved", "failed"):
                raise UserError("이미 올라가는 중이거나 올라간 게시물은 바꿀 수 없습니다")
            post.cover_photo_prompt = prompt
        was = post.status
        post.cover_photo, post.cover_photo_source = "", ""
        post.photos_state = "pending"
        post.status, post.scheduled_at = "draft", None
        deps.store.update(post)
        deps.photo_worker.enqueue(pid)
        flash("표지 사진을 다시 만들고 있습니다. 검사까지 2~6분 걸리고, 다 되면 화면에 저절로 나옵니다.")
        withdraw(was)
        return redirect(url_for("index") + f"#post-{pid}")

    @app.post("/post/<pid>/format")
    def change_format(pid):
        post = get_post(pid)
        fmt = request.form.get("format")
        if fmt not in ("carousel", "single"):
            raise UserError("형식은 카드뉴스 또는 1장만 고를 수 있습니다")
        if post.status not in ("draft", "approved", "failed"):
            raise UserError("이 게시물은 형식을 바꿀 수 없습니다")
        was = post.status
        post.format = fmt
        rerender(post, deps.pool if post.background else None)
        post.status, post.scheduled_at = "draft", None
        deps.store.update(post)
        flash("1장 게시물로 바꿨습니다." if fmt == "single" else "카드뉴스로 바꿨습니다.")
        withdraw(was)
        return redirect(url_for("index") + f"#post-{pid}")

    @app.post("/post/<pid>/background")
    def background(pid):
        post = get_post(pid)
        if post.status not in ("draft", "approved", "failed"):
            raise UserError("이 게시물은 배경을 바꿀 수 없습니다")
        if post.is_photo_post and post.cover_photo:
            raise UserError("표지 사진을 쓰는 게시물은 배경이 따로 없습니다. 표지 아래 '다시 만들기'로 사진을 바꿔 주세요.")
        action = request.form.get("action")
        if action == "exclude" and post.background:
            deps.pool.exclude(post.background)
        was = post.status
        rerender(post, None if action == "template" else deps.pool)
        if post.status in ("approved", "failed"):  # 바뀐 이미지는 다시 승인받아야 한다
            post.status, post.scheduled_at = "draft", None
        deps.store.update(post)
        withdraw(was)
        return redirect(url_for("index") + f"#post-{pid}")

    REF_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

    def ref_dir() -> Path:
        return Path(deps.settings.data_dir) / "references"

    def ref_file(name: str) -> Path:
        base = ref_dir().resolve()
        path = (base / name).resolve()
        if path.parent != base or not path.is_file() or path.suffix.lower() not in REF_EXTS:
            abort(404)
        return path

    def list_references() -> list[str]:
        d = ref_dir()
        if not d.exists():
            return []
        return sorted(p.name for p in d.iterdir() if p.is_file() and p.suffix.lower() in REF_EXTS)

    @app.get("/references/<path:name>/file")
    def reference_file(name):
        return send_file(ref_file(name))

    @app.post("/references/<path:name>/create")
    def reference_create(name):
        path = ref_file(name)
        fmt = request.form.get("format", "carousel")
        if fmt not in ("carousel", "single"):
            raise UserError("형식은 카드뉴스 또는 1장만 고를 수 있습니다")
        try:
            chain = deps.chain_factory()
        except AllEnginesFailed:
            raise UserError("사용할 수 있는 글 엔진이 없습니다. '연결 설정'에서 Claude 로그인을 확인해 주세요.")
        analyzer = deps.reference_analyzer
        if analyzer is None:
            from ..reference import analyze_reference_image as analyzer
        try:
            insight = analyzer(path)
            post = make_post_from_reference(insight, fmt, deps.settings, deps.store, chain, deps.pool)
        except (ValueError, AllEnginesFailed) as e:
            raise UserError(str(e))
        queue_photos(post)
        used = ref_dir() / "used"
        used.mkdir(exist_ok=True)
        path.replace(used / path.name)
        flash(f"참고 게시물을 바탕으로 새 초안을 만들었습니다: 「{post.title.replace("**", "")}」. 원문과 비슷한 표현이 있으면 경고로 표시됩니다.")
        return redirect(url_for("index") + f"#post-{post.id}")

    @app.post("/trends/search")
    def trends_search():
        client = discovery()
        if client is None:
            flash("검색 연결이 아직 안 되어 있습니다. '연결 설정'의 '검색 연결(선택)' 단계를 진행해 주세요.")
        elif not deps.settings.competitors and not deps.settings.hashtag_search_enabled:
            flash("검색할 채널 아이디를 먼저 입력해 주세요.")
        else:
            flash(run_search(client))
        return redirect(url_for("index") + "#trends")

    @app.post("/trends/ego-search")
    def trends_ego_search():
        from ..ego_runner import EgoError, find_ego, run_collect
        if ego_running.is_set():
            flash("ego 브라우저 조사가 이미 진행 중입니다. 끝나면 화면에 저절로 나옵니다.")
        elif not deps.settings.competitors:
            flash("조사할 채널 아이디를 먼저 넣어 주세요.")
        elif not find_ego():
            flash("ego 브라우저를 찾지 못했습니다. ego 브라우저를 설치하고 한 번 실행해 주세요.")
        else:
            ego_running.set()

            def work():
                try:
                    _, msg = run_collect(list(deps.settings.competitors), Path(deps.settings.data_dir),
                                         deps.trend_store, deps.now())
                    deps.trend_store.set_error(None if "멈췄" not in msg else msg)
                except EgoError as e:
                    deps.trend_store.set_error(str(e))
                except Exception as e:  # 조사 실패가 앱을 멈추면 안 된다
                    deps.trend_store.set_error(f"조사 중 문제가 생겼습니다: {e.__class__.__name__}")
                finally:
                    ego_running.clear()
            threading.Thread(target=work, daemon=True).start()
            flash("ego 브라우저로 조사를 시작했습니다. 채널을 천천히 훑기 때문에 5~10분 걸립니다. 끝나면 화면에 저절로 나옵니다.")
        return redirect(url_for("index") + "#trends")

    def read_trend_post(item) -> tuple[str, str]:
        """글이 없는 후보: ego 브라우저로 그 게시물 1개만 열어 (글, 표지 주소)를 읽는다. 못 읽으면 빈 값."""
        reader = deps.post_reader
        if reader is None:
            from ..ego_runner import find_ego, read_post
            if not find_ego():
                return "", ""
            reader = lambda link: read_post(link, Path(deps.settings.data_dir), deps.now())
        if ego_running.is_set():  # 채널 조사 중에는 브라우저를 같이 쓰지 않는다
            return "", ""
        ego_running.set()
        try:
            info = reader(item.permalink) or {}
        except Exception:  # 못 읽으면 표지 사진으로 대신 만든다
            info = {}
        finally:
            ego_running.clear()
        return str(info.get("caption") or "").strip(), str(info.get("image") or "")

    def analyze_trend_cover(media_id: str, image_url: str):
        """글을 끝내 못 읽었을 때: 표지 사진 속 글자를 Claude가 읽어 주제를 잡는다."""
        fetch = deps.image_fetcher
        if fetch is None:
            from ..ego_runner import download_image as fetch
        safe = re.sub(r"[^A-Za-z0-9_-]", "_", media_id)
        dest = Path(deps.settings.data_dir) / "trend_images" / f"{safe}.jpg"
        path = fetch(image_url, dest) if image_url else None
        if path is None:
            raise ValueError("이 게시물은 글도 표지 사진도 읽지 못했어요. '원문 보기'로 확인한 뒤 다른 게시물을 골라 주세요.")
        analyzer = deps.reference_analyzer
        if analyzer is None:
            from ..reference import analyze_reference_image as analyzer
        return analyzer(path)

    @app.post("/trends/<media_id>/create")
    def trends_create(media_id):
        try:
            item = deps.trend_store.get(media_id)
        except KeyError:
            abort(404)
        fmt = request.form.get("format", "carousel")
        if fmt not in ("carousel", "single"):
            raise UserError("형식은 카드뉴스 또는 1장만 고를 수 있습니다")
        try:
            chain = deps.chain_factory()
        except AllEnginesFailed:
            raise UserError("사용할 수 있는 글 엔진이 없습니다. '연결 설정'에서 Claude 로그인을 확인해 주세요.")
        from ..reference import analyze_reference_text
        caption, image_url = item.caption, ""
        if not caption:
            caption, image_url = read_trend_post(item)
            if caption:
                deps.trend_store.set_caption(media_id, caption)
            image_url = image_url or item.media_url
        try:
            if caption:
                insight = analyze_reference_text(chain, caption, source=item.source)
            else:
                insight = analyze_trend_cover(media_id, image_url)
                insight.source = item.source
            post = make_post_from_reference(insight, fmt, deps.settings, deps.store, chain, deps.pool)
        except (ValueError, AllEnginesFailed) as e:
            raise UserError(str(e))
        queue_photos(post)
        deps.trend_store.mark_used(media_id)
        flash(f"{item.source}의 인기 게시물을 참고해 새 초안을 만들었습니다: 「{post.title.replace("**", "")}」")
        return redirect(url_for("index") + f"#post-{post.id}")

    @app.post("/trends/<media_id>/hide")
    def trends_hide(media_id):
        try:
            deps.trend_store.get(media_id)
        except KeyError:
            abort(404)
        deps.trend_store.mark_used(media_id)
        flash("후보에서 뺐습니다.")
        return redirect(url_for("index") + "#trends")

    @app.post("/trends/settings")
    def trends_settings():
        import re as _re
        from ..wizard import update_setting_list
        names = [n.strip().lstrip("@") for n in _re.split(r"[,\r\n]+", request.form.get("competitors", "")) if n.strip()]
        names = [n for n in names if _re.fullmatch(r"[A-Za-z0-9._]{1,30}", n)]
        tags = [t.lstrip("#") for t in _re.split(r"[\s,]+", request.form.get("hashtags", "")) if t.strip("# ")]
        update_setting_list(deps.wizard.settings_path, "competitors", names)
        update_setting_list(deps.wizard.settings_path, "hashtags", tags)
        deps.settings.competitors, deps.settings.hashtags = names, tags
        flash(f"검색 목록을 저장했습니다. 채널 {len(names)}개, 해시태그 {len(tags)}개.")
        return redirect(url_for("index") + "#trends")

    @app.post("/sync")
    def sync():
        if deps.sync is None:
            flash("아직 GitHub가 연결되지 않았습니다. '연결 설정'을 먼저 진행해 주세요.")
        else:
            try:
                flash(deps.sync())
            except Exception as e:
                flash(f"GitHub로 보내지 못했습니다: {e}")
        return redirect(url_for("index"))

    @app.get("/waiting")
    def waiting():
        """아직 뒤에서 만들고 있는 것들. 화면이 몇 초마다 물어보고, 빠진 것은 새 내용으로 바꿔 끼운다."""
        left = {f"photo-{pid}": note for pid, note in photo_notes(deps.store.list()).items()}
        left.update({f"fix-{pid}": note for pid, note in fix_notes().items()})
        if ego_running.is_set() or searching.is_set():
            left["trends"] = ""
        if login.waiting():
            login.refresh()
            left["login"] = ""
        return jsonify(left)

    @app.get("/images/<pid>/<int:n>")
    def image(pid, n):
        if not pid.replace("-", "").isalnum():
            abort(404)
        path = (deps.settings.data_dir / "images" / pid / f"card_{n:02d}.jpg").resolve()
        if not path.exists():
            abort(404)
        return send_file(path, mimetype="image/jpeg")

    def _pool_file(name: str) -> Path:
        base = Path(deps.settings.pool_dir).resolve()
        path = (base / name).resolve()
        if path.parent != base or not path.is_file():
            abort(404)
        return path

    @app.get("/backgrounds/<path:name>/file")
    def background_file(name):
        return send_file(_pool_file(name))

    @app.post("/backgrounds/<path:name>/override")
    def background_override(name):
        _pool_file(name)
        screener = getattr(deps.pool, "screener", None)
        if screener is None:
            abort(404)
        screener.override(name, request.form.get("has_mark") == "1")
        flash("배경 판정을 바꿨습니다.")
        return redirect(url_for("index"))

    setup_routes.register(app, deps)
    if deps.wizard is None:
        from ..wizard import Wizard, WizardState
        deps.wizard = Wizard(state=WizardState(deps.settings.data_dir / "wizard.json"))
    wizard_routes.register(app, deps, UserError)
    for hook in (deps.extra or {}).get("register", []):
        hook(app, deps)
    return app


def load_env(path: Path = Path(".env")) -> dict:
    env = dict(os.environ)
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if v.strip():
                    env[k.strip()] = v.strip()
    return env


def build_deps(root: Path = Path(".")) -> Deps:
    from ..backgrounds import BackgroundPool
    from ..config import load_settings
    from ..engines import build_chain
    from ..mark_check import MarkScreener
    from ..pipeline import StageTracker
    from ..store import Store
    from ..topics import TopicBank

    settings = load_settings(root / "settings.yaml")
    data = settings.data_dir
    settings.pool_dir.mkdir(parents=True, exist_ok=True)
    from ..sync import sync_all

    tz = ZoneInfo(settings.timezone)
    store = Store(data / "posts.json")

    def do_sync() -> str:
        current = load_settings(root / "settings.yaml")  # 마법사가 github_repo를 채웠을 수 있다
        if not current.github_repo:
            return "아직 GitHub 저장소가 연결되지 않았습니다(클라우드 예약 없음). '연결 설정'을 먼저 진행해 주세요."
        return sync_all(root, current, store)

    def do_refresh() -> int:
        from ..sync import refresh_statuses
        return refresh_statuses(root, store) if load_settings(root / "settings.yaml").github_repo else 0

    pool = BackgroundPool(settings.pool_dir, data / "backgrounds_history.json",
                          screener=MarkScreener(data / "background_screening.json"))
    from ..photo_check import check_cover
    from .photo_worker import PhotoWorker
    worker = PhotoWorker(store, settings, pool, lambda: datetime.now(tz).date(), check=check_cover)

    from ..wizard import open_console
    claude = shutil.which("claude")
    return Deps(
        settings=settings, store=store, sync=do_sync, refresh=do_refresh, photo_worker=worker,
        bank=TopicBank(data / "topics.json", Path(__file__).resolve().parent.parent / "seed_topics.yaml"),
        chain_factory=lambda: build_chain(settings, load_env(root / ".env")),
        pool=pool,
        tracker=StageTracker(data / "pipeline.json"), now=lambda: datetime.now(tz),
        env=lambda: load_env(root / ".env"),
        discovery_factory=lambda: _make_discovery(root, data, tz),
        login_status=(lambda: read_claude_status(claude)) if claude else None,
        open_login=(lambda: open_console([claude, "auth", "login"])) if claude else None,
    )


def _make_discovery(root: Path, data: Path, tz):
    """검색 연결이 끝났으면(토큰은 Windows 자격 증명 관리자, IG ID는 settings.yaml) 검색 클라이언트를 만든다."""
    from ..config import load_settings
    from ..secret_store import get_secret
    from ..trends import DiscoveryClient

    s = load_settings(root / "settings.yaml")
    token = get_secret("fb_token")
    if not token or not s.search_ig_user_id:
        return None
    return DiscoveryClient(s.search_ig_user_id, token, s.api_version, host=s.fb_api_host,
                           usage_path=data / "hashtag_usage.json", hashtag_enabled=s.hashtag_search_enabled,
                           now=lambda: datetime.now(tz))


def already_running(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main() -> None:
    if already_running(PORT):  # 윈도우는 같은 주소로 두 번 켜져도 막지 않아, 옛 화면이 계속 나올 수 있다
        print("\n[안내] 프로그램이 이미 켜져 있어요. 그래서 새로 켜지 않았습니다.\n"
              f"  - 그대로 쓰려면: 이 창을 닫고 브라우저에서 http://127.0.0.1:{PORT} 을 여세요.\n"
              "  - 새로 켜려면: 먼저 켠 '건강 카드뉴스' 검은 창을 모두 닫고 다시 켜 주세요.\n")
        return
    deps = build_deps()
    app = create_app(deps)
    deps.photo_worker.start()  # 꺼지기 전 못 끝낸 사진도 이어서 만든다
    url = f"http://127.0.0.1:{PORT}"
    threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    print(f"카드뉴스 승인 화면: {url}  (이 창을 닫으면 프로그램이 꺼집니다)")
    app.run(host="127.0.0.1", port=PORT, debug=False)


if __name__ == "__main__":
    main()
