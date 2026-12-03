"""클라우드(GitHub Actions) 업로드 작업. 실행: python -m cardnews.publish_job

- status == "approved" 이고 예약 시각이 지난 게시물만 올린다.
- 인스타 API를 부르기 전에 "publishing"으로 기록하고 저장소에 push한다(중복 게시 방지).
- 30분 넘게 "publishing"에 멈춘 게시물은 다시 올리지 않고 "확인 필요"로 표시한다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .publisher import InstagramClient, PublishError

KST = ZoneInfo("Asia/Seoul")
STALE = timedelta(minutes=30)
CHECK_MSG = "확인 필요: 인스타 앱에서 실제로 올라갔는지 직접 확인하세요. 안 올라갔다면 '다시 올리기'를 누르세요."


@dataclass
class QueuedPost:
    path: Path
    data: dict


def load_queue(publish_dir: Path) -> list[QueuedPost]:
    out = []
    pdir = Path(publish_dir)
    if not pdir.exists():
        return out
    for pj in sorted(pdir.glob("*/post.json")):
        try:
            data = json.loads(pj.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            print(f"읽을 수 없는 파일 건너뜀: {pj}")
            continue
        if isinstance(data, dict) and data.get("id"):
            out.append(QueuedPost(pj, data))
    return out


def _save(qp: QueuedPost) -> None:
    tmp = qp.path.with_name(qp.path.name + ".tmp")
    tmp.write_text(json.dumps(qp.data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, qp.path)


def _dt(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def due_posts(queue: list[QueuedPost], now: datetime) -> list[QueuedPost]:
    due = [qp for qp in queue if qp.data.get("status") == "approved"
           and _dt(qp.data.get("scheduled_at")) and _dt(qp.data["scheduled_at"]) <= now]
    return sorted(due, key=lambda qp: _dt(qp.data["scheduled_at"]))


def run(publish_dir: Path, client, now: datetime, daily_cap: int, dry_run: bool = False,
        checkpoint=None, tz: ZoneInfo = KST) -> list[dict]:
    queue = load_queue(publish_dir)
    results: list[dict] = []
    checkpoint = checkpoint or (lambda msg: None)

    for qp in queue:
        if qp.data.get("status") != "publishing":
            continue
        since = _dt(qp.data.get("publishing_since"))
        if since is None or now - since > STALE:
            if not dry_run:
                qp.data.update(status="failed", error=CHECK_MSG)
                _save(qp)
            results.append({"id": qp.data["id"], "action": "stale_marked_failed"})
    if results and not dry_run:
        checkpoint("멈춘 게시물 확인 필요로 표시")

    today = now.astimezone(tz).date()
    published_today = sum(1 for qp in queue if qp.data.get("status") == "published"
                          and _dt(qp.data.get("published_at"))
                          and _dt(qp.data["published_at"]).astimezone(tz).date() == today)

    for qp in due_posts(queue, now):
        pid = qp.data["id"]
        if published_today >= daily_cap:
            results.append({"id": pid, "action": "cap_reached"})
            break
        if dry_run:
            results.append({"id": pid, "action": "would_publish", "scheduled_at": qp.data["scheduled_at"]})
            continue
        qp.data.update(status="publishing", publishing_since=now.isoformat())
        _save(qp)
        checkpoint(f"게시 시작 {pid}")
        for attempt in range(2):
            try:
                if qp.data.get("format") == "single":
                    media_id = client.publish_single(qp.data["image_urls"][0], qp.data.get("caption", ""))
                else:
                    media_id = client.publish_carousel(qp.data["image_urls"], qp.data.get("caption", ""))
            except PublishError as e:
                qp.data["container_ids"] = e.container_ids
                if e.stage == "publish":
                    qp.data.update(status="failed", error=f"{CHECK_MSG} (오류: {e})")
                elif e.retryable and attempt == 0:
                    continue
                else:
                    qp.data.update(status="failed", error=str(e))
                results.append({"id": pid, "action": "failed", "error": qp.data["error"]})
                break
            qp.data.update(status="published", media_id=media_id, published_at=now.isoformat(), error=None)
            published_today += 1
            results.append({"id": pid, "action": "published", "media_id": media_id})
            break
        _save(qp)
        checkpoint(f"게시 결과 {pid}: {qp.data['status']}")
    return results


def _git_checkpoint(repo: Path):
    def commit_and_push(message: str) -> None:
        subprocess.run(["git", "add", "-A", "--", "publish"], cwd=repo, check=True)
        if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=repo).returncode == 0:
            return
        subprocess.run(["git", "commit", "-q", "-m", message], cwd=repo, check=True)
        for _ in range(3):
            subprocess.run(["git", "pull", "--rebase", "-q"], cwd=repo)
            if subprocess.run(["git", "push", "-q"], cwd=repo).returncode == 0:
                return
        raise RuntimeError("상태를 저장소에 올리지 못했습니다")
    return commit_and_push


def main() -> None:
    from .config import load_settings

    settings = load_settings(Path("settings.yaml"))
    user, token = os.environ.get("IG_USER_ID"), os.environ.get("IG_ACCESS_TOKEN")
    dry = os.environ.get("CARDNEWS_DRY_RUN", "").strip() in ("1", "true", "yes")
    if not user or not token:
        print("IG_USER_ID / IG_ACCESS_TOKEN 시크릿이 없습니다. 연결 설정을 진행해 주세요.")
        sys.exit(1)
    client = InstagramClient(user, token, settings.api_version, base_url=settings.ig_api_host)
    now = datetime.now(ZoneInfo(settings.timezone))
    results = run(settings.publish_dir, client, now, settings.daily_cap, dry_run=dry,
                  checkpoint=None if dry else _git_checkpoint(Path(".")), tz=ZoneInfo(settings.timezone))
    print(f"{'[드라이런] ' if dry else ''}{now.isoformat()} 처리 결과:")
    for r in results:
        print(" -", json.dumps(r, ensure_ascii=False))
    if not results:
        print(" - 올릴 게시물이 없습니다")


if __name__ == "__main__":
    main()
