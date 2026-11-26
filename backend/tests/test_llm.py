"""core/llm.py: model chains and error handling, with a fake provider (no network)."""

import pytest
from pydantic import BaseModel

import core.llm as llm_module
from core.llm import LLMBlocked, LLMError, LLMResult, LLMUnavailable, ask_structured, model_chain


class Out(BaseModel):
    text: str


class FakeProvider:
    def __init__(self, behaviour: dict):
        self.behaviour = behaviour  # model -> "ok" | an exception
        self.calls: list[str] = []

    def structured(self, system, prompt, schema, model, thinking, timeout_seconds):
        self.calls.append(model)
        outcome = self.behaviour[model]
        if isinstance(outcome, Exception):
            raise outcome
        return LLMResult(value=schema(text=f"from {model}"), model=model, latency_ms=1)


@pytest.fixture
def fake(monkeypatch):
    def install(behaviour):
        provider = FakeProvider(behaviour)
        monkeypatch.setattr(llm_module, "get_llm", lambda: provider)
        return provider
    return install


def test_model_chain_parsing():
    assert model_chain(" a, b ,,c ") == ["a", "b", "c"]
    assert model_chain("") == []


def test_falls_through_busy_models(fake):
    provider = fake({"a": LLMUnavailable("a: busy (503)"), "b": LLMUnavailable("b: too slow (504)"), "c": "ok"})
    result = ask_structured("sys", "prompt", Out, models="a,b,c")
    assert result.value.text == "from c" and result.model == "c"
    assert provider.calls == ["a", "b", "c"]
    assert result.attempts == ["a: busy (503)", "b: too slow (504)"]


def test_all_busy_raises_unavailable(fake):
    fake({"a": LLMUnavailable("a busy"), "b": LLMUnavailable("b busy")})
    with pytest.raises(LLMUnavailable, match="All configured models are busy"):
        ask_structured("sys", "prompt", Out, models="a,b")


def test_blocked_and_broken_requests_do_not_fall_through(fake):
    provider = fake({"a": LLMBlocked("safety"), "b": "ok"})
    with pytest.raises(LLMBlocked):
        ask_structured("sys", "prompt", Out, models="a,b")
    assert provider.calls == ["a"]  # a safety refusal isn't retried on another model
    provider = fake({"a": LLMError("bad request"), "b": "ok"})
    with pytest.raises(LLMError):
        ask_structured("sys", "prompt", Out, models="a,b")
    assert provider.calls == ["a"]


def test_bad_settings(fake):
    fake({})
    with pytest.raises(LLMError, match="No model configured"):
        ask_structured("sys", "prompt", Out, models=" , ")
    with pytest.raises(ValueError):
        ask_structured("sys", "prompt", Out, models="a", thinking="extreme")


def test_missing_key_is_a_clear_error(monkeypatch):
    llm_module.get_llm.cache_clear()
    monkeypatch.setattr(llm_module.settings, "llm_provider", "gemini")
    monkeypatch.setattr(llm_module.settings, "gemini_api_key", None)
    with pytest.raises(LLMError, match="GEMINI_API_KEY is not set"):
        llm_module.get_llm()
    monkeypatch.setattr(llm_module.settings, "llm_provider", "openai")
    with pytest.raises(LLMError, match="Unknown LLM_PROVIDER"):
        llm_module.get_llm()
    llm_module.get_llm.cache_clear()  # don't leave a broken client cached for other tests
