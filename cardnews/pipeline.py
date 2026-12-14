"""파이프라인: 주제 → 글 → 안전 검사 → 이미지 → (승인) → (업로드). 단계 상태를 기록한다."""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .engines import AllEnginesFailed
from .models import Post
from .renderer import render
from .safety import run_safety
from .topics import CATEGORIES
from .writer import WriterError, generate_post

STAGES = ["topic", "write", "safety", "image", "approval", "upload"]
STAGE_LABELS = {"topic": "주제 선정", "write": "글 작성", "safety": "안전 검사", "image": "이미지",
                "approval": "승인", "upload": "업로드"}


class StageTracker:
    def __init__(self, path: Path):
        self.path = Path(path)

    def get(self) -> dict[str, dict]:
        data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        return {s: data.get(s, {"state": "pending", "message": ""}) for s in STAGES}

    def set(self, stage: str, state: str, message: str = "") -> None:
        data = self.get()
        data[stage] = {"state": state, "message": message}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)


def _top_up_topics(bank, chain, n: int) -> None:
    for cat in CATEGORIES:
        if bank.pool_size(cat) < 2:
            try:
                bank.add_topics(cat, bank.suggest(chain, cat, max(3, n)))
            except (AllEnginesFailed, Exception):
                continue


def generate_batch(n: int, settings, store, bank, chain, pool, tracker, now: datetime) -> list[Post]:
    existing = sorted(store.list(), key=lambda p: p.created_at)
    recent = [p.category for p in existing[-10:]]
    offset = len(existing)

    tracker.set("topic", "running")
    topics = bank.next_topics(n, recent)
    if len(topics) < n:
        _top_up_topics(bank, chain, n)
        topics = bank.next_topics(n, recent)
    if not topics:
        tracker.set("topic", "failed", "쓸 수 있는 주제가 없습니다. 주제를 추가해 주세요.")
        return []
    tracker.set("topic", "done", f"{len(topics)}개 선정")

    failures: dict[str, list[str]] = {"write": [], "safety": [], "image": []}
    for s in ("write", "safety", "image"):
        tracker.set(s, "running")
    made: list[Post] = []
    for i, topic in enumerate(topics):
        try:
            post = generate_post(chain, topic, index=offset + i)
        except Exception as e:  # WriterError, AllEnginesFailed, 그 밖의 예상 못한 응답 형식
            failures["write"].append(f"[{topic.category}] {topic.text}: {e}")
            continue
        try:
            post = run_safety(chain, post)
        except Exception as e:  # 안전 검사가 죽으면 게시물을 버리지 않고 수동 확인으로
            post.warnings.append(f"안전 검사 오류: 수동 확인 필요 ({e})")
            failures["safety"].append(f"{topic.text}: {e}")
        if post.is_photo_post:
            post.photos_state = "pending"  # 사진은 승인 화면의 사진 작업자가 만든다
        try:
            res = render(post, pool, settings, settings.data_dir / "images" / post.id)
        except Exception as e:
            failures["image"].append(f"{topic.text}: {e}")
            continue
        post.image_files = [str(f) for f in res.files]
        post.background = res.background
        if res.used_fallback:
            post.warnings.append("배경 풀이 비어 기본 배경을 사용했습니다")
        store.add(post)
        bank.mark_used(topic.text)
        made.append(post)

    for s, errs in failures.items():
        if errs:
            tracker.set(s, "failed", " / ".join(errs))
        else:
            tracker.set(s, "done", f"{len(made)}개 완료")
    return made


def assign_slots(count: int, day: date, settings) -> list[str]:
    if count > settings.daily_cap:
        raise ValueError(f"하루 최대 {settings.daily_cap}개까지 올릴 수 있습니다")
    tz = ZoneInfo(settings.timezone)
    times: list[datetime] = []
    for i in range(count):
        if i < len(settings.slots):
            hh, mm = map(int, settings.slots[i].split(":"))
            times.append(datetime(day.year, day.month, day.day, hh, mm, tzinfo=tz))
        else:
            times.append(times[-1] + timedelta(minutes=30))
    return [t.isoformat() for t in times]


def pipeline_status(store, tracker) -> dict[str, str]:
    tr = tracker.get()
    out = {s: tr[s]["state"] for s in ("topic", "write", "safety", "image")}
    statuses = [p.status for p in store.list()]
    out["approval"] = "running" if "draft" in statuses else ("done" if statuses else "pending")
    if "failed" in statuses:
        out["upload"] = "failed"
    elif "approved" in statuses or "publishing" in statuses:
        out["upload"] = "running"
    elif "published" in statuses:
        out["upload"] = "done"
    else:
        out["upload"] = "pending"
    return out


def make_post_from_reference(insight, fmt: str, settings, store, chain, pool) -> Post:
    """참고 게시물 분석 결과로 새 게시물을 만든다: 새 글 → 안전 검사 → 원문 유사도 검사 → 렌더링 → 초안 저장."""
    from .reference import generate_from_reference, save_reference_source, similarity_warnings

    post = generate_from_reference(chain, insight, index=len(store.list()), fmt=fmt)
    try:
        post = run_safety(chain, post)
    except Exception as e:
        post.warnings.append(f"안전 검사 오류: 수동 확인 필요 ({e})")
    post.warnings += similarity_warnings(post, insight.source_text)
    if post.is_photo_post:
        post.photos_state = "pending"
    res = render(post, pool, settings, settings.data_dir / "images" / post.id)
    post.image_files = [str(f) for f in res.files]
    post.background = res.background
    store.add(post)
    save_reference_source(settings.data_dir, post.id, insight.source_text)
    return post
