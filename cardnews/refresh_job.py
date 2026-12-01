"""클라우드(GitHub Actions) 주간 토큰 자동 갱신. 실행: python -m cardnews.refresh_job

인스타 장기 토큰을 갱신하고 GitHub Secret(IG_ACCESS_TOKEN)을 새 값으로 바꾼다.
결과는 publish/_token_status.json에 날짜만 남긴다(토큰 값은 절대 남기지 않음).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from .tokens import TokenError, TokenInfo, refresh_token

STATUS_NAME = "_token_status.json"


def gh_set_secret(name: str, value: str, repo: str, runner=subprocess.run) -> None:
    res = runner(["gh", "secret", "set", name, "--repo", repo], input=value, capture_output=True, text=True)
    if res.returncode != 0:
        msg = (res.stderr or res.stdout or "").replace(value, "***").strip()[:200]
        raise RuntimeError(f"GitHub 시크릿 {name} 저장 실패: {msg}")


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load_token_status(path: Path) -> tuple[TokenInfo | None, bool | None, str | None]:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        info = TokenInfo(datetime.fromisoformat(d["refreshed_at"]), datetime.fromisoformat(d["expires_at"]))
        return info, bool(d.get("ok")), d.get("error")
    except (OSError, ValueError, KeyError, TypeError):
        return None, None, None


def run(access_token: str, api_version: str, status_path: Path, set_secret, now: datetime, http=requests) -> dict:
    status_path = Path(status_path)
    prev_info, _, _ = load_token_status(status_path)
    try:
        new = refresh_token(access_token, api_version, http=http)
        set_secret("IG_ACCESS_TOKEN", new["access_token"])
        status = {"refreshed_at": now.isoformat(),
                  "expires_at": (now + timedelta(seconds=new["expires_in"])).isoformat(), "ok": True, "error": None}
    except (TokenError, RuntimeError, OSError) as e:
        msg = str(e).replace(access_token, "***")
        status = {"refreshed_at": (prev_info.issued_at if prev_info else now).isoformat(),
                  "expires_at": prev_info.expires_at.isoformat() if prev_info else now.isoformat(),
                  "ok": False, "error": msg}
    _write(status_path, status)
    return status


def _commit_status() -> None:
    subprocess.run(["git", "add", "--", f"publish/{STATUS_NAME}"], check=True)
    if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 0:
        return
    subprocess.run(["git", "commit", "-q", "-m", "토큰 갱신 상태"], check=True)
    for _ in range(3):
        subprocess.run(["git", "pull", "--rebase", "-q"])
        if subprocess.run(["git", "push", "-q"]).returncode == 0:
            return


def main() -> None:
    from .config import load_settings

    settings = load_settings(Path("settings.yaml"))
    token = os.environ.get("IG_ACCESS_TOKEN", "")
    repo = os.environ.get("GITHUB_REPOSITORY", settings.github_repo)
    if not token or not os.environ.get("GH_TOKEN") or not repo:
        print("IG_ACCESS_TOKEN / GH_SECRETS_PAT 시크릿 또는 저장소 정보가 없습니다. 연결 설정을 확인해 주세요.")
        sys.exit(1)

    def set_secret(name: str, value: str) -> None:
        print(f"::add-mask::{value}", flush=True)  # 이후 로그에서 새 토큰이 가려지게
        gh_set_secret(name, value, repo)

    now = datetime.now(ZoneInfo(settings.timezone))
    status = run(token, settings.api_version, Path(settings.publish_dir) / STATUS_NAME, set_secret, now)
    _commit_status()
    if status["ok"]:
        print(f"토큰 갱신 완료. 새 만료일: {status['expires_at'][:10]}")
    else:
        print(f"토큰 갱신 실패: {status['error']}")
        sys.exit(1)


if __name__ == "__main__":
    main()
