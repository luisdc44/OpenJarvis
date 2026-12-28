"""Explicit, synthetic provider check. No server, memory or executor access."""

from __future__ import annotations

import argparse
import os
import secrets
import time

from openjarvis.engine.adaptive import LUNA, SOL


def check(engine, model: str) -> None:
    from openjarvis.core.types import Message, Role, ToolCall

    tool = {
        "type": "function",
        "function": {
            "name": "lookup_test_color",
            "description": "Return the synthetic color for this test.",
            "parameters": {"type": "object", "properties": {}},
        },
    }
    messages = [
        Message(
            role=Role.USER,
            content=(
                "Call lookup_test_color exactly once. Then reply with just "
                "the exact color string it returned."
            ),
        )
    ]
    params = {"model": model, "tools": [tool], "max_tokens": 1024}
    if model == SOL:
        params["_sol_replay"] = {}
    start = time.monotonic()
    first = engine.generate(messages, **params)
    calls = first.get("tool_calls") or []
    if len(calls) != 1 or calls[0]["name"] != "lookup_test_color":
        raise ValueError("Unexpected function request")
    call = ToolCall(**calls[0])
    # No real tool is invoked. A random suffix prevents guessed answers.
    color = "blue-" + secrets.token_hex(4)
    messages.append(
        Message(role=Role.ASSISTANT, content=first["content"], tool_calls=[call])
    )
    messages.append(Message(role=Role.TOOL, content=color, tool_call_id=call.id))
    last = engine.generate(messages, **params)
    if last.get("tool_calls") or last["content"].strip() != color:
        raise ValueError("Synthetic result not returned")
    cost = first["cost_usd"] + last["cost_usd"]
    elapsed = time.monotonic() - start
    print(f"{model} OK | two calls {elapsed:.2f}s | estimated USD {cost:.6f}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Use paid API calls")
    if not parser.parse_args().live:
        print("Offline. Pass --live to make up to four paid requests.")
        return 0
    if not os.getenv("OPENAI_API_KEY"):
        print("Missing OPENAI_API_KEY")
        return 1
    from openai import OpenAI

    from openjarvis.engine.cloud import CloudEngine

    engine = CloudEngine()
    engine._openai_client = OpenAI(max_retries=0, timeout=45)
    failed = False
    for model in (LUNA, SOL):
        try:
            check(engine, model)
        except Exception as exc:
            failed = True
            status = getattr(exc, "status_code", None)
            print(f"{model} FAILED | {type(exc).__name__} | HTTP {status}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
