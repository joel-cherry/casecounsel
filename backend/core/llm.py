"""One small interface over the LLM providers (D-033, D-035).

    from core.llm import ask_structured
    result = ask_structured(system, prompt, QueryPlan, models=settings.llm_query_model,
                            thinking="minimal", timeout_seconds=15)
    plan = result.value          # a validated QueryPlan instance
    result.model                 # which model actually answered

`LLM_PROVIDER` in .env picks Gemini (`google-genai` SDK) or Claude (`anthropic`
SDK). Nothing outside this file imports either SDK, so switching providers is
a config change.

A model setting can be a comma-separated list, "best first":
    LLM_ANSWER_MODEL=gemini-3.5-flash,gemini-3-flash-preview
If a model is overloaded, rate-limited or too slow, the next one is tried.
(On Gemini's free tier, availability changes minute to minute; D-035.)

Errors become three exception types the rest of the app understands:
- LLMUnavailable: overloaded, rate-limited, timed out (trying again later may work)
- LLMBlocked:     the provider's safety system refused to answer
- LLMError:       anything else (bad key, unknown model, unusable output)
"""

import logging
import time
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Generic, TypeVar

from pydantic import BaseModel, ValidationError

from core.config import settings

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)
THINKING_LEVELS = ("minimal", "low", "medium", "high")


class LLMError(Exception):
    """The LLM call failed. The message is safe to show to users (it never contains keys)."""


class LLMUnavailable(LLMError):
    """Overloaded, rate-limited or timed out: trying again later may work."""


class LLMBlocked(LLMError):
    """The provider's safety filters refused to answer."""


@dataclass
class LLMResult(Generic[T]):
    value: T
    model: str
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    attempts: list[str] = field(default_factory=list)  # e.g. ["gemini-3.5-flash: busy (503)", ...]


def model_chain(setting: str) -> list[str]:
    """ "a, b ,c" -> ["a", "b", "c"]"""
    return [m.strip() for m in setting.split(",") if m.strip()]


# ------------------------------------------------------------------ Gemini


class GeminiLLM:
    # Finish reasons meaning "the safety system stopped this", not "the answer is done".
    BLOCKED_REASONS = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"}
    UNAVAILABLE_CODES = {408, 429, 500, 502, 503, 504}

    def __init__(self, api_key: str):
        from google import genai  # imported here so the other provider doesn't need this package
        from google.genai import types

        self.types = types
        self.client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                # One quick retry for "busy" answers. Not for 504 (too slow): retrying only doubles the wait.
                retry_options=types.HttpRetryOptions(
                    attempts=2, initial_delay=1.0, max_delay=3.0, http_status_codes=[429, 503]
                ),
            ),
        )

    def _config(self, system: str, schema: type[BaseModel], thinking: str | None, timeout_seconds: int):
        return self.types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            response_schema=schema,
            thinking_config=self.types.ThinkingConfig(thinking_level=thinking.upper()) if thinking else None,
            http_options=self.types.HttpOptions(timeout=timeout_seconds * 1000),  # milliseconds
        )

    def structured(
        self, system: str, prompt: str, schema: type[T], model: str, thinking: str, timeout_seconds: int
    ) -> LLMResult[T]:
        import httpx
        from google.genai import errors

        started = time.perf_counter()
        try:
            try:
                response = self.client.models.generate_content(
                    model=model, contents=prompt, config=self._config(system, schema, thinking, timeout_seconds)
                )
            except errors.ClientError as exc:
                # Some models don't accept every thinking level; use the model's default instead.
                if exc.code == 400 and "thinking level" in str(exc.message).lower():
                    response = self.client.models.generate_content(
                        model=model, contents=prompt, config=self._config(system, schema, None, timeout_seconds)
                    )
                else:
                    raise
        except errors.APIError as exc:
            if exc.code in self.UNAVAILABLE_CODES:
                raise LLMUnavailable(f"{model}: busy or too slow (HTTP {exc.code})") from exc
            raise LLMError(f"{model}: request failed (HTTP {exc.code}): {exc.message}") from exc
        except httpx.TimeoutException as exc:
            raise LLMUnavailable(f"{model}: timed out after {timeout_seconds}s") from exc
        except httpx.TransportError as exc:
            raise LLMUnavailable(f"{model}: couldn't reach the Gemini API ({type(exc).__name__})") from exc
        latency_ms = round((time.perf_counter() - started) * 1000)

        feedback = response.prompt_feedback
        if feedback and feedback.block_reason:
            raise LLMBlocked(f"Gemini blocked the request ({feedback.block_reason}).")
        if not response.candidates:
            raise LLMError(f"{model}: returned no answer.")
        finish = response.candidates[0].finish_reason
        finish_name = getattr(finish, "name", str(finish))
        if finish_name in self.BLOCKED_REASONS:
            raise LLMBlocked(f"Gemini stopped the answer ({finish_name}).")
        if finish_name == "MAX_TOKENS":
            raise LLMError(f"{model}: the answer was cut off (too long).")

        value = response.parsed
        if not isinstance(value, schema):
            try:
                value = schema.model_validate_json(response.text or "")
            except ValidationError as exc:
                raise LLMError(f"{model}: output doesn't match the expected format.") from exc
        usage = response.usage_metadata
        return LLMResult(
            value=value,
            model=model,
            latency_ms=latency_ms,
            input_tokens=usage.prompt_token_count if usage else None,
            output_tokens=usage.candidates_token_count if usage else None,
        )


# ------------------------------------------------------------------ Claude


class AnthropicLLM:
    MAX_TOKENS = 16000  # room for thinking + the JSON answer

    def __init__(self, api_key: str):
        import anthropic  # imported here so the other provider doesn't need this package

        self.anthropic = anthropic
        # The SDK retries 429/5xx with backoff itself; 1 retry, then the next model in the chain.
        self.client = anthropic.Anthropic(api_key=api_key, max_retries=1)

    def structured(
        self, system: str, prompt: str, schema: type[T], model: str, thinking: str, timeout_seconds: int
    ) -> LLMResult[T]:
        anthropic = self.anthropic
        effort = "low" if thinking == "minimal" else thinking  # Claude's effort has no "minimal"
        started = time.perf_counter()
        try:
            response = self.client.with_options(timeout=float(timeout_seconds)).messages.parse(
                model=model,
                max_tokens=self.MAX_TOKENS,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_format=schema,
                output_config={"effort": effort},
            )
        except (anthropic.RateLimitError, anthropic.InternalServerError, anthropic.APITimeoutError,
                anthropic.APIConnectionError) as exc:
            raise LLMUnavailable(f"{model}: busy, rate-limited or unreachable") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(f"{model}: request failed (HTTP {exc.status_code})") from exc
        latency_ms = round((time.perf_counter() - started) * 1000)

        if response.stop_reason == "refusal":
            raise LLMBlocked("Claude declined to answer this request.")
        if response.stop_reason == "max_tokens":
            raise LLMError(f"{model}: the answer was cut off (too long).")
        if response.parsed_output is None:
            raise LLMError(f"{model}: output doesn't match the expected format.")
        return LLMResult(
            value=response.parsed_output,
            model=model,
            latency_ms=latency_ms,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
        )


# ------------------------------------------------------------------ entry points


@lru_cache(maxsize=1)
def get_llm() -> GeminiLLM | AnthropicLLM:
    """The client for LLM_PROVIDER, created once."""
    provider = settings.llm_provider.lower()
    if provider == "gemini":
        key = settings.gemini_api_key.get_secret_value().strip() if settings.gemini_api_key else ""
        if not key:
            raise LLMError("GEMINI_API_KEY is not set in .env.")
        return GeminiLLM(key)
    if provider == "anthropic":
        key = settings.anthropic_api_key.get_secret_value().strip() if settings.anthropic_api_key else ""
        if not key:
            raise LLMError("ANTHROPIC_API_KEY is not set in .env.")
        return AnthropicLLM(key)
    raise LLMError(f"Unknown LLM_PROVIDER {settings.llm_provider!r}; use 'gemini' or 'anthropic'.")


def ask_structured(
    system: str,
    prompt: str,
    schema: type[T],
    models: str | list[str],
    thinking: str = "low",
    timeout_seconds: int | None = None,
) -> LLMResult[T]:
    """Ask for an instance of `schema`, trying each model in `models` until one is available.

    Only "unavailable" errors (busy, rate-limited, too slow) move on to the next
    model. A safety block or a broken request is raised straight away.
    """
    if thinking not in THINKING_LEVELS:
        raise ValueError(f"thinking must be one of {THINKING_LEVELS}, got {thinking!r}")
    chain = model_chain(models) if isinstance(models, str) else models
    if not chain:
        raise LLMError("No model configured (check the LLM_*_MODEL settings in .env).")
    timeout = timeout_seconds or settings.llm_timeout_seconds
    llm = get_llm()
    attempts: list[str] = []
    for model in chain:
        try:
            result = llm.structured(system, prompt, schema, model, thinking, timeout)
        except LLMUnavailable as exc:
            log.warning("%s", exc)
            attempts.append(str(exc))
            continue
        result.attempts = attempts
        return result
    raise LLMUnavailable("All configured models are busy right now: " + "; ".join(attempts))
