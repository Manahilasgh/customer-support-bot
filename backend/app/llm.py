"""
Talks to any OpenAI-compatible chat API (Groq, OpenRouter, ...). Switch provider by changing
three settings in .env, no code changes:
  LLM_BASE_URL  e.g. https://api.groq.com/openai/v1   or  https://openrouter.ai/api/v1
  LLM_API_KEY   your key
  LLM_MODEL     a model id from that provider
"""
import asyncio
import os
from contextvars import ContextVar

import httpx


def _retry_wait(resp: httpx.Response, attempt: int, base: float) -> float:
    """Seconds to wait before retrying: the provider's Retry-After hint, else exponential backoff."""
    try:
        hinted = float(resp.headers.get("retry-after", ""))
    except ValueError:
        hinted = None
    wait = hinted if hinted is not None else base * (2 ** attempt)
    return max(0.0, min(wait, 20.0))


# Token usage of the most recent call in this request ({"prompt_tokens": .., "completion_tokens": ..})
usage_var: ContextVar[dict | None] = ContextVar("llm_usage", default=None)


class LLMError(RuntimeError):
    """Raised with a safe message (never contains the API key)."""


async def chat_complete(
    messages: list[dict],
    *,
    temperature: float = 0.0,
    max_tokens: int = 1200,
    transport: httpx.AsyncBaseTransport | None = None,   # lets tests fake the network
    retry_delay: float = 1.5,
) -> str:
    key = os.environ.get("LLM_API_KEY")
    model = os.environ.get("LLM_MODEL")
    base = os.environ.get("LLM_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
    if not key or not model:
        raise LLMError("LLM_API_KEY and LLM_MODEL must be set in .env")

    payload = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
    effort = os.environ.get("LLM_REASONING_EFFORT")   # optional, for reasoning models: low | medium | high
    if effort:
        payload["reasoning_effort"] = effort
    headers = {"Authorization": f"Bearer {key}"}

    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=30.0, transport=transport) as client:
                resp = await client.post(f"{base}/chat/completions", json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise LLMError("Could not reach the language model service") from exc

        if resp.status_code in (429, 500, 502, 503) and attempt < 2:
            await asyncio.sleep(_retry_wait(resp, attempt, retry_delay))   # honours the provider's Retry-After
            continue
        if resp.status_code == 429:
            raise LLMError("The language model service is rate-limiting requests (HTTP 429)")
        if resp.status_code != 200:
            raise LLMError(f"Language model request failed (HTTP {resp.status_code})")
        try:
            data = resp.json()
            usage_var.set(data.get("usage"))
            content = (data["choices"][0]["message"]["content"] or "").strip()
        except (KeyError, IndexError, ValueError, AttributeError) as exc:
            raise LLMError("Unexpected response from the language model service") from exc
        if not content:   # e.g. a reasoning model used its whole budget thinking
            raise LLMError("The language model returned an empty answer")
        return content
    raise LLMError("Language model service is busy, try again shortly")
