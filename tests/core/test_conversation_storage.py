"""``OPENJARVIS_STORE_CONVERSATIONS`` keeps chat text off the disk."""

from __future__ import annotations

import pytest

from openjarvis.core.config import load_config


@pytest.mark.parametrize(
    ("value", "enabled"),
    [
        (None, True),
        ("", True),
        ("true", True),
        ("false", False),
        ("0", False),
        (" OFF ", False),
        ("flase", False),
    ],
)
def test_variable_turns_traces_off(tmp_path, monkeypatch, value, enabled):
    monkeypatch.delenv("OPENJARVIS_STORE_CONVERSATIONS", raising=False)
    if value is not None:
        monkeypatch.setenv("OPENJARVIS_STORE_CONVERSATIONS", value)
    config = load_config(tmp_path / "missing.toml")
    assert config.traces.enabled is enabled
    assert config.agent.context_from_memory is True


def test_variable_cannot_override_a_config_that_disables_traces(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text("[traces]\nenabled = false\n", encoding="utf-8")
    monkeypatch.setenv("OPENJARVIS_STORE_CONVERSATIONS", "true")
    assert load_config(path).traces.enabled is False
