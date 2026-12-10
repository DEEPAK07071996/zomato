"""OpenAI-compatible chat client. This project calls Groq."""

from __future__ import annotations

import logging
import time

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


class LLMError(Exception):
    def __init__(self, reason: str, latency_ms: int) -> None:
        super().__init__(reason)
        self.reason = reason
        self.latency_ms = latency_ms


class LLMCompletion:
    def __init__(self, content: str, latency_ms: int) -> None:
        self.content = content
        self.latency_ms = latency_ms


def complete(messages: list[dict[str, str]]) -> LLMCompletion:
    """Call the chat completions endpoint and return the message text.

    Logs model, HTTP status, latency, and token counts. Does not log the API key or message text.
    """
    model = settings.llm_model
    started = time.perf_counter()
    completion_limit = _completion_limit(messages)

    def elapsed() -> int:
        return int((time.perf_counter() - started) * 1000)

    api_key = settings.llm_api_key.strip()
    if not api_key:
        latency_ms = elapsed()
        logger.info("llm_call model=%s status=missing_api_key latency_ms=%d", model, latency_ms)
        raise LLMError("missing_api_key", latency_ms)

    url = f"{settings.llm_base_url.rstrip('/')}/chat/completions"
    try:
        with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
            response = client.post(
                url,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=_request_body(model, messages, completion_limit),
            )
    except httpx.TimeoutException as exc:
        latency_ms = elapsed()
        logger.info("llm_call model=%s status=timeout latency_ms=%d", model, latency_ms)
        raise LLMError("timeout", latency_ms) from exc
    except httpx.HTTPError as exc:
        latency_ms = elapsed()
        logger.info("llm_call model=%s status=network_error latency_ms=%d", model, latency_ms)
        raise LLMError("network_error", latency_ms) from exc

    latency_ms = elapsed()
    try:
        payload = response.json()
    except ValueError:
        payload = None
    prompt_tokens, completion_tokens = _usage(payload)
    logger.info(
        "llm_call model=%s status=%s latency_ms=%d max_completion_tokens=%d prompt_tokens=%s completion_tokens=%s",
        model,
        response.status_code,
        latency_ms,
        completion_limit,
        prompt_tokens,
        completion_tokens,
    )
    if response.status_code >= 400:
        raise LLMError(f"http_{response.status_code}", latency_ms)

    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError("invalid_response", latency_ms) from exc

    if isinstance(content, list):
        content = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part) for part in content
        )
    if not isinstance(content, str) or not content.strip():
        raise LLMError("empty_content", latency_ms)
    return LLMCompletion(content, latency_ms)


def _request_body(model: str, messages: list[dict[str, str]], completion_limit: int) -> dict:
    body: dict = {
        "model": model,
        "messages": messages,
        "max_completion_tokens": completion_limit,
        "temperature": 0.5,
        "response_format": {"type": "json_object"},
    }
    effort = settings.llm_reasoning_effort.strip().lower()
    # Only gpt-oss accepts low/medium/high. Other models reject the field with HTTP 400.
    if effort and "gpt-oss" in model.casefold():
        body["reasoning_effort"] = effort
    return body


def _completion_limit(messages: list[dict[str, str]]) -> int:
    """Output budget for a short JSON list, including a little low-effort reasoning.

    The ceiling is the setting, so one call cannot ask for thousands of completion tokens
    against an 8K token-per-minute limit.
    """
    count = _restaurant_count(messages)
    needed = 256 + 32 * count
    ceiling = max(64, settings.llm_max_completion_tokens)
    return min(needed, ceiling)


def _restaurant_count(messages: list[dict[str, str]]) -> int:
    if not messages:
        return 1
    user = messages[-1].get("content", "")
    marker = "Restaurants:\n"
    body = user.split(marker, 1)[1] if marker in user else user
    count = body.count('"id":')
    return max(1, min(count, 8))


def _usage(payload: object) -> tuple[object, object]:
    if not isinstance(payload, dict):
        return "-", "-"
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return "-", "-"
    return usage.get("prompt_tokens", "-"), usage.get("completion_tokens", "-")
