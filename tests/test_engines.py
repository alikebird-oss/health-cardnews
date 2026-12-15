import subprocess
from types import SimpleNamespace

import pytest

from cardnews.config import Settings
from cardnews.engines import (AllEnginesFailed, ClaudeCliEngine, CodexCliEngine, EngineChain,
                              EngineError, GeminiEngine, build_chain)


def runner_returning(stdout="", returncode=0, stderr="", calls=None):
    def run(cmd, **kw):
        if calls is not None:
            calls.append((cmd, kw))
        return SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)
    return run


class Fake:
    def __init__(self, name, result=None, error=None):
        self.name, self.result, self.error, self.calls = name, result, error, 0

    def generate(self, prompt, timeout=180):
        self.calls += 1
        if self.error:
            raise EngineError(self.error)
        return self.result


def test_claude_engine_returns_stdout_and_sends_prompt_on_stdin():
    calls = []
    eng = ClaudeCliEngine(runner=runner_returning("안녕하세요", calls=calls), exe="claude")
    assert eng.generate("프롬프트") == "안녕하세요"
    cmd, kw = calls[0]
    assert cmd[:2] == ["claude", "-p"]
    assert kw["input"] == "프롬프트"
    assert "프롬프트" not in cmd


def test_codex_engine_uses_exec_and_stdin():
    calls = []
    eng = CodexCliEngine(runner=runner_returning("ok", calls=calls), exe="codex")
    assert eng.generate("p") == "ok"
    assert calls[0][0][:2] == ["codex", "exec"]
    assert calls[0][1]["input"] == "p"


def test_nonzero_exit_raises_engine_error():
    with pytest.raises(EngineError):
        ClaudeCliEngine(runner=runner_returning("x", returncode=1), exe="claude").generate("p")


def test_empty_output_raises_engine_error():
    with pytest.raises(EngineError):
        ClaudeCliEngine(runner=runner_returning("   \n"), exe="claude").generate("p")


def test_output_containing_usage_limit_message_raises_engine_error():
    with pytest.raises(EngineError, match="한도"):
        ClaudeCliEngine(runner=runner_returning("Claude usage limit reached. resets 5pm"), exe="claude").generate("p")


def test_timeout_raises_engine_error():
    def run(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 1)
    with pytest.raises(EngineError):
        ClaudeCliEngine(runner=run, exe="claude").generate("p", timeout=1)


def test_gemini_engine_parses_candidate_text():
    class Http:
        def post(self, url, **kw):
            self.url, self.kw = url, kw
            return SimpleNamespace(status_code=200, json=lambda: {
                "candidates": [{"content": {"parts": [{"text": "결과"}]}}]})
    http = Http()
    assert GeminiEngine("KEY", "gemini-x", http=http).generate("p") == "결과"
    assert "gemini-x" in http.url
    assert http.kw["headers"]["x-goog-api-key"] == "KEY"
    assert "KEY" not in http.url


def test_gemini_429_raises_engine_error():
    class Http:
        def post(self, url, **kw):
            return SimpleNamespace(status_code=429, json=lambda: {}, text="quota")
    with pytest.raises(EngineError):
        GeminiEngine("KEY", "m", http=Http()).generate("p")


def test_chain_falls_back_to_next_engine_on_error():
    a, b = Fake("a", error="boom"), Fake("b", result="B")
    assert EngineChain([a, b]).generate("p") == ("B", "b")


def test_chain_start_index_rotates_first_engine():
    a, b, c = Fake("a", result="A"), Fake("b", result="B"), Fake("c", result="C")
    chain = EngineChain([a, b, c])
    assert chain.generate("p", start=1) == ("B", "b")
    assert chain.generate("p", start=5) == ("C", "c")
    assert a.calls == 0


def test_chain_all_fail_lists_each_engine_error():
    with pytest.raises(AllEnginesFailed) as ei:
        EngineChain([Fake("a", error="e1"), Fake("b", error="e2")]).generate("p")
    assert ei.value.errors == {"a": "e1", "b": "e2"}


def test_build_chain_skips_missing_cli_and_missing_gemini_key():
    which = lambda name: "C:/bin/claude.exe" if name == "claude" else None
    three = Settings(engines=["claude", "codex", "gemini"])
    chain = build_chain(three, env={}, which=which)
    assert [e.name for e in chain.engines] == ["claude"]
    chain2 = build_chain(three, env={"GEMINI_API_KEY": "k"}, which=which)
    assert [e.name for e in chain2.engines] == ["claude", "gemini"]


def test_build_chain_with_nothing_available_raises():
    with pytest.raises(AllEnginesFailed):
        build_chain(Settings(), env={}, which=lambda n: None)


def test_default_writes_with_claude_only_even_if_codex_installed():
    which = lambda name: f"C:/bin/{name}.exe"
    chain = build_chain(Settings(), env={"GEMINI_API_KEY": "k"}, which=which)
    assert [e.name for e in chain.engines] == ["claude"]
