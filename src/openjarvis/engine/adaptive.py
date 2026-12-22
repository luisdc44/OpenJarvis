"""Opt-in owner chat routing and stateless Sol function turns."""

from __future__ import annotations

import json
import re
import time
from typing import Any

LUNA = "gpt-6-luna"
SOL = "gpt-6.2-sol"
RATES = {LUNA: (0.10, 0.50), SOL: (2.0, 10.0)}

# Commands apply only at the start of the current user turn. Do not
# rewrite the text used to verify approvals or detect secrets.
_MODE = re.compile(
    r"^\s*(?:(?:jarvis|yervis)[,.:]?\s+)?"
    r"(?:/|(?:modo|usa|use)\s+)(sol|luna)(?=[\s,.:]|$)",
    re.I,
)
_ANALYSIS = re.compile(
    r"\b(?:rentabilidad|punto de equilibrio|flujo de caja|break[- ]even|"
    r"cash flow|profitability|análisis financiero|financial analysis|"
    r"(?:analiza|revisa|analizar|review|analyze)\b.{0,60}"
    r"\b(?:contratos?|contracts?|escenarios?|scenarios?|balances?))\b",
    re.I,
)


def choose_model(
    model: str, text: str, tier: str, *, enabled: bool, owner_agent: bool
) -> str:
    if not enabled or not owner_agent or model not in {"gpt-4o-mini", LUNA, SOL}:
        return model
    if match := _MODE.match(text):
        return SOL if match[1].lower() == "sol" else LUNA
    if model == SOL or tier in {"complex", "very_complex"} or _ANALYSIS.search(text):
        return SOL
    return LUNA


def prepare_luna(params: dict) -> None:
    if params.get("model") == LUNA:
        params["reasoning_effort"] = "none"
        params.pop("temperature", None)


def _items(messages: list[dict], replay: dict) -> list[dict]:
    items: list[dict] = []
    for msg in messages:
        role = msg["role"]
        calls = msg.get("tool_calls") or []
        if role == "tool":
            items.append({
                "type": "function_call_output",
                "call_id": msg["tool_call_id"],
                "output": msg["content"] or "",
            })
            continue
        if calls and role == "assistant":
            key = tuple(call["id"] for call in calls)
            if key in replay:
                items.extend(replay[key])
                continue
        if msg.get("images"):
            raise ValueError("Sol agent routing supports text only")
        if msg["content"]:
            items.append({"role": role, "content": msg["content"]})
        for call in calls:
            fn = call["function"]
            items.append({
                "type": "function_call",
                "call_id": call["id"],
                "name": fn["name"],
                "arguments": fn["arguments"],
            })
    return items


def sol_turn(
    client: Any, messages: list[dict], max_tokens: int, tools: list, replay: dict
) -> dict:
    """Return calls for the existing executor. Never execute tools here."""
    started = time.monotonic()
    functions = [
        {"type": "function", **tool["function"], "strict": False}
        for tool in tools
    ]
    response = client.responses.create(
        model=SOL,
        input=_items(messages, replay),
        tools=functions,
        store=False,
        reasoning={"effort": "low"},
        include=["reasoning.encrypted_content"],
        max_output_tokens=max_tokens,
    )
    if response.status != "completed":
        raise RuntimeError("Sol did not complete. Check the output token limit.")
    calls = []
    for item in response.output:
        if item.type == "function_call":
            if not isinstance(json.loads(item.arguments), dict):
                raise ValueError("Expected an object for function arguments")
            calls.append({
                "id": item.call_id,
                "name": item.name,
                "arguments": item.arguments,
            })
    if calls:
        # Scoped to a single orchestrator run. Preserve encrypted reasoning
        # alongside all calls, never in chat history or traces.
        replay[tuple(call["id"] for call in calls)] = [
            item.model_dump(exclude_none=True) for item in response.output
        ]
    usage = response.usage
    prompt = usage.input_tokens if usage else 0
    completion = usage.output_tokens if usage else 0
    if not calls and not response.output_text:
        raise RuntimeError("Sol returned no usable text or calls")
    return {
        "content": response.output_text or "",
        "tool_calls": calls,
        "model": SOL,
        "finish_reason": "tool_calls" if calls else "stop",
        "usage": {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
        },
        "cost_usd": (prompt * RATES[SOL][0] + completion * RATES[SOL][1]) / 1e6,
        "ttft": time.monotonic() - started,
    }
