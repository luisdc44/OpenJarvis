"""The persona profile: public personality, private owner details."""

from __future__ import annotations

import contextvars
import hashlib
from pathlib import Path

import pytest

from openjarvis.core.config import JarvisConfig
from openjarvis.prompt import persona
from openjarvis.prompt.builder import SystemPromptBuilder

OWNER = "Ada Example"


@pytest.fixture
def profile(monkeypatch):
    monkeypatch.setattr(persona, "_owner_by_default", True)
    for name, value in {
        "PERSONA": "jarvis",
        "OWNER_NAME": OWNER,
        "OWNER_ADDRESS": "señora, Ada",
        "LANGUAGE": "es-MX",
        "SECOND_LANGUAGE": "en",
        "TIMEZONE": "America/Mexico_City",
        "PRONUNCIATIONS": "ACMEX=Ac Mex",
        "PERSONA_NOTES": "Prefers tables for figures.",
    }.items():
        monkeypatch.setenv(f"OPENJARVIS_{name}", value)


def _builder(template=None, **kwargs):
    config = JarvisConfig()
    if template is None:
        template = config.agent.default_system_prompt
    return SystemPromptBuilder(template, config.memory_files, **kwargs)


def test_without_profile_the_prompt_is_unchanged(monkeypatch):
    monkeypatch.delenv("OPENJARVIS_PERSONA", raising=False)
    monkeypatch.setenv("OPENJARVIS_OWNER_NAME", OWNER)
    prompt = _builder().build()
    assert prompt.startswith("You are OpenJarvis")
    assert OWNER not in prompt


def test_profile_reaches_the_prompt(profile):
    prompt = _builder().build()
    assert "You are JARVIS" in prompt
    assert "You are OpenJarvis" not in prompt  # contradicts the profile
    for text in (OWNER, '"señora", "Ada"', "Mexican Spanish", "English"):
        assert text in prompt
    assert '"ACMEX" is pronounced "Ac Mex"' in prompt
    assert "Prefers tables for figures." in prompt
    assert "America/Mexico_City" in prompt
    assert "explicit authorization" in prompt and "memory_personal" in prompt


def test_written_template_and_self_assembled_prompts_keep_theirs(profile):
    builder = _builder("Always cite the ticket number.")
    assert "Always cite the ticket number." in builder.build()
    assert "You are JARVIS" in builder.persona_sections()
    assert "profile" in [section.name for section in builder.sections()]


def test_same_builder_hides_the_owner_from_other_callers(profile):
    builder = _builder()
    assert OWNER in builder.build()

    def as_stranger():
        persona.set_owner_verified(False)
        return builder.build()

    prompt = contextvars.copy_context().run(as_stranger)
    assert "You are JARVIS" in prompt
    for private in (OWNER, "señora", "ACMEX", "Prefers tables"):
        assert private not in prompt
    assert OWNER in builder.build()


def test_server_requires_verification(profile, monkeypatch):
    persona.require_owner_verification()
    assert OWNER not in _builder().build()


def test_custom_personality_cannot_remove_the_rules(profile, tmp_path, monkeypatch):
    path = tmp_path / "mine.md"
    path.write_text("You are Edwin, señor.", encoding="utf-8")
    monkeypatch.setenv("OPENJARVIS_PERSONA_FILE", str(path))
    prompt = _builder().build()
    assert "You are Edwin, señor." in prompt
    assert "British" not in prompt
    assert "explicit authorization" in prompt


@pytest.mark.parametrize(
    "requested, label",
    [
        ("jarvis", "jarvis v2"),
        ("JARVIS@1", "jarvis v1"),
        ("jarvis@2", "jarvis v2"),
        ("jarvis@99", "jarvis v2"),
    ],
)
def test_versions(monkeypatch, requested, label):
    monkeypatch.setenv("OPENJARVIS_PERSONA", requested)
    assert persona.active_persona().label == label


def test_bad_configuration_falls_back(profile, monkeypatch, tmp_path):
    monkeypatch.setenv("OPENJARVIS_PERSONA", "../../etc/passwd")
    monkeypatch.setenv("OPENJARVIS_PERSONA_FILE", str(tmp_path / "missing.md"))
    monkeypatch.setenv("OPENJARVIS_TIMEZONE", "Mars/Olympus")
    active = persona.active_persona()
    assert active.name == "jarvis" and active.timezone == ""
    assert "You are JARVIS" in active.personality


def test_label_and_template_hold_nothing_private(profile):
    assert OWNER not in persona.active_persona().label
    for path in Path(persona.__file__).parent.joinpath("personas").glob("*.md"):
        assert "OPENJARVIS_OWNER" not in path.read_text(encoding="utf-8")


def test_spoken_text(profile, monkeypatch):
    assert persona.spoken_text("ACMEX y acmex, no ACMEXX") == (
        "Ac Mex y Ac Mex, no ACMEXX"
    )
    monkeypatch.delenv("OPENJARVIS_PERSONA")
    assert persona.spoken_text("ACMEX") == "ACMEX"


@pytest.mark.parametrize("version", ["1", "2"])
def test_rules_come_first_and_win(profile, monkeypatch, version):
    monkeypatch.setenv("OPENJARVIS_PERSONA", f"jarvis@{version}")
    prompt = _builder().build()
    order = [
        prompt.index(text)
        for text in (
            "### Honesty",
            "### Autonomy",
            "### Memory",
            "the rules win",
            "## Identity",
            "Prefers tables for figures.",
        )
    ]
    assert order == sorted(order)


def test_safety_rules_are_word_for_word_those_of_v1():
    """Changing the manner must not change these by accident."""
    digest = hashlib.sha256(persona._RULES.encode("utf-8")).hexdigest()
    assert digest == "fd43e78f3b7e9cc9aa3b83066a3e83cf1ed64be8dde6dd25a18b361571800101"


def test_examples_use_the_owners_form_of_address_only_for_the_owner(profile):
    active = persona.active_persona()
    owner = active.render(for_owner=True)
    other = active.render(for_owner=False)
    assert "Buenas, señora. Todo en orden" in owner
    assert "Buenas. Todo en orden" in other
    assert "{address}" not in owner + other
    assert "señora" not in other and OWNER not in other


def test_notes_status_reports_a_cut_without_the_content(monkeypatch):
    monkeypatch.delenv("OPENJARVIS_PERSONA_NOTES", raising=False)
    assert persona.notes_status() == "no notes"
    monkeypatch.setenv("OPENJARVIS_PERSONA_NOTES", "x" * 2000)
    assert persona.notes_status() == "notes: 2000 characters"
    monkeypatch.setenv("OPENJARVIS_PERSONA_NOTES", "secret" * 400)
    assert persona.notes_status() == "notes CUT to 2000 of 2400 characters"
