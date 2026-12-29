"""노트북 ↔ GitHub 동기화.

- 승인된 게시물은 publish/<id>/ 에 이미지 + post.json으로 내보낸다.
- 클라우드가 바꾼 상태(publishing/published/failed)는 절대 덮어쓰지 않고 로컬로 가져온다.
- 노트북에서 승인을 취소한 게시물은 클라우드 사본을 'cancelled'로 바꿔 올라가지 않게 한다.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

from .safety import tidy_caption

CLOUD_OWNED = ("publishing", "published")
_GIT_LOCK = threading.Lock()  # 보내기와 결과 받기가 동시에 git을 쓰지 않게 한다


class SyncError(Exception):
    pass


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    res = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8",
                         errors="replace")
    if check and res.returncode != 0:
        raise SyncError(f"git {args[0]} 실패: {(res.stderr or res.stdout).strip()[:300]}")
    return res


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def export_approved(post, settings) -> Path:
    if post.status != "approved":
        raise ValueError("승인된 게시물만 내보낼 수 있습니다")
    if not settings.github_repo:
        raise ValueError("GitHub 저장소가 아직 설정되지 않았습니다. '연결 설정'을 먼저 진행해 주세요.")
    out = Path(settings.publish_dir) / post.id
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("card_*.jpg"):
        old.unlink()
    urls = []
    for n, src in enumerate(post.image_files, start=1):
        dest = out / f"card_{n:02d}.jpg"
        shutil.copyfile(src, dest)
        version = hashlib.sha1(dest.read_bytes()).hexdigest()[:10]
        urls.append(f"{settings.image_url(post.id, n)}?v={version}")
    caption = tidy_caption(post.caption)  # 예전에 만든 한 덩어리 캡션도 문단으로 나눠 올린다
    if post.hashtags:
        caption += "\n\n" + " ".join(post.hashtags)
    path = out / "post.json"
    _write_json(path, {"id": post.id, "status": "approved", "scheduled_at": post.scheduled_at,
                       "caption": caption, "image_urls": urls, "media_id": None, "published_at": None,
                       "container_ids": [], "error": None, "attempt": post.attempts,
                       "format": getattr(post, "format", "carousel")})
    return path


def _has_remote(repo: Path) -> bool:
    return bool(_git(repo, "remote", check=False).stdout.strip())


def _pull(repo: Path) -> None:
    if not _has_remote(repo):
        raise SyncError("GitHub 저장소가 연결되지 않았습니다. '연결 설정'을 먼저 진행해 주세요.")
    res = _git(repo, "pull", "--rebase", "--autostash", "-q", check=False)
    if res.returncode != 0:
        _git(repo, "rebase", "--abort", check=False)
        raise SyncError("클라우드 내용을 가져오지 못했습니다. 잠시 후 다시 눌러 주세요. "
                        f"({(res.stderr or res.stdout).strip()[:200]})")


def push(repo_dir: Path, message: str) -> None:
    repo = Path(repo_dir)
    _git(repo, "add", "-A", "--", "publish")
    committed = _git(repo, "diff", "--cached", "--quiet", check=False).returncode != 0
    if committed:
        _git(repo, "commit", "-q", "-m", message)
    res = _git(repo, "pull", "--rebase", "--autostash", "-q", check=False)
    if res.returncode != 0:
        _git(repo, "rebase", "--abort", check=False)
        if committed:  # 내 내보내기 커밋을 되돌리고 publish 폴더를 원래대로. 다음 동기화에서 다시 만든다.
            _git(repo, "reset", "-q", "--mixed", "HEAD~1", check=False)
            _git(repo, "checkout", "-q", "--", "publish", check=False)
            _git(repo, "clean", "-fdq", "--", "publish", check=False)
        raise SyncError("클라우드와 같은 게시물이 동시에 바뀌었습니다. 잠시 후 다시 눌러 주세요.")
    res = _git(repo, "push", "-q", check=False)
    if res.returncode != 0:
        raise SyncError(f"GitHub로 올리지 못했습니다. 인터넷 연결과 로그인을 확인하고 다시 눌러 주세요. "
                        f"({(res.stderr or res.stdout).strip()[:200]})")


def pull_statuses(settings, store) -> int:
    pdir = Path(settings.publish_dir)
    if not pdir.exists():
        return 0
    return sum(_apply_result(_read_json(pj), store) for pj in pdir.glob("*/post.json"))


def _apply_result(data: dict | None, store) -> bool:
    """클라우드의 게시 결과 하나를 내 목록에 반영한다. 바뀌었으면 True."""
    if not data or data.get("status") not in ("publishing", "published", "failed"):
        return False
    with store.lock:
        try:
            post = store.get(data["id"])
        except KeyError:
            return False
        if data["status"] == "failed" and (post.status not in ("approved", "publishing")
                                           or data.get("attempt", 0) < post.attempts):
            return False  # 사용자가 이미 고치거나 버렸거나 다시 승인했다
        new = (data["status"], data.get("media_id"), data.get("error"))
        if (post.status, post.media_id, post.error) == new:
            return False
        post.status, post.media_id, post.error = new
        store.update(post)
    return True


def refresh_statuses(repo_dir: Path, store) -> int:
    """GitHub에서 게시 결과만 받아 반영한다. 작업 폴더의 파일은 건드리지 않고, 아무것도 보내지 않는다."""
    repo = Path(repo_dir)
    with _GIT_LOCK:
        _git(repo, "fetch", "-q")
        remote = read_remote_post_jsons(repo, [p.id for p in store.list()])
    return sum(_apply_result(data, store) for data in (remote or {}).values())


def sync_all(repo_dir: Path, settings, store) -> str:
    with _GIT_LOCK:
        return _sync_all(repo_dir, settings, store)


def _sync_all(repo_dir: Path, settings, store) -> str:
    repo = Path(repo_dir)
    _pull(repo)
    updated = pull_statuses(settings, store)
    exported = cancelled = 0
    for post in store.list():
        pj = Path(settings.publish_dir) / post.id / "post.json"
        remote = _read_json(pj) if pj.exists() else None
        if post.status == "approved":
            if remote and remote.get("status") in CLOUD_OWNED:
                continue
            export_approved(post, settings)
            exported += 1
        elif remote and remote.get("status") == "approved":
            remote["status"] = "cancelled"
            _write_json(pj, remote)
            cancelled += 1
    push(repo, f"게시물 동기화: 승인 {exported}, 취소 {cancelled}")
    return f"GitHub로 보냈습니다. 예약 {exported}개, 취소 {cancelled}개, 클라우드 결과 반영 {updated}개."


def read_remote_post_jsons(repo_dir: Path, post_ids: list[str]) -> dict[str, dict] | None:
    """원격 추적 브랜치(@{u}, 없으면 origin/HEAD)의 publish/<id>/post.json 들을 한 번에 읽는다.
    git 저장소가 아니거나 원격 브랜치가 없으면 None."""
    repo = Path(repo_dir)
    ref = None
    for cand in ("@{u}", "origin/HEAD", "origin/main"):
        if _git(repo, "rev-parse", "--verify", "-q", cand, check=False).returncode == 0:
            ref = cand
            break
    if ref is None:
        return None
    query = "".join(f"{ref}:publish/{pid}/post.json\n" for pid in post_ids).encode("utf-8")
    res = subprocess.run(["git", "cat-file", "--batch"], cwd=repo, input=query, capture_output=True)
    if res.returncode != 0:
        return None
    out: dict[str, dict] = {}
    data, pos = res.stdout, 0
    for pid in post_ids:
        nl = data.index(b"\n", pos)
        header = data[pos:nl].decode("utf-8", "replace").split()
        pos = nl + 1
        if len(header) == 3 and header[1] == "blob":
            size = int(header[2])
            body = data[pos:pos + size]
            pos += size + 1
            try:
                out[pid] = json.loads(body.decode("utf-8"))
            except ValueError:
                pass
    return out
