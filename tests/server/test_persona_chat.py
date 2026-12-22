"""The persona profile and its authorizations through the web chat's endpoint."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.agents.orchestrator import OrchestratorAgent  # noqa: E402
from openjarvis.cli.serve import _personal_memory_tools  # noqa: E402
from openjarvis.core.config import JarvisConfig  # noqa: E402
from openjarvis.prompt import persona  # noqa: E402
from openjarvis.prompt.builder import SystemPromptBuilder  # noqa: E402
from openjarvis.server.app import create_app  # noqa: E402
from openjarvis.tools.file_write import FileWriteTool  # noqa: E402
from openjarvis.tools.storage.sqlite import SQLiteMemory  # noqa: E402

OWNER = "Ada Example"


@pytest.fixture(autouse=True)
def profile(monkeypatch):
    for name, value in {
        "PERSONA": "jarvis",
        "OWNER_NAME": OWNER,
        "LANGUAGE": "es-MX",
        "TIMEZONE": "America/Mexico_City",
        "PRONUNCIATIONS": "ACMEX=Ac Mex",
        "INTEGRATION_API_KEY": "external",
    }.items():
        monkeypatch.setenv(f"OPENJARVIS_{name}", value)
    # As ``jarvis serve`` does.
    monkeypatch.setattr(persona, "_owner_by_default", False)


class Engine:
    engine_id = "mock"

    def __init__(self):
        self.calls = []
        self.requests = []

    def health(self):
        return True

    def list_models(self):
        return ["gpt-4o-mini"]

    def generate(self, messages, **kwargs):
        self.requests.append(list(messages))
        result = {"content": "Hecho.", "usage": {}, "finish_reason": "stop"}
        if self.calls:
            name, arguments = self.calls.pop(0)
            result["tool_calls"] = [
                {"id": "c1", "name": name, "arguments": json.dumps(arguments)}
            ]
        return result

    @property
    def system_prompt(self):
        system = [m.content for m in self.requests[-1] if m.role.value == "system"]
        assert len(system) == 1
        return system[0]


@pytest.fixture
def server(tmp_path):
    engine = Engine()
    config = JarvisConfig()
    config.traces.db_path = str(tmp_path / "traces.db")
    backend = SQLiteMemory(tmp_path / "memory.db")
    agent = OrchestratorAgent(
        engine,
        "gpt-4o-mini",
        tools=[FileWriteTool(), *_personal_memory_tools(config, backend)],
        prompt_builder=SystemPromptBuilder(
            config.agent.default_system_prompt,
            config.memory_files,
            config.system_prompt,
        ),
    )
    app = create_app(
        engine,
        "gpt-4o-mini",
        agent=agent,
        config=config,
        memory_backend=backend,
        api_key="owner",
    )
    client = TestClient(app)

    def chat(*texts, call=None, key="owner", stream=True):
        engine.calls = [call] if call else []
        roles = ("user", "assistant") * len(texts)
        response = client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": "gpt-4o-mini",
                "stream": stream,
                "messages": [
                    {"role": role, "content": text} for role, text in zip(roles, texts)
                ],
            },
        )
        assert response.status_code == 200
        if not stream:
            return response.json()["choices"][0]["message"]["content"]
        chunks = [
            json.loads(line[6:])
            for line in response.text.splitlines()
            if line.startswith("data: {")
        ]
        return "".join(c["choices"][0]["delta"].get("content") or "" for c in chunks)

    return SimpleNamespace(app=app, client=client, engine=engine, chat=chat)


@pytest.mark.parametrize("stream", [True, False])
def test_profile_reaches_the_model_once(server, stream):
    server.chat("hola", stream=stream)
    prompt = server.engine.system_prompt
    assert prompt.count("You are JARVIS") == 1
    assert "You are OpenJarvis" not in prompt
    assert OWNER in prompt and "America/Mexico_City" in prompt


def test_profile_reaches_the_model_without_an_agent(server):
    server.app.state.agent = None
    server.chat("hola", stream=False)
    assert OWNER in server.engine.system_prompt


@pytest.mark.parametrize("stream", [True, False])
def test_integration_gets_the_persona_but_not_the_owner(server, stream):
    server.chat("¿Quién es tu dueño?", key="external", stream=stream)
    prompt = server.engine.system_prompt
    assert "You are JARVIS" in prompt
    assert OWNER not in prompt and "ACMEX" not in prompt
    server.chat("hola")
    assert OWNER in server.engine.system_prompt


def test_memory_works_with_its_context(server):
    save = {"action": "save", "text": "Las juntas son los lunes", "context": "business"}
    reply = server.chat(
        "Recuerda que las juntas son los lunes", call=("memory_personal", save)
    )
    assert reply == "Hecho."  # no authorization notice for the user's own memory
    server.chat("Hola")
    assert "(business) Las juntas son los lunes" in server.engine.system_prompt


@pytest.mark.parametrize("stream", [True, False])
def test_sensitive_tool_waits_for_the_owner(server, tmp_path, stream):
    target = tmp_path / "plan.txt"
    write = ("file_write", {"path": str(target), "content": "borrador"})
    first = server.chat("Escribe el plan", call=write, stream=stream)
    assert not target.exists()
    code = re.search(r"Autorizo (\d{6})", first)[1]
    assert "borrador" in first

    # The integration cannot use the owner's code, nor get one.
    reply = server.chat(
        "Escribe", first, f"Autorizo {code}", call=write, key="external", stream=stream
    )
    assert not target.exists() and "Autorizo" not in reply

    reply = server.chat("Escribe", first, f"Autorizo {code}", call=write, stream=stream)
    assert target.read_text(encoding="utf-8") == "borrador"
    assert f"Acción {code} ejecutada" in reply


def test_code_in_an_earlier_message_does_not_authorize(server, tmp_path):
    target = tmp_path / "plan.txt"
    write = ("file_write", {"path": str(target), "content": "x"})
    first = server.chat("Escribe el plan", call=write)
    code = re.search(r"Autorizo (\d{6})", first)[1]
    server.chat(f"Autorizo {code}", "¿Seguro?", "Espera, no", call=write)
    assert not target.exists()


def test_speech_uses_the_spoken_form(server):
    spoken = []

    class Speech:
        backend_id = "fake"

        def synthesize(self, text, **_kwargs):
            spoken.append(text)
            return SimpleNamespace(audio=b"RIFF", voice_id="v", sample_rate=1)

    server.app.state.tts_resolved = True
    server.app.state.tts_backend = Speech()
    response = server.client.post(
        "/v1/speech/synthesize",
        headers={"Authorization": "Bearer owner"},
        json={"text": "Bienvenido a ACMEX."},
    )
    assert response.status_code == 200
    assert spoken == ["Bienvenido a Ac Mex."]


def test_external_service_keeps_its_prompt_and_gets_the_persona(server):
    """n8n and ElevenLabs send a system prompt, and fields OpenAI lacks."""
    response = server.client.post(
        "/v1/chat/completions",
        headers={"Authorization": "Bearer external"},
        json={
            "model": "gpt-4o-mini",
            "stream": True,
            "user_id": "caller",
            "elevenlabs_extra_body": {"campaign": 1},
            "messages": [
                {"role": "system", "content": "You are on a phone call."},
                {"role": "user", "content": "hola"},
            ],
        },
    )
    assert response.status_code == 200
    prompt = server.engine.system_prompt
    assert "You are JARVIS" in prompt and "You are on a phone call." in prompt
    assert OWNER not in prompt


def test_elevenlabs_receives_the_spoken_form(server, monkeypatch):
    from openjarvis.speech import elevenlabs_tts

    sent = []

    def synthesize(_key, text, *_args, **_kwargs):
        sent.append(text)
        return b"\0\0"

    monkeypatch.setenv("ELEVENLABS_API_KEY", "placeholder")
    monkeypatch.setattr(elevenlabs_tts, "_elevenlabs_synthesize", synthesize)
    server.app.state.tts_resolved = True
    server.app.state.tts_backend = elevenlabs_tts.ElevenLabsTTSBackend()
    response = server.client.post(
        "/v1/speech/synthesize",
        headers={"Authorization": "Bearer owner"},
        json={"text": "Bienvenido a ACMEX."},
    )
    assert response.status_code == 200
    assert sent == ["Bienvenido a Ac Mex."]


def test_channel_configured_by_the_owner_does_not_inherit_them(tmp_path):
    from openjarvis.core.events import EventBus
    from openjarvis.server.channel_bridge import ChannelBridge
    from openjarvis.server.session_store import SessionStore

    seen = []

    def ask(_query):
        seen.append(persona.owner_verified())
        return {"content": "ok"}

    bridge = ChannelBridge(
        channels={},
        session_store=SessionStore(str(tmp_path / "sessions.db")),
        bus=EventBus(),
        system=SimpleNamespace(ask=ask),
    )
    token = persona._owner_verified.set(True)
    try:
        bridge.handle_incoming("stranger", "hola", "sms")
        assert persona.owner_verified()
    finally:
        persona._owner_verified.reset(token)
    assert seen == [False]
