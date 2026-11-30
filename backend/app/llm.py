"""LLM calls with streaming, tool calling, and automatic fallback.

Both providers speak the OpenAI-compatible API, so one client works for both.
PRIMARY_PROVIDER (setting) picks which goes first; the others are backups, tried in
order when a provider times out, hits a rate limit, or returns a server error.
- openai: OPENAI_MODEL (paid tier, reliable and high rate limits) - primary
- groq:   BACKUP_MODEL (openai/gpt-oss-120b, free tier), reasoning effort low
- gemini: CHAT_MODEL via Google's OpenAI-compatible endpoint (free tier)
Switching provider order is a settings change, not a code change.

Why a paid primary: testing on 2026-11-29 showed gemini-3.8-flash returning 503
"high demand" and timeouts, and Groq's free tier hitting its tokens-per-minute
limit within one multi-tool conversation. A live demo needs a paid tier;
the free tiers stay as backups.
"""

import asyncio
import os
import time
from dataclasses import dataclass, field
from typing import Callable

import openai
from openai import AsyncOpenAI

from app.config import get_settings

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
TIMEOUT_SECONDS = 25

Emit = Callable[[str, dict], None]


@dataclass
class LLMResult:
    text: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    provider: str = ""
    model: str = ""


def _providers() -> list[tuple[str, str, AsyncOpenAI]]:
    """Providers in the order to try them: PRIMARY_PROVIDER first, then the others.

    Providers without an API key are skipped.
    """
    s = get_settings()
    options = {
        "openai": (os.getenv("OPENAI_API_KEY", ""), os.getenv("OPENAI_MODEL", ""), None),
        "groq": (s.groq_api_key, s.backup_model, GROQ_BASE_URL),
        "gemini": (s.gemini_api_key, s.chat_model, GEMINI_BASE_URL),
    }
    primary = os.getenv("PRIMARY_PROVIDER", "openai")
    order = [primary] + [name for name in ("openai", "groq", "gemini") if name != primary]
    providers = []
    for name in order:
        key, model, base_url = options[name]
        if key and model:
            client = AsyncOpenAI(api_key=key, base_url=base_url, timeout=TIMEOUT_SECONDS, max_retries=0)
            providers.append((name, model, client))
    return providers


def _flatten_tool_history(messages: list[dict]) -> list[dict]:
    """Rewrite tool calls and results as plain text.

    Gemini 3 models reject replayed tool calls that lack their own "thought
    signature" (for example calls made by Groq earlier in the turn). Turning them
    into text keeps all the facts and works with any provider.
    """
    flat = []
    for m in messages:
        if m["role"] == "assistant" and m.get("tool_calls"):
            calls = "; ".join(f'{c["function"]["name"]}({c["function"]["arguments"]})' for c in m["tool_calls"])
            flat.append({"role": "assistant", "content": f'{m.get("content") or ""}\n[I called: {calls}]'.strip()})
        elif m["role"] == "tool":
            flat.append({"role": "user", "content": f"[Tool result]\n{m['content']}"})
        else:
            flat.append(m)
    return flat


# List prices in USD per 1M tokens (input, output), used for the cost estimate shown in
# the observability drawer. Check the providers' pricing pages; update if prices change.
PRICES_PER_MILLION = {
    "gpt-4.1-mini": (0.40, 1.60),
    "openai/gpt-oss-120b": (0.15, 0.60),
}
FREE_TIER_PROVIDERS = {"groq", "gemini"}  # we use their free tiers: actual cost $0


def estimate_cost(provider: str, model: str, input_tokens: int, output_tokens: int) -> dict:
    price_in, price_out = PRICES_PER_MILLION.get(model, (0.0, 0.0))
    list_cost = (input_tokens * price_in + output_tokens * price_out) / 1_000_000
    actual = 0.0 if provider in FREE_TIER_PROVIDERS else list_cost
    return {"cost_usd": round(actual, 6), "list_price_cost_usd": round(list_cost, 6),
            "free_tier": provider in FREE_TIER_PROVIDERS}


class SimulatedFailure(Exception):
    """Raised on purpose by the break-it panel to demonstrate fallbacks."""


RETRYABLE = (openai.APITimeoutError, openai.APIConnectionError, openai.RateLimitError,
             openai.InternalServerError, SimulatedFailure)


async def _stream_once(client, model, messages, tools, emit: Emit, provider: str) -> tuple[LLMResult, dict]:
    started = time.perf_counter()
    first_token_at = None
    result = LLMResult(provider=provider, model=model)
    calls: dict[int, dict] = {}
    usage = None

    if provider == "gemini":
        messages = _flatten_tool_history(messages)
    kwargs = dict(model=model, messages=messages, stream=True)
    if provider != "openai":
        kwargs["temperature"] = 0.2  # some OpenAI reasoning models only accept the default
    if tools:
        kwargs["tools"] = tools
    if provider == "groq":
        kwargs["extra_body"] = {"reasoning_effort": "low"}  # gpt-oss thinks less: faster, fewer tokens
    try:
        stream = await client.chat.completions.create(**kwargs, stream_options={"include_usage": True})
    except openai.BadRequestError as e:
        if "stream_options" not in str(e):
            raise
        stream = await client.chat.completions.create(**kwargs)

    async for chunk in stream:
        if getattr(chunk, "usage", None):
            usage = chunk.usage
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta
        if delta.content:
            if first_token_at is None:
                first_token_at = time.perf_counter()
            result.text += delta.content
            emit("token", {"text": delta.content})
        for tc in delta.tool_calls or []:
            index = tc.index if tc.index is not None else len(calls)
            entry = calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
            if tc.id:
                entry["id"] = tc.id
            if tc.function and tc.function.name:
                entry["name"] = tc.function.name
            if tc.function and tc.function.arguments:
                entry["arguments"] += tc.function.arguments
            if first_token_at is None:
                first_token_at = time.perf_counter()

    result.tool_calls = [
        {"id": c["id"] or f"call_{i}", "name": c["name"], "arguments": c["arguments"] or "{}"}
        for i, c in sorted(calls.items())
    ]
    prompt_chars = sum(len(str(m.get("content") or "")) for m in messages)
    output_chars = len(result.text) + sum(len(c["arguments"]) for c in result.tool_calls)
    stats = {
        "latency_ms": round((time.perf_counter() - started) * 1000),
        "first_token_ms": round((first_token_at - started) * 1000) if first_token_at else None,
        "input_tokens": getattr(usage, "prompt_tokens", None) or prompt_chars // 4,
        "output_tokens": getattr(usage, "completion_tokens", None) or output_chars // 4,
        "tokens_estimated": usage is None,
    }
    return result, stats


def _retry_after_seconds(error: Exception) -> float | None:
    """Read how long the provider asks us to wait (Retry-After header), if it says."""
    response = getattr(error, "response", None)
    value = response.headers.get("retry-after") if response is not None else None
    try:
        return max(1.0, float(value)) if value else None
    except ValueError:
        return None


async def stream_chat(messages: list[dict], tools: list[dict] | None, emit: Emit,
                      faults: set[str] | None = None) -> LLMResult:
    """Try the primary model, fall back to the backup on timeouts, rate limits, 5xx errors."""
    faults = faults or set()
    errors = []
    for position, (provider, model, client) in enumerate(_providers()):
        try:
            if position == 0 and "llm_timeout" in faults:
                raise SimulatedFailure("timeout (simulated)")
            if position == 0 and "llm_rate_limit" in faults:
                raise SimulatedFailure("429 rate limit (simulated)")
            try:
                result, stats = await _stream_once(client, model, messages, tools, emit, provider)
            except openai.RateLimitError as error:
                wait = _retry_after_seconds(error)
                if wait is None or wait > 12:
                    raise
                emit("notice", {"message": f"{provider} rate limit: waiting {wait:.0f}s and retrying"})
                await asyncio.sleep(wait)
                result, stats = await _stream_once(client, model, messages, tools, emit, provider)
            stats.update(estimate_cost(provider, model, stats["input_tokens"], stats["output_tokens"]))
            emit("trace", {"type": "llm", "provider": provider, "model": model, **stats,
                           "fallback_used": position > 0,
                           "prompt": messages[-6:]})
            return result
        except RETRYABLE as error:
            reason = str(error) if isinstance(error, SimulatedFailure) else type(error).__name__
            errors.append(f"{provider}: {reason}")
            emit("fallback", {"from": provider, "reason": reason})
    raise RuntimeError("All models failed: " + "; ".join(errors))
