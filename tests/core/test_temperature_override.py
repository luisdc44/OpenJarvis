"""``OPENJARVIS_TEMPERATURE`` reaches the model without a config file."""

from __future__ import annotations

import pytest

from openjarvis.agents.orchestrator import OrchestratorAgent
from openjarvis.core.config import load_config


@pytest.mark.parametrize(
    "value, expected",
    [
        (None, 0.7),
        ("", 0.7),
        ("0", 0.0),
        ("0.9", 0.9),
        ("2.5", 0.7),
        ("-1", 0.7),
        ("nan", 0.7),
        ("0,9", 0.7),
    ],
)
def test_override(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("OPENJARVIS_TEMPERATURE", raising=False)
    else:
        monkeypatch.setenv("OPENJARVIS_TEMPERATURE", value)
    load_config.cache_clear()
    assert load_config().intelligence.temperature == expected

    sent = []

    class Engine:
        engine_id = "mock"

        def generate(self, messages, **kwargs):
            sent.append(kwargs["temperature"])
            return {"content": "ok", "usage": {}}

    OrchestratorAgent(Engine(), "gpt-4o-mini").run("hola")
    assert sent == [expected]
