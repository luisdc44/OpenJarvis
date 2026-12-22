"""The tool the chat model uses to manage a user's memories."""

from __future__ import annotations

import pytest

from openjarvis.tools.memory_personal import MemoryPersonalTool
from openjarvis.tools.storage.sqlite import SQLiteMemory


@pytest.fixture
def tool(tmp_path):
    return MemoryPersonalTool(SQLiteMemory(tmp_path / "memory.db"))


def _texts(tool, owner="ana"):
    return tool.for_request(owner, "").execute(action="list").content


def test_unbound_tool_reaches_nothing(tool):
    tool.for_request("ana", "recuerda esto").execute(action="save", text="Vivo en Vigo")
    for action in ("list", "save", "delete_all"):
        result = tool.execute(action=action, text="x")
        assert not result.success
        assert "Vigo" not in result.content


@pytest.mark.parametrize(
    "request_text",
    [
        "Recuerda que vivo en Lugo",
        "Guarda en tu memoria que vivo en Lugo",
        "Guárdalo, por favor",
        "No olvides que vivo en Lugo",
        "Quiero que recuerdes que vivo en Lugo",
        "Ten en cuenta que vivo en Lugo",
        "Anota que vivo en Lugo",
        "Remember that I live in Lugo",
        "Please save this: I live in Lugo",
        "Don't forget that I live in Lugo",
        "From now on, assume I live in Lugo",
    ],
)
def test_saves_when_asked(tool, request_text):
    bound = tool.for_request("ana", request_text)
    assert bound.execute(action="save", text="Vivo en Lugo").success
    assert "Vivo en Lugo" in _texts(tool)


@pytest.mark.parametrize(
    "request_text",
    ["Hola, vivo en Lugo", "¿Recuerdas dónde vivo?", "I live in Lugo", "sí"],
)
def test_does_not_save_unasked(tool, request_text):
    bound = tool.for_request("ana", request_text)
    assert not bound.execute(action="save", text="Vivo en Lugo").success
    assert "Lugo" not in _texts(tool)


@pytest.mark.parametrize(
    ("offer", "answer"),
    [
        ("¿Quieres que lo recuerde?", "sí, por favor"),
        ("Do you want me to remember that?", "Yes"),
    ],
)
def test_saves_when_an_offer_is_accepted(tool, offer, answer):
    bound = tool.for_request("ana", answer, offer)
    assert bound.execute(action="save", text="Vivo en Lugo").success


def test_rejecting_an_offer_saves_nothing(tool):
    bound = tool.for_request("ana", "no", "¿Quieres que lo recuerde?")
    assert not bound.execute(action="save", text="Vivo en Lugo").success


@pytest.mark.parametrize(
    ("update", "delete"),
    [
        ("Actualiza mi ciudad", "Olvida mi ciudad"),
        ("Change my city", "Forget my city"),
    ],
)
def test_update_and_delete(tool, update, delete):
    tool.for_request("ana", "recuerda").execute(action="save", text="Mi ciudad es Lugo")
    result = tool.for_request("ana", update).execute(
        action="update", target="ciudad", text="Mi ciudad es Vigo"
    )
    assert result.success
    assert "Vigo" in _texts(tool) and "Lugo" not in _texts(tool)

    asked = tool.for_request("ana", "hola")
    assert not asked.execute(action="delete", target="ciudad").success
    result = tool.for_request("ana", delete).execute(action="delete", target="ciudad")
    assert result.success
    assert "Vigo" not in _texts(tool)


def test_delete_all_needs_all_to_be_named(tool):
    tool.for_request("ana", "recuerda").execute(action="save", text="Mi ciudad es Lugo")
    for text in ("olvida mi ciudad", "no olvides todo esto", "never forget all this"):
        assert not tool.for_request("ana", text).execute(action="delete_all").success
    result = tool.for_request("ana", "Olvida todo lo que sabes de mí").execute(
        action="delete_all"
    )
    assert result.success
    assert "Lugo" not in _texts(tool)


def test_users_do_not_see_each_other(tool):
    tool.for_request("ana", "recuerda").execute(action="save", text="Mi ciudad es Lugo")
    assert "Lugo" not in _texts(tool, "luis")
    assert "Lugo" in _texts(tool, "ana")


def test_database_error_is_reported_as_a_failure(tool, monkeypatch):
    bound = tool.for_request("ana", "recuerda que vivo en Lugo")

    def broken(*args, **kwargs):
        raise RuntimeError("disk I/O error at /secret/path")

    monkeypatch.setattr(tool._backend, "replace_source", broken)
    result = bound.execute(action="save", text="Vivo en Lugo")
    assert not result.success
    assert "/secret/path" not in result.content
    assert bound.correction_for("Listo, lo he guardado.")


@pytest.mark.parametrize(
    ("request_text", "reply"),
    [
        ("Recuerda que vivo en Lugo", "He guardado que vives en Lugo."),
        ("Recuerda que vivo en Lugo", "Listo, lo he guardado."),
        ("Recuerda que vivo en Lugo", "¡Guardado!"),
        ("Recuerda que vivo en Lugo", "No te preocupes, lo recordaré."),
        ("Remember I live in Lugo", "I've saved that."),
        ("Remember I live in Lugo", "Noted! I'll keep it in mind."),
        ("Actualiza mi ciudad", "He actualizado tu ciudad."),
        ("Olvida mi ciudad", "He eliminado ese recuerdo."),
        ("Forget my city", "I've deleted it."),
        ("Me llamo Ana", "Encantado, Ana. Lo recordaré."),
    ],
)
def test_false_confirmation_is_corrected(tool, request_text, reply):
    notice = tool.for_request("ana", request_text).correction_for(reply)
    english = "I" in reply.split("'")[0] or reply.startswith("Noted")
    assert ("Notice" if english else "Aviso") in notice


@pytest.mark.parametrize(
    ("request_text", "reply"),
    [
        ("Recuerda que vivo en Lugo", "No he guardado nada, porque es sensible."),
        ("Recuerda mi clave", "Lo siento, no lo he guardado."),
        ("Remember my PIN", "I haven't saved it."),
        ("Cambia el título a azul", "He cambiado el título."),
        ("Elimina las comas del texto", "He eliminado las comas."),
        ("¿Qué hora es?", "Son las diez."),
    ],
)
def test_honest_replies_are_left_alone(tool, request_text, reply):
    assert tool.for_request("ana", request_text).correction_for(reply) == ""


def test_true_confirmation_is_left_alone(tool):
    bound = tool.for_request("ana", "Recuerda que vivo en Lugo")
    bound.execute(action="save", text="Vivo en Lugo")
    assert bound.correction_for("He guardado que vives en Lugo.") == ""


def test_schema_works_for_openai_and_anthropic(tool):
    from openjarvis.engine.cloud import _convert_tools_to_anthropic

    function = tool.to_openai_function()
    assert function["function"]["name"] == "memory_personal"
    (converted,) = _convert_tools_to_anthropic([function])
    assert converted["name"] == "memory_personal"
    assert converted["input_schema"] == function["function"]["parameters"]
