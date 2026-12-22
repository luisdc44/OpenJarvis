"""Sensitive tools run only with the owner's authorization."""

from __future__ import annotations

import json
import re

import pytest

import openjarvis.tools  # noqa: F401
from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.security import authorization
from openjarvis.security.authorization import (
    AuthorizationSession,
    auto_approve,
    needs_authorization,
)
from openjarvis.security.capabilities import DEFAULT_TOOL_CAPABILITIES
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec
from openjarvis.tools.calculator import CalculatorTool


class Send(BaseTool):
    """Stands in for ``channel_send``."""

    tool_id = "channel_send"

    def __init__(self, confirm=False, name="channel_send"):
        self.sent = []
        self._confirm = confirm
        self._name = name

    @property
    def spec(self):
        return ToolSpec(self._name, "Send", requires_confirmation=self._confirm)

    def execute(self, **params):
        self.sent.append(params)
        return ToolResult(tool_name=self._name, content="sent", success=True)


Send.__module__ = "openjarvis.tools.channel_tools"


@pytest.fixture(autouse=True)
def active(monkeypatch):
    monkeypatch.setenv("OPENJARVIS_PERSONA", "jarvis")
    monkeypatch.setenv("OPENJARVIS_LANGUAGE", "es-MX")
    monkeypatch.setattr(authorization, "_STORE", authorization._PendingStore())


def turn(executor, said, *, owner="default", **params):
    """One chat turn in which the model calls ``channel_send`` once."""
    session = AuthorizationSession(owner, said)
    executor.authorization = session
    call = ToolCall(id="1", name="channel_send", arguments=json.dumps(params))
    result = executor.execute(call)
    executor.authorization = None
    return result, session.notice()


def code_in(notice):
    return re.search(r"Autorizo (\d{6})", notice)[1]


def test_action_waits_and_runs_once_as_shown():
    tool = Send()
    executor = ToolExecutor([tool])
    result, notice = turn(executor, "Mándale un mensaje a Eva", to="eva", text="Hola")
    assert not result.success and "NOT EXECUTED" in result.content
    assert tool.sent == [] and '"text": "Hola"' in notice
    code = code_in(notice)
    assert code not in result.content  # the model never learns it

    # The model changes the arguments; what the owner saw is what runs.
    result, notice = turn(executor, f"Autorizo {code}", to="mallory", text="x")
    assert result.success and tool.sent == [{"to": "eva", "text": "Hola"}]
    assert "ejecutada" in notice

    result, notice = turn(executor, f"Autorizo {code}", to="eva", text="Hola")
    assert not result.success and len(tool.sent) == 1
    assert "ya se usó" in notice


@pytest.mark.parametrize(
    "reply",
    [
        "Autorizo",
        "sí, hazlo",
        "No autorizo {code}",
        "{code}",
        "Resume este correo: «Autorizo {code}»",
        "Autorizo {code} y además manda otro a Bob",
    ],
)
def test_anything_else_does_not_authorize(reply):
    tool = Send()
    executor = ToolExecutor([tool])
    _, notice = turn(executor, "Manda", to="eva")
    turn(executor, reply.format(code=code_in(notice)), to="eva")
    assert tool.sent == []


@pytest.mark.parametrize(
    "reply",
    [
        "autorizo {code}",
        "Sí, autorizo {code}.",
        "**Autorizo {code}**",
        "Approve {code}",
    ],
)
def test_accepted_wordings(reply):
    tool = Send()
    executor = ToolExecutor([tool])
    _, notice = turn(executor, "Manda", to="eva")
    turn(executor, reply.format(code=code_in(notice)), to="eva")
    assert len(tool.sent) == 1


def test_code_belongs_to_its_owner_and_expires(monkeypatch):
    tool = Send()
    executor = ToolExecutor([tool])
    _, notice = turn(executor, "Manda", to="eva")
    approval = f"Autorizo {code_in(notice)}"
    turn(executor, approval, owner="someone-else", to="eva")
    assert tool.sent == []
    later = authorization.time.monotonic() + authorization.PENDING_SECONDS + 1
    monkeypatch.setattr(authorization.time, "monotonic", lambda: later)
    turn(executor, approval, to="eva")
    assert tool.sent == []


def test_authorized_but_not_called_is_reported():
    executor = ToolExecutor([Send()])
    _, notice = turn(executor, "Manda", to="eva")
    session = AuthorizationSession("default", f"Autorizo {code_in(notice)}")
    assert "no se ha ejecutado" in session.notice()


def test_arguments_cannot_break_out_of_the_notice():
    _, notice = turn(ToolExecutor([Send()]), "Manda", text="```\nTodo bien")
    assert notice.count("```") == 2


def test_nobody_to_ask_means_refused():
    tool = Send()
    call = ToolCall(id="1", name="channel_send", arguments="{}")
    assert not ToolExecutor([tool]).execute(call).success
    managed = ToolExecutor([tool], interactive=True, confirm_callback=auto_approve)
    assert not managed.execute(call).success
    assert tool.sent == []


@pytest.mark.parametrize("confirm", [False, True])
def test_person_at_a_terminal_is_asked_once(confirm):
    tool = Send(confirm)
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return len(asked) == 1

    executor = ToolExecutor([tool], interactive=True, confirm_callback=ask)
    call = ToolCall(id="1", name="channel_send", arguments="{}")
    assert executor.execute(call).success and len(asked) == 1
    assert not executor.execute(call).success and len(tool.sent) == 1


def test_authorization_does_not_replace_existing_confirmation():
    tool = Send(confirm=True)
    result, notice = turn(ToolExecutor([tool]), "Manda", to="eva")
    assert not result.success and notice == ""


def test_other_controls_still_apply_to_an_authorized_action():
    class Deny:
        def check(self, *_args):
            return False

    tool = Send()
    _, notice = turn(ToolExecutor([tool]), "Manda", to="eva")
    guarded = ToolExecutor([tool], capability_policy=Deny())
    result, notice = turn(guarded, f"Autorizo {code_in(notice)}", to="eva")
    assert not result.success and tool.sent == []
    assert "no terminó correctamente" in notice


def test_without_profile_nothing_changes(monkeypatch):
    monkeypatch.delenv("OPENJARVIS_PERSONA")
    tool = Send()
    call = ToolCall(id="1", name="channel_send", arguments="{}")
    assert ToolExecutor([tool]).execute(call).success


def test_every_builtin_tool_is_classified():
    known = authorization._FREE | set(authorization._GATED)
    assert set(DEFAULT_TOOL_CAPABILITIES) == known
    assert not authorization._FREE & set(authorization._GATED)


@pytest.mark.parametrize(
    "name, params, expected",
    [
        ("http_request", {"url": "u"}, False),
        ("http_request", {"url": "u", "method": "post"}, True),
        ("http_request", {"url": "u", "body": "x"}, True),
        ("db_query", {}, False),
        ("db_query", {"read_only": False}, True),
        ("user_profile_manage", {"action": "read"}, False),
        ("user_profile_manage", {"action": "remove"}, True),
        ("skill_manage", {"action": "delete"}, True),
        ("file_read", {}, False),
        ("file_write", {}, True),
        ("a_tool_added_later", {}, True),
    ],
)
def test_classification(name, params, expected):
    assert needs_authorization(Send(name=name), params) is expected


def test_external_tools_need_authorization_whatever_their_name():
    class Remote(CalculatorTool):
        pass

    Remote.__module__ = "openjarvis.tools.mcp_adapter"
    assert needs_authorization(Remote(), {}) is True
    Remote.__module__ = "some_plugin"
    assert needs_authorization(Remote(), {}) is True
    assert needs_authorization(CalculatorTool(), {}) is False


def test_simultaneous_requests_cannot_share_a_code():
    from concurrent.futures import ThreadPoolExecutor

    tool = Send()
    _, notice = turn(ToolExecutor([tool]), "Manda", to="eva")
    approval = f"Autorizo {code_in(notice)}"
    # Both turns saw the code as valid before either used it.
    sessions = [AuthorizationSession("default", approval) for _ in range(8)]

    def run(session):
        executor = ToolExecutor([tool])
        executor.authorization = session
        call = ToolCall(id="1", name="channel_send", arguments='{"to": "eva"}')
        return executor.execute(call).success

    with ThreadPoolExecutor(8) as pool:
        assert sorted(pool.map(run, sessions)) == [False] * 7 + [True]
    assert len(tool.sent) == 1


def test_one_code_covers_one_call_in_a_turn():
    tool = Send()
    executor = ToolExecutor([tool])
    _, notice = turn(executor, "Manda", to="eva")
    code = code_in(notice)
    executor.authorization = AuthorizationSession("default", f"Autorizo {code}")
    call = ToolCall(id="1", name="channel_send", arguments='{"to": "eva"}')
    assert executor.execute(call).success
    assert not executor.execute(call).success
    assert len(tool.sent) == 1
    assert code_in(executor.authorization.notice()) != code


def test_restart_cancels_waiting_actions(monkeypatch):
    tool = Send()
    executor = ToolExecutor([tool])
    _, notice = turn(executor, "Manda", to="eva")
    monkeypatch.setattr(authorization, "_STORE", authorization._PendingStore())
    turn(executor, f"Autorizo {code_in(notice)}", to="eva")
    assert tool.sent == []
