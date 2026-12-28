"""Offline checks for owner-only routing and Responses tool replay."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from openjarvis.engine.adaptive import LUNA, SOL, choose_model, prepare_luna, sol_turn


class TestAdaptiveChat(unittest.TestCase):
    def test_luna_tools(self):
        params = {"model": LUNA, "temperature": 0.9, "tools": ["test"]}
        prepare_luna(params)
        self.assertEqual(params["reasoning_effort"], "none")
        self.assertNotIn("temperature", params)
        self.assertEqual(params["tools"], ["test"])
        other = {"model": "other", "temperature": 0.9}
        prepare_luna(other)
        self.assertEqual(other, {"model": "other", "temperature": 0.9})

    def test_routing(self):
        cases = [
            ("Buenos días", "simple", LUNA),
            ("Recuerda mi color favorito", "simple", LUNA),
            ("Calcula el punto de equilibrio", "simple", SOL),
            ("Revisa el contrato", "simple", SOL),
            ("Cuéntame más", "complex", SOL),
            ("/luna analiza la rentabilidad", "complex", LUNA),
            ("Jarvis, modo Sol, dame opciones", "simple", SOL),
            ("Yervis, usa Luna para revisar contratos", "complex", LUNA),
            ("The sun is sol", "simple", LUNA),
            ("Modo soltero", "simple", LUNA),
            ("Analyze these scenarios", "moderate", SOL),
        ]
        for text, tier, expected in cases:
            with self.subTest(text=text):
                model = choose_model(
                    "gpt-4o-mini", text, tier, enabled=True, owner_agent=True
                )
                self.assertEqual(model, expected)

    def test_unchanged(self):
        for model, enabled, owner in [
            ("gpt-4o-mini", False, True),
            ("gpt-4o-mini", True, False),
            ("local", True, True),
        ]:
            result = choose_model(
                model, "/sol hi", "complex", enabled=enabled, owner_agent=owner
            )
            self.assertEqual(result, model)

    def test_tool_round_trip(self):
        client = Mock()
        create = client.responses.create
        usage = SimpleNamespace(input_tokens=3000, output_tokens=200)
        reasoning = Mock(type="reasoning")
        reasoning.model_dump.return_value = {
            "type": "reasoning", "encrypted_content": "opaque"
        }
        call = Mock(type="function_call", arguments="{}", call_id="c1")
        call.name = "memory_personal"
        call.model_dump.return_value = {"type": "function_call", "call_id": "c1"}
        create.return_value = SimpleNamespace(
            status="completed", output=[reasoning, call], output_text="", usage=usage
        )
        tools = [{"type": "function", "function": {"name": "memory_personal"}}]
        messages = [{"role": "user", "content": "What do you remember?"}]
        replay = {}
        result = sol_turn(client, messages, 1024, tools, replay)
        self.assertEqual(result["tool_calls"][0]["id"], "c1")
        self.assertAlmostEqual(result["cost_usd"], 0.008)
        self.assertFalse(create.call_args.kwargs["store"])
        self.assertNotIn("opaque", str(result))
        messages.extend([
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c1"}]},
            {"role": "tool", "content": "blue", "tool_call_id": "c1"},
        ])
        create.return_value = SimpleNamespace(
            status="completed", output=[], output_text="blue", usage=usage
        )
        second = sol_turn(client, messages, 1024, tools, replay)
        self.assertEqual(second["content"], "blue")
        items = create.call_args.kwargs["input"]
        self.assertEqual(items[1]["encrypted_content"], "opaque")
        self.assertEqual(items[-1]["output"], "blue")
        self.assertEqual(items[-1]["call_id"], "c1")

    def test_incomplete_never_executes(self):
        client = Mock()
        client.responses.create.return_value.status = "incomplete"
        with self.assertRaises(RuntimeError):
            sol_turn(client, [], 1024, [], {})
        client.responses.create.assert_called_once()
