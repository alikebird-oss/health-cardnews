from types import SimpleNamespace

from cardnews.backgrounds import BackgroundPool
from cardnews.mark_check import MarkScreener, ScreenResult, ai_screen, corner_anomaly
from tests.helpers import make_image


def reply(stdout, code=0, calls=None):
    def run(cmd, **kw):
        if calls is not None:
            calls.append(cmd)
        return SimpleNamespace(returncode=code, stdout=stdout, stderr="")
    return run


def test_corner_anomaly_false_for_plain_gradient(tmp_path):
    flagged, _ = corner_anomaly(make_image(tmp_path / "g.png"))
    assert flagged is False


def test_corner_anomaly_true_for_text_drawn_in_bottom_right_corner(tmp_path):
    flagged, reason = corner_anomaly(make_image(tmp_path / "m.png", text_corner=True))
    assert flagged is True and "모서리" in reason


def test_ai_screen_parses_json_reply(tmp_path):
    img = make_image(tmp_path / "a.png")
    calls = []
    r = ai_screen(img, runner=reply('```json\n{"has_mark": true, "reason": "오른쪽 아래 로고"}\n```', calls=calls),
                  which=lambda n: f"C:/bin/{n}.exe")
    assert r == ScreenResult("a.png", True, "ai", "오른쪽 아래 로고")


def test_ai_screen_restricts_claude_to_read_tool(tmp_path):
    img = make_image(tmp_path / "a.png")
    calls = []
    ai_screen(img, runner=reply('{"has_mark": false, "reason": "없음"}', calls=calls), which=lambda n: f"C:/bin/{n}.exe")
    cmd = calls[0]
    assert cmd[0].endswith("claude.exe") and "-p" in cmd
    assert cmd[cmd.index("--tools") + 1] == "Read"


def test_ai_screen_returns_none_when_cli_missing(tmp_path):
    assert ai_screen(make_image(tmp_path / "a.png"), runner=reply("x"), which=lambda n: None) is None


def test_ai_screen_falls_back_to_codex_when_claude_fails(tmp_path):
    img = make_image(tmp_path / "a.png")
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        if "claude" in cmd[0]:
            return SimpleNamespace(returncode=1, stdout="", stderr="auth")
        return SimpleNamespace(returncode=0, stdout='{"has_mark": false, "reason": "깨끗함"}', stderr="")
    r = ai_screen(img, runner=run, which=lambda n: f"C:/bin/{n}.exe")
    assert r.has_mark is False and "codex" in calls[1][0]
    assert str(img) in calls[1]


def test_screener_uses_heuristic_when_ai_unavailable(tmp_path):
    s = MarkScreener(tmp_path / "cache.json", ai=lambda p: None)
    r = s.screen(make_image(tmp_path / "m.png", text_corner=True))
    assert r.has_mark and r.method == "heuristic"


def test_screener_caches_by_content_hash_and_calls_ai_once(tmp_path):
    n = []
    s = MarkScreener(tmp_path / "cache.json", ai=lambda p: n.append(p) or ScreenResult(p.name, False, "ai", "깨끗"))
    img = make_image(tmp_path / "a.png")
    s.screen(img)
    MarkScreener(tmp_path / "cache.json", ai=lambda p: n.append(p)).screen(img)
    assert len(n) == 1


def test_manual_override_survives_rescreen(tmp_path):
    s = MarkScreener(tmp_path / "cache.json", ai=lambda p: ScreenResult(p.name, True, "ai", "로고"))
    img = make_image(tmp_path / "a.png")
    s.screen(img)
    s.override("a.png", False)
    r = MarkScreener(tmp_path / "cache.json", ai=lambda p: ScreenResult(p.name, True, "ai", "로고")).screen(img)
    assert r.has_mark is False and r.method == "manual"


def test_pool_excludes_flagged_and_pending_images(tmp_path):
    d = tmp_path / "bg"
    d.mkdir()
    make_image(d / "clean.png")
    make_image(d / "marked.png", color=(200, 120, 90))
    s = MarkScreener(tmp_path / "cache.json", ai=lambda p: ScreenResult(p.name, p.name == "marked.png", "ai", "r"))
    pool = BackgroundPool(d, tmp_path / "h.json", screener=s)
    assert pool.list_images() == [] and len(pool.pending()) == 2
    s.screen_new(pool.pending())
    assert [p.name for p in pool.list_images()] == ["clean.png"]
    assert [r.name for r in pool.flagged()] == ["marked.png"]
    assert pool.pending() == []
