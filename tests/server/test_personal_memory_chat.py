"""Personal memory through the HTTP chat the web UI uses."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.agents.orchestrator import OrchestratorAgent  # noqa: E402
from openjarvis.cli.serve import (  # noqa: E402
    _build_serve_tools,
    _personal_memory_tools,
)
from openjarvis.core.config import JarvisConfig  # noqa: E402
from openjarvis.server.app import create_app  # noqa: E402
from openjarvis.tools.storage.sqlite import SQLiteMemory  # noqa: E402

KEY = "test-key"


class ScriptedEngine:
    """Calls the tool once per queued call, then answers with ``reply``."""

    engine_id = "mock"

    def __init__(self):
        self.calls = []
        self.reply = "ok"
        self.requests = []

    def health(self):
        return True

    def list_models(self):
        return ["test-model"]

    def generate(self, messages, **kwargs):
        self.requests.append((list(messages), kwargs))
        result = {
            "content": self.reply,
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            "model": "test-model",
            "finish_reason": "stop",
        }
        if self.calls:
            arguments = json.dumps(self.calls.pop(0))
            result["tool_calls"] = [
                {"id": "c1", "name": "memory_personal", "arguments": arguments}
            ]
        return result

    @property
    def system_prompt(self):
        messages, _ = self.requests[-1]
        return "\n".join(m.content for m in messages if m.role.value == "system")


class Server:
    def __init__(self, tmp_path, principal=None):
        self.engine = ScriptedEngine()
        self.config = JarvisConfig()
        self.config.traces.db_path = str(tmp_path / "traces.db")
        self.backend = SQLiteMemory(tmp_path / "memory.db")
        agent = OrchestratorAgent(
            self.engine,
            "test-model",
            tools=_personal_memory_tools(self.config, self.backend),
        )
        app = create_app(
            self.engine,
            "test-model",
            agent=agent,
            config=self.config,
            memory_backend=self.backend,
            api_key="" if principal else KEY,
        )
        if principal:

            @app.middleware("http")
            async def authenticate(request, call_next):
                request.state.principal = principal
                return await call_next(request)

        self.app = app
        self.client = TestClient(app, headers={"Authorization": f"Bearer {KEY}"})

    def chat(self, text, *, calls=(), reply="ok", stream=True):
        self.engine.calls = list(calls)
        self.engine.reply = reply
        response = self.client.post(
            "/v1/chat/completions",
            json={
                "model": "test-model",
                "stream": stream,
                "messages": [{"role": "user", "content": text}],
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

    def entries(self):
        return self.client.get("/v1/memory/stats").json()["entries"]


SAVE = {"action": "save", "text": "Mi color favorito es azul"}


@pytest.mark.parametrize("stream", [True, False])
def test_saved_memory_reaches_another_conversation(tmp_path, stream):
    server = Server(tmp_path)
    assert server.entries() == 0
    reply = server.chat(
        "Recuerda que mi color favorito es azul",
        calls=[SAVE],
        reply="Lo he guardado.",
        stream=stream,
    )
    assert reply == "Lo he guardado."
    assert server.entries() == 1

    # A new conversation carries no history, and a new server no state.
    restarted = Server(tmp_path)
    restarted.chat("¿Cómo debería pintar la pared?", stream=stream)
    assert "Mi color favorito es azul" in restarted.engine.system_prompt


def test_update_and_delete_change_what_is_recalled(tmp_path):
    server = Server(tmp_path)
    server.chat("Recuerda mi color", calls=[SAVE])
    server.chat(
        "Cambia mi color favorito a verde",
        calls=[
            {"action": "update", "target": "color", "text": "Mi color es verde"},
        ],
    )
    server.chat("hola")
    assert "verde" in server.engine.system_prompt
    assert "azul" not in server.engine.system_prompt

    server.chat("Olvida mi color", calls=[{"action": "delete", "target": "color"}])
    server.chat("hola")
    assert "verde" not in server.engine.system_prompt
    assert server.entries() == 0


def test_unconfirmed_write_is_not_presented_as_saved(tmp_path, monkeypatch):
    server = Server(tmp_path)
    claim = "He guardado tu color."
    assert "Aviso" in server.chat("Recuerda mi color", reply=claim)

    def broken(*args, **kwargs):
        raise RuntimeError("readonly database")

    monkeypatch.setattr(server.backend, "replace_source", broken)
    assert "Aviso" in server.chat("Recuerda mi color", calls=[SAVE], reply=claim)
    assert server.entries() == 0


def test_password_is_neither_remembered_nor_traced(tmp_path):
    server = Server(tmp_path)
    server.chat(
        "Recuerda que mi contraseña es Tigre99",
        calls=[{"action": "save", "text": "Mi contraseña es Tigre99"}],
        reply="No puedo guardar contraseñas.",
    )
    assert server.entries() == 0
    server.chat("hola")
    assert server.app.state.trace_store.count() == 1
    for path in tmp_path.iterdir():
        assert b"Tigre99" not in path.read_bytes()


def test_ordinary_chat_stores_nothing(tmp_path):
    server = Server(tmp_path)
    server.chat("Me gusta el café", calls=[{"action": "save", "text": "Café"}])
    assert server.entries() == 0


def test_users_are_isolated(tmp_path):
    ana, luis = Server(tmp_path, "ana"), Server(tmp_path, "luis")
    ana.chat("Recuerda mi color", calls=[SAVE])

    luis.chat("¿Cuál es mi color favorito?")
    assert "azul" not in luis.engine.system_prompt
    luis.chat("Olvida todo", calls=[{"action": "delete_all"}])
    query = {"query": "color favorito"}
    assert luis.client.post("/v1/memory/search", json=query).json()["results"] == []

    ana.chat("¿Cuál es mi color favorito?")
    assert "azul" in ana.engine.system_prompt
    (found,) = ana.client.post("/v1/memory/search", json=query).json()["results"]
    assert found["content"] == SAVE["text"]


def test_client_cannot_name_its_owner(tmp_path):
    Server(tmp_path, "ana").chat("Recuerda mi color", calls=[SAVE])
    server = Server(tmp_path)
    server.client.headers["X-Principal"] = "ana"
    server.chat("¿Cuál es mi color favorito?")
    assert "azul" not in server.engine.system_prompt


def test_authentication_is_required(tmp_path):
    client = TestClient(Server(tmp_path).app)
    assert client.get("/v1/memory/stats").status_code == 401
    body = {"model": "test-model", "messages": [{"role": "user", "content": "hola"}]}
    assert client.post("/v1/chat/completions", json=body).status_code == 401


def test_rest_store_refuses_secrets(tmp_path):
    server = Server(tmp_path)
    for body in (
        {"content": "password: Tigre99"},
        {"content": "nota", "metadata": {"extra": "mi contraseña es abc"}},
    ):
        response = server.client.post("/v1/memory/store", json=body)
        assert response.status_code == 422
        assert "Tigre99" not in response.text
    assert server.entries() == 0


def test_serve_offers_the_tool_only_to_the_chat_agent(tmp_path):
    config = JarvisConfig()
    backend = SQLiteMemory(tmp_path / "memory.db")

    def names(tools):
        return {tool.spec.name for tool in tools}

    assert names(_personal_memory_tools(config, backend)) == {"memory_personal"}
    assert _personal_memory_tools(config, None) == []

    config.tools.enabled = "calculator"
    assert _personal_memory_tools(config, backend) == []

    config.tools.enabled = "calculator,memory_personal"
    assert names(_personal_memory_tools(config, backend)) == {"memory_personal"}
    shared = _build_serve_tools(
        config, engine=None, model_name="m", memory_backend=backend
    )
    assert "memory_personal" not in names(shared)
