"""Check each model step by step and print full errors.

  python -m scripts.diagnose_llm
"""

import asyncio
import json
import time

import openai

from app.agent.prompts import TOOLS
from app.llm import _providers

SIMPLE = [{"role": "user", "content": "Say hello in five words."}]
TOOL_ASK = [
    {"role": "system", "content": "You are a support assistant. Use tools when needed."},
    {"role": "user", "content": "What does the Business plan cost?"},
]


def tool_round_trip(call_id: str) -> list[dict]:
    return TOOL_ASK + [
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": call_id, "type": "function",
             "function": {"name": "search_policies", "arguments": json.dumps({"question": "Business plan price"})}}]},
        {"role": "tool", "tool_call_id": call_id,
         "content": json.dumps({"chunks": [{"title": "Plans and Pricing — Business plan",
                                            "text": "Price: $80 per month plus $12 per active employee per month."}]})},
    ]


def describe(error: Exception) -> str:
    body = getattr(getattr(error, "response", None), "text", "")
    return f"{type(error).__name__}: {error} | body: {body[:600]}"


async def attempt(label, client, **kwargs):
    started = time.perf_counter()
    try:
        response = await client.chat.completions.create(**kwargs)
        if kwargs.get("stream"):
            text, tools_called = "", []
            async for chunk in response:
                if chunk.choices:
                    d = chunk.choices[0].delta
                    text += d.content or ""
                    tools_called += [tc.function.name for tc in (d.tool_calls or []) if tc.function and tc.function.name]
            out = f"text={text[:80]!r} tool_calls={tools_called}"
        else:
            m = response.choices[0].message
            out = f"text={(m.content or '')[:80]!r} tool_calls={[t.function.name for t in (m.tool_calls or [])]}"
        print(f"  OK   {label} ({time.perf_counter() - started:.1f}s): {out}")
    except Exception as error:
        print(f"  FAIL {label} ({time.perf_counter() - started:.1f}s): {describe(error)}")


async def main():
    for provider, model, client in _providers():
        client = client.with_options(timeout=60)
        print(f"\n=== {provider} / {model} ===")
        await attempt("1 simple, no stream", client, model=model, messages=SIMPLE)
        await attempt("2 simple, stream", client, model=model, messages=SIMPLE, stream=True)
        await attempt("3 stream + include_usage", client, model=model, messages=SIMPLE, stream=True,
                      stream_options={"include_usage": True})
        await attempt("4 with tools, stream", client, model=model, messages=TOOL_ASK, tools=TOOLS, stream=True)
        extra = {"extra_body": {"reasoning_effort": "low"}} if provider == "groq" else {}
        messages = tool_round_trip("call_abc123")
        if provider == "gemini":
            from app.llm import _flatten_tool_history
            messages = _flatten_tool_history(messages)
        await attempt("5 tool result round trip (as the app sends it)", client, model=model,
                      messages=messages, tools=TOOLS, stream=True, **extra)


if __name__ == "__main__":
    asyncio.run(main())
