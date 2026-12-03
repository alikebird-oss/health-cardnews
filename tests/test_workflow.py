from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load(name):
    data = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8"))
    data["on"] = data.pop(True, data.get("on"))  # PyYAML은 'on'을 True로 읽는다
    return data, (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")


def test_workflow_has_cron_concurrency_contents_write_and_only_instagram_secrets():
    wf, text = load("publish.yml")
    assert wf["on"]["schedule"][0]["cron"] == "*/15 * * * *"
    assert "workflow_dispatch" in wf["on"]
    assert wf["concurrency"]["group"] == "publish"
    assert wf["concurrency"]["cancel-in-progress"] is False
    assert wf["permissions"]["contents"] == "write"
    assert "secrets.IG_USER_ID" in text and "secrets.IG_ACCESS_TOKEN" in text
    for forbidden in ("ANTHROPIC", "OPENAI", "GEMINI", "CLAUDE"):
        assert forbidden not in text.upper().replace("CLAUDE CODE", "")
    assert "python -m cardnews.publish_job" in text


def test_refresh_workflow_is_manual_only_because_system_user_token_never_expires():
    wf, text = load("refresh-token.yml")
    assert "schedule" not in wf["on"]
    assert "workflow_dispatch" in wf["on"]
    assert wf["permissions"]["contents"] == "write"
    assert wf["concurrency"]["group"] == "refresh-token"
    assert "secrets.GH_SECRETS_PAT" in text and "secrets.IG_ACCESS_TOKEN" in text
    assert "python -m cardnews.refresh_job" in text
