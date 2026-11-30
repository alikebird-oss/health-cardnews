"""전체 흐름: 노트북에서 생성 → 승인 → GitHub 동기화 → 클라우드 업로드 → 결과가 노트북으로 돌아옴."""
import json
import subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from cardnews import publish_job
from cardnews.backgrounds import BackgroundPool
from cardnews.config import Settings
from cardnews.pipeline import StageTracker
from cardnews.store import Store
from cardnews.sync import sync_all
from cardnews.topics import TopicBank
from cardnews.web.app import Deps, create_app
from tests.helpers import make_image
from tests.test_sync import clone, git

KST = ZoneInfo("Asia/Seoul")
MORNING = datetime(2026, 12, 1, 9, 0, tzinfo=KST)
NIGHT = datetime(2026, 12, 1, 21, 0, tzinfo=KST)
SEED = Path(__file__).resolve().parent.parent / "cardnews" / "seed_topics.yaml"


class Chain:
    def generate(self, prompt, start=0):
        if '"issues"' in prompt:
            return '{"issues": []}', "fake"
        return json.dumps({"title": "건강 상식", "cards": [{"heading": f"포인트 {i}", "body": "설명"} for i in range(4)],
                           "caption": "캡션", "hashtags": ["#a", "#b", "#c", "#d", "#e"], "sources": ["출처"]},
                          ensure_ascii=False), "fake"


class FakeInstagram:
    def __init__(self):
        self.calls = []

    def publish_carousel(self, urls, caption):
        self.calls.append((urls, caption))
        return f"MEDIA{len(self.calls)}"


@pytest.fixture
def world(tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init", "-q", "-b", "main")
    git(seed, "config", "user.name", "t")
    git(seed, "config", "user.email", "t@t")
    (seed / "README.md").write_text("x")
    git(seed, "add", ".")
    git(seed, "commit", "-q", "-m", "init")
    git(seed, "remote", "add", "origin", str(remote))
    git(seed, "push", "-q", "origin", "main")
    laptop, cloud = clone(remote, tmp_path / "laptop"), clone(remote, tmp_path / "cloud")
    s = Settings(data_dir=tmp_path / "data", pool_dir=tmp_path / "bg", github_repo="me/repo",
                 publish_dir=laptop / "publish")
    (tmp_path / "bg").mkdir()
    for i, color in enumerate([(120, 170, 200), (200, 160, 120), (150, 200, 150)]):
        make_image(tmp_path / "bg" / f"bg{i}.png", color=color)
    now = {"t": MORNING}
    deps = Deps(settings=s, store=Store(s.data_dir / "posts.json"), bank=TopicBank(s.data_dir / "topics.json", SEED),
                chain_factory=lambda: Chain(), pool=BackgroundPool(tmp_path / "bg", s.data_dir / "bg.json"),
                tracker=StageTracker(s.data_dir / "pipeline.json"), now=lambda: now["t"],
                sync=lambda: sync_all(laptop, s, deps.store))
    return dict(deps=deps, client=create_app(deps).test_client(), laptop=laptop, cloud=cloud, now=now)


def cloud_run(world, instagram):
    cloud = world["cloud"]
    git(cloud, "pull", "-q")
    results = publish_job.run(cloud / "publish", instagram, NIGHT, daily_cap=8)
    git(cloud, "add", "-A")
    if git(cloud, "status", "--porcelain").strip():
        git(cloud, "commit", "-q", "-m", "cloud results")
        git(cloud, "push", "-q")
    return results


def test_full_flow_with_fakes(world):
    c, deps = world["client"], world["deps"]
    c.post("/generate", data={"n": "5"})
    drafts = deps.store.list("draft")
    assert len(drafts) == 5
    for p in drafts:
        assert c.post(f"/post/{p.id}/approve", data={}).status_code == 302
    assert len(deps.store.list("approved")) == 5
    r = c.post("/sync", follow_redirects=True)
    assert "GitHub로 보냈습니다" in r.get_data(as_text=True)

    ig = FakeInstagram()
    results = cloud_run(world, ig)
    assert [x["action"] for x in results] == ["published"] * 5
    assert len(ig.calls) == 5
    urls, caption = ig.calls[0]
    assert urls[0].startswith("https://raw.githubusercontent.com/me/repo/main/publish/")
    assert "※ 일반적인 건강 정보" in caption and "#a" in caption

    c.post("/sync")
    assert len(deps.store.list("published")) == 5
    assert {p.media_id for p in deps.store.list("published")} == {f"MEDIA{i}" for i in range(1, 6)}

    assert cloud_run(world, ig) == [] and len(ig.calls) == 5  # 다시 돌아도 중복 게시 없음


def test_nothing_published_without_approval(world):
    c, deps = world["client"], world["deps"]
    c.post("/generate", data={"n": "3"})
    first = deps.store.list("draft")[0]
    c.post(f"/post/{first.id}/approve", data={})
    c.post("/sync")
    c.post(f"/post/{first.id}/unapprove")
    c.post("/sync")
    ig = FakeInstagram()
    cloud_run(world, ig)
    assert ig.calls == []


def test_reference_to_single_post_flow(world, tmp_path):
    from cardnews.trends import TrendItem, TrendStore
    c, deps = world["client"], world["deps"]
    deps.trend_store = TrendStore(tmp_path / "trends.json")
    item = TrendItem(id="m9", source="@health_kr", caption="물 한 잔이 아침을 바꿉니다. 이유 3가지", like_count=900,
                     comments_count=30, media_type="IMAGE", media_url="", permalink="https://instagram.com/p/m9",
                     timestamp=MORNING.strftime("%Y-%m-%dT%H:%M:%S%z"))
    deps.trend_store.merge([item])

    class RefChain(Chain):
        def generate(self, prompt, start=0):
            if "캡션을 읽고" in prompt:
                return json.dumps({"topic": "아침 물 한 잔", "category": "음식·영양제", "hook": "숫자",
                                   "structure": "이유 3가지", "why": "실천 쉬움"}, ensure_ascii=False), "fake"
            return super().generate(prompt, start)
    deps.chain_factory = lambda: RefChain()
    assert "@health_kr" in c.get("/").get_data(as_text=True)
    c.post("/trends/m9/create", data={"format": "single"})
    draft = deps.store.list("draft")[0]
    assert draft.format == "single" and draft.reference == "@health_kr" and len(draft.image_files) == 1
    c.post(f"/post/{draft.id}/approve", data={})
    c.post("/sync")

    class IG(FakeInstagram):
        def publish_single(self, url, caption):
            self.calls.append(([url], caption))
            return "SINGLE1"
    ig = IG()
    results = cloud_run(world, ig)
    assert [r["action"] for r in results] == ["published"]
    assert len(ig.calls[0][0]) == 1 and "?v=" in ig.calls[0][0][0]
    c.post("/sync")
    assert deps.store.get(draft.id).status == "published" and deps.store.get(draft.id).media_id == "SINGLE1"
