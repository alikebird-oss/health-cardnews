"""/wizard 클릭형 연결 마법사 화면."""
from __future__ import annotations

from datetime import timedelta

from flask import flash, redirect, render_template, request, url_for

from ..config import load_settings
from ..setup_check import run_checks
from ..tokens import TokenInfo, save_token_info
from ..wizard import STEP_LABELS, STEPS, create_repo, open_console, register_secrets, save_env_value, \
    update_setting, verify_instagram


def register(app, deps, UserError) -> None:
    def wiz():
        return deps.wizard

    def next_step(step):
        i = STEPS.index(step)
        return STEPS[min(i + 1, len(STEPS) - 1)]

    def go(step):
        return redirect(url_for("wizard_page", step=step))

    def checks():
        from .setup_routes import current_token_info
        return run_checks(load_settings(wiz().settings_path), deps.env(), which=wiz().which, now=deps.now(),
                          pool_size=deps.pool.size(), token_info=current_token_info(deps))

    @app.get("/wizard")
    def wizard_page():
        w = wiz()
        step = request.args.get("step") or w.state.current()
        if step not in STEPS:
            step = w.state.current()
        settings = load_settings(w.settings_path)
        ctx = {"github_repo": settings.github_repo, "gh": w.which("gh"), "claude": w.which("claude"),
               "codex": w.which("codex"), "npm": w.which("npm"), "pool_size": deps.pool.size(),
               "pool_dir": str(deps.settings.pool_dir)}
        results = checks() if step in ("check", "done") else []
        return render_template("wizard.html", steps=STEPS, labels=STEP_LABELS, step=step,
                               completed=w.state.completed(), results=results, **ctx)

    @app.post("/wizard/<step>")
    def wizard_action(step):
        w = wiz()
        if step not in STEPS:
            raise UserError("알 수 없는 단계입니다")
        action = request.form.get("action", "")

        if step in ("check", "done") or action in ("continue", "skip"):
            w.state.complete(step)
            return go(next_step(step))

        if step in ("claude", "codex"):
            exe = w.which(step)
            if action == "install" and step == "codex":
                open_console(["cmd", "/k", "npm install -g @openai/codex"], popen=w.popen)
                flash("새 창에서 설치가 진행됩니다. 끝나면 '로그인 창 열기'를 눌러 주세요.")
            elif action == "login":
                if not exe:
                    raise UserError(f"{step} 프로그램을 찾을 수 없습니다. 먼저 설치해 주세요.")
                open_console([exe, "auth", "login"] if step == "claude" else [exe, "login"], popen=w.popen)
                flash("새 창이 열렸습니다. " + ("브라우저에서 Claude 계정으로 로그인하고 승인한 뒤 '다시 확인'을 눌러 주세요."
                                           if step == "claude" else "브라우저에서 ChatGPT 계정으로 로그인한 뒤 '다시 확인'을 눌러 주세요."))
            elif action == "check":
                ok, msg = w.engine_check(step)
                if ok:
                    w.state.complete(step)
                    flash(f"{STEP_LABELS[step]} 확인 완료!")
                    return go(next_step(step))
                flash(f"아직 연결되지 않았습니다: {msg}")
            return go(step)

        if step == "gemini" and action == "save":
            key = request.form.get("key", "").strip()
            if not key:
                raise UserError("키를 붙여 넣어 주세요")
            save_env_value(w.env_path, "GEMINI_API_KEY", key)
            w.state.complete("gemini")
            flash("Gemini 키를 이 노트북에만 저장했습니다.")
            return go(next_step(step))

        if step == "github":
            if action == "install":
                open_console(["cmd", "/k", "winget install --id GitHub.cli -e"], popen=w.popen)
                flash("새 창에서 GitHub CLI 설치가 진행됩니다. 끝나면 이 프로그램(검은 창)을 껐다가 다시 켜 주세요.")
            elif action == "login":
                open_console([w.which("gh") or "gh", "auth", "login", "--web", "-h", "github.com", "-p", "https"],
                             popen=w.popen)
                flash("새 창에 나온 코드를 브라우저에 입력해 GitHub 로그인을 마친 뒤 '저장소 만들기'를 눌러 주세요.")
            elif action == "create":
                try:
                    full = create_repo(request.form.get("name", "cardnews"), runner=w.runner)
                except ValueError as e:
                    raise UserError(str(e))
                update_setting(w.settings_path, "github_repo", full)
                deps.settings.github_repo = full
                w.state.complete("github")
                flash(f"GitHub 저장소 {full} 에 연결했습니다.")
                return go(next_step(step))
            return go(step)

        if step == "instagram":
            repo = load_settings(w.settings_path).github_repo
            if not repo:
                raise UserError("GitHub 연결 단계를 먼저 끝내 주세요.")
            token = request.form.get("ig_token", "").strip()
            wanted = request.form.get("ig_username", "").strip()
            if not token:
                raise UserError("인스타 액세스 토큰을 붙여 넣어 주세요.")
            try:
                ig_id, username = verify_instagram(token, deps.settings.api_version, http=w.http,
                                                   username=wanted or None, host=deps.settings.ig_api_host)
                register_secrets({"IG_USER_ID": ig_id, "IG_ACCESS_TOKEN": token}, repo, set_secret=w.set_secret)
            except (ValueError, RuntimeError, OSError) as e:
                raise UserError(str(e).replace(token, "***"))
            now = deps.now()
            # 시스템 사용자 토큰은 만료되지 않는다 → 아주 먼 만료일로 기록해 경고가 뜨지 않게 한다.
            save_token_info(deps.settings.data_dir / "token.json", TokenInfo(now, now + timedelta(days=3650)))
            w.state.complete("instagram")
            flash(f"@{username} 계정을 연결했습니다. 토큰은 GitHub 비밀 보관함에만 저장했습니다.")
            return go(next_step(step))

        if step == "search" and action == "save":
            import re as _re
            from ..wizard import update_setting_list
            ig_id = request.form.get("search_ig_user_id", "").strip()
            token = request.form.get("fb_token", "").strip()
            own = request.form.get("own_username", "").strip().lstrip("@")
            auto = False
            if not token:
                raise UserError("토큰을 붙여 넣어 주세요.")
            if not ig_id:  # 시스템 사용자 토큰만 넣은 경우: 계정 ID와 아이디를 토큰으로 자동 확인
                try:
                    ig_id, own_found = verify_instagram(token, deps.settings.api_version, http=w.http,
                                                        username=own or None, host=deps.settings.fb_api_host)
                except ValueError as e:
                    raise UserError(str(e).replace(token, "***"))
                own = own or own_found
                auto = True
            if not ig_id.isdigit() or not own:
                raise UserError("검색용 인스타 계정 ID(숫자)와 내 인스타 아이디를 확인해 주세요.")
            try:
                found = w.discovery_check(ig_id, token, own)
            except ValueError as e:
                raise UserError(str(e).replace(token, "***"))
            w.secret_set("fb_token", token)  # Windows 자격 증명 관리자, 파일에는 쓰지 않음
            update_setting(w.settings_path, "search_ig_user_id", ig_id)
            names = [n.strip().lstrip("@") for n in _re.split(r"[,\r\n]+", request.form.get("competitors", ""))]
            names = [n for n in names if _re.fullmatch(r"[A-Za-z0-9._]{1,30}", n)]
            if names:
                update_setting_list(w.settings_path, "competitors", names)
                deps.settings.competitors = names
            deps.settings.search_ig_user_id = ig_id
            now = deps.now()
            save_token_info(deps.settings.data_dir / "fb_token.json", TokenInfo(now, now + timedelta(days=3650 if auto else 60)))
            w.state.complete("search")
            flash(f"검색 연결 완료! 내 계정 게시물 {found}개를 확인했습니다. 참고할 채널 {len(names)}개를 저장했습니다.")
            return go(next_step(step))

        if step == "backgrounds" and action == "open":
            w.open_folder(deps.settings.pool_dir)
            return go(step)

        return go(step)
