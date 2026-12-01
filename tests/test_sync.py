import json
import subprocess
from pathlib import Path

import pytest

from cardnews.config import Settings
from cardnews.models import Card, Post
from cardnews.store import Store
from cardnews.sync import SyncError, export_approved, pull_statuses, push, sync_all
from tests.helpers import make_image


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def clone(remote, dest):
    subprocess.run(["git", "clone", "-q", str(remote), str(dest)], check=True, capture_output=True)
    git(dest, "config", "user.name", "t")
    git(dest, "config", "user.email", "t@t")
    return dest


@pytest.fixture
def repos(tmp_path):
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
    return remote, clone(remote, tmp_path / "laptop"), clone(remote, tmp_path / "cloud")


def make_post(tmp_path, pid="p1", status="approved"):
    img_dir = tmp_path / "imgs" / pid
    img_dir.mkdir(parents=True, exist_ok=True)
    files = [make_image(img_dir / f"card_{i:02d}.jpg", size=(1080, 1350)) for i in range(1, 4)]
    return Post(id=pid, topic="t", category="c", status=status, title="제목", cards=[Card("h", "b")],
                caption="캡션 본문", hashtags=["#건강", "#정보"], image_files=[str(f) for f in files],
                scheduled_at="2026-12-01T12:00:00+09:00")


def settings_for(repo):
    return Settings(github_repo="me/repo", publish_dir=Path(repo) / "publish")


def test_export_approved_writes_images_and_post_json_with_raw_urls(tmp_path):
    s = settings_for(tmp_path / "r")
    path = export_approved(make_post(tmp_path), s)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["status"] == "approved"
    assert data["image_urls"][0].split("?v=")[0] == "https://raw.githubusercontent.com/me/repo/main/publish/p1/card_01.jpg"
    assert data["caption"] == "캡션 본문\n\n#건강 #정보"
    assert (tmp_path / "r" / "publish" / "p1" / "card_03.jpg").exists()


def test_export_rejects_non_approved_post(tmp_path):
    with pytest.raises(ValueError):
        export_approved(make_post(tmp_path, status="draft"), settings_for(tmp_path / "r"))


def test_export_requires_github_repo_setting(tmp_path):
    with pytest.raises(ValueError, match="GitHub"):
        export_approved(make_post(tmp_path), Settings(publish_dir=tmp_path / "publish"))


def test_push_succeeds_when_remote_has_unrelated_new_commit(repos, tmp_path):
    remote, laptop, cloud = repos
    (cloud / "other.txt").write_text("cloud")
    git(cloud, "add", ".")
    git(cloud, "commit", "-q", "-m", "cloud")
    git(cloud, "push", "-q")
    export_approved(make_post(tmp_path), settings_for(laptop))
    push(laptop, "승인분 보내기")
    git(cloud, "pull", "-q")
    assert (cloud / "publish" / "p1" / "post.json").exists()


def test_push_conflict_aborts_rebase_and_raises_sync_error_in_korean(repos, tmp_path):
    remote, laptop, cloud = repos
    export_approved(make_post(tmp_path), settings_for(cloud))
    git(cloud, "add", ".")
    git(cloud, "commit", "-q", "-m", "c")
    git(cloud, "push", "-q")
    p = make_post(tmp_path)
    p.caption = "다른 캡션"
    export_approved(p, settings_for(laptop))
    with pytest.raises(SyncError, match="다시"):
        push(laptop, "충돌")
    status = git(laptop, "status")
    assert "rebase" not in status.lower()


def test_pull_statuses_updates_local_store_from_post_json(tmp_path):
    s = settings_for(tmp_path / "r")
    store = Store(tmp_path / "posts.json")
    post = make_post(tmp_path)
    store.add(post)
    path = export_approved(post, s)
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(status="published", media_id="M1")
    path.write_text(json.dumps(data), encoding="utf-8")
    assert pull_statuses(s, store) == 1
    assert store.get("p1").status == "published" and store.get("p1").media_id == "M1"
    assert pull_statuses(s, store) == 0


def test_sync_all_cancels_unapproved_post_in_cloud_copy(repos, tmp_path):
    remote, laptop, cloud = repos
    s = settings_for(laptop)
    store = Store(tmp_path / "posts.json")
    store.add(make_post(tmp_path))
    sync_all(laptop, s, store)
    store.transition("p1", "draft")
    sync_all(laptop, s, store)
    git(cloud, "pull", "-q")
    assert json.loads((cloud / "publish/p1/post.json").read_text(encoding="utf-8"))["status"] == "cancelled"


def test_sync_all_never_overwrites_cloud_published_state(repos, tmp_path):
    remote, laptop, cloud = repos
    s = settings_for(laptop)
    store = Store(tmp_path / "posts.json")
    store.add(make_post(tmp_path))
    sync_all(laptop, s, store)
    git(cloud, "pull", "-q")
    pj = cloud / "publish/p1/post.json"
    d = json.loads(pj.read_text(encoding="utf-8"))
    d.update(status="published", media_id="M9")
    pj.write_text(json.dumps(d), encoding="utf-8")
    git(cloud, "commit", "-qam", "published")
    git(cloud, "push", "-q")
    msg = sync_all(laptop, s, store)
    assert store.get("p1").status == "published"
    assert json.loads((laptop / "publish/p1/post.json").read_text(encoding="utf-8"))["status"] == "published"
    assert isinstance(msg, str)


def test_sync_all_retry_overwrites_failed_cloud_state(repos, tmp_path):
    remote, laptop, cloud = repos
    s = settings_for(laptop)
    store = Store(tmp_path / "posts.json")
    store.add(make_post(tmp_path))
    sync_all(laptop, s, store)
    git(cloud, "pull", "-q")
    pj = cloud / "publish/p1/post.json"
    d = json.loads(pj.read_text(encoding="utf-8"))
    d.update(status="failed", error="x")
    pj.write_text(json.dumps(d), encoding="utf-8")
    git(cloud, "commit", "-qam", "failed")
    git(cloud, "push", "-q")
    sync_all(laptop, s, store)
    assert store.get("p1").status == "failed"
    store.transition("p1", "approved")
    sync_all(laptop, s, store)
    assert json.loads((laptop / "publish/p1/post.json").read_text(encoding="utf-8"))["status"] == "approved"


def test_push_works_with_dirty_tracked_settings_file(repos, tmp_path):
    # 리뷰 #1: 마법사가 settings.yaml(추적 파일)을 고친 뒤에도 동기화가 되어야 한다
    remote, laptop, cloud = repos
    (laptop / "settings.yaml").write_text('github_repo: ""\n', encoding="utf-8")
    git(laptop, "add", "settings.yaml")
    git(laptop, "commit", "-q", "-m", "settings")
    git(laptop, "push", "-q")
    git(cloud, "pull", "-q")
    (cloud / "other.txt").write_text("cloud")
    git(cloud, "add", ".")
    git(cloud, "commit", "-q", "-m", "cloud")
    git(cloud, "push", "-q")
    (laptop / "settings.yaml").write_text('github_repo: "me/repo"\n', encoding="utf-8")
    store = Store(tmp_path / "posts.json")
    store.add(make_post(tmp_path))
    sync_all(laptop, settings_for(laptop), store)
    git(cloud, "pull", "-q")
    assert (cloud / "publish/p1/post.json").exists()
    assert (laptop / "settings.yaml").read_text(encoding="utf-8") == 'github_repo: "me/repo"\n'


def test_edited_failed_post_reapproved_is_exported_not_reverted(repos, tmp_path):
    # 리뷰 #3: 실패 → 수정(초안) → 다시 승인(시도 번호 증가) 후 동기화하면 approved로 나가야 한다
    remote, laptop, cloud = repos
    s = settings_for(laptop)
    store = Store(tmp_path / "posts.json")
    store.add(make_post(tmp_path))
    sync_all(laptop, s, store)
    git(cloud, "pull", "-q")
    pj = cloud / "publish/p1/post.json"
    d = json.loads(pj.read_text(encoding="utf-8"))
    d.update(status="failed", error="x")
    pj.write_text(json.dumps(d), encoding="utf-8")
    git(cloud, "commit", "-qam", "failed")
    git(cloud, "push", "-q")
    sync_all(laptop, s, store)
    p = store.get("p1")
    p.status = "draft"
    store.update(p)
    p.status, p.attempts = "approved", p.attempts + 1
    store.update(p)
    sync_all(laptop, s, store)
    assert store.get("p1").status == "approved"
    assert json.loads((laptop / "publish/p1/post.json").read_text(encoding="utf-8"))["status"] == "approved"


def test_pull_statuses_does_not_resurrect_rejected_post_as_failed(tmp_path):
    s = settings_for(tmp_path / "r")
    store = Store(tmp_path / "posts.json")
    post = make_post(tmp_path)
    store.add(post)
    path = export_approved(post, s)
    d = json.loads(path.read_text(encoding="utf-8"))
    d.update(status="failed", error="x")
    path.write_text(json.dumps(d), encoding="utf-8")
    post.status = "rejected"
    store.update(post)
    pull_statuses(s, store)
    assert store.get("p1").status == "rejected"


def test_export_image_urls_carry_content_version(tmp_path):
    # 수정 후 다시 내보내면 URL이 바뀌어 CDN 캐시의 옛 이미지를 인스타가 가져가지 않는다
    s = settings_for(tmp_path / "r")
    post = make_post(tmp_path)
    first = json.loads(export_approved(post, s).read_text(encoding="utf-8"))["image_urls"]
    assert first[0].split("?")[0].endswith("/publish/p1/card_01.jpg") and "?v=" in first[0]
    make_image(Path(post.image_files[0]), size=(1080, 1350), color=(10, 200, 10))
    second = json.loads(export_approved(post, s).read_text(encoding="utf-8"))["image_urls"]
    assert second[0] != first[0] and second[1] == first[1]
