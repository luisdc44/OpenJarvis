"""Authorization of actions that reach other people, money or important files.

With an active persona profile, :class:`~openjarvis.tools._stubs.ToolExecutor`
does not run such an action on the model's word. In the web chat the action
waits, the server adds what would run and a one-time code to the reply, and it
runs only after the owner answers with that code. The model cannot authorize:
the code is read from the owner's own message, and what runs are the arguments
that were shown, not the ones the model sends later.

A person at a terminal is asked directly. Everything else (scheduled tasks,
messaging channels, managed agents, integrations) has nobody to ask, so the
action is refused.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from openjarvis.security.sensitive import fold

PENDING_SECONDS = 600
_MAX_PENDING = 10
_MAX_SHOWN_CHARS = 1500

# Built-in tools that only read, compute, draft, or keep the assistant's own
# notes. A built-in tool in neither table needs authorization.
_FREE = frozenset(
    {
        "agent_list",
        "agent_send",
        "agent_spawn",
        "audio_transcribe",
        "browser_axtree",
        "browser_extract",
        "browser_navigate",
        "browser_screenshot",
        "calculator",
        "calendar_search",
        "calendar_upcoming",
        "cancel_scheduled_task",
        "channel_list",
        "channel_status",
        "check_permission",
        "digest_collect",
        "file_read",
        "fx_macro_data",
        "get_pending_actions",
        "get_weather",
        "git_diff",
        "git_log",
        "git_status",
        "image_generate",
        "kg_add_entity",
        "kg_add_relation",
        "kg_neighbors",
        "kg_query",
        "knowledge_search",
        "knowledge_sql",
        "list_scheduled_tasks",
        "llm",
        "memory_index",
        "memory_manage",
        "memory_personal",
        "memory_retrieve",
        "memory_search",
        "memory_store",
        "pause_scheduled_task",
        "pdf_extract",
        "queue_action",
        "resume_scheduled_task",
        "retrieval",
        "scan_chunks",
        "schedule_task",
        "text_to_speech",
        "think",
        "web_search",
    }
)

_Condition = Callable[[Dict[str, Any]], bool]


def _always(_params: Dict[str, Any]) -> bool:
    return True


def _sends_data(params: Dict[str, Any]) -> bool:
    method = str(params.get("method") or "GET").strip().upper()
    return method not in ("GET", "HEAD") or bool(params.get("body"))


def _writes_database(params: Dict[str, Any]) -> bool:
    return params.get("read_only", True) is not True


def _action_not_in(*free: str) -> _Condition:
    return lambda params: str(params.get("action") or "").strip().lower() not in free


_GATED: Dict[str, _Condition] = {
    "agent_kill": _always,
    "apply_patch": _always,
    "browser_click": _always,
    "browser_type": _always,
    "channel_send": _always,
    "code_interpreter": _always,
    "code_interpreter_docker": _always,
    "db_query": _writes_database,
    "docker_shell_exec": _always,
    # These two run, or approve, what queue_action only proposed.
    "execute_pending_actions": _always,
    "record_decision": _always,
    "file_write": _always,
    "git_commit": _always,
    "http_request": _sends_data,
    "repl": _always,
    "shell_exec": _always,
    "skill_manage": _action_not_in("list", "load"),
    "user_profile_manage": _action_not_in("read"),
}


def authorization_enforced() -> bool:
    """Whether sensitive tools need authorization in this deployment."""
    from openjarvis.prompt.persona import persona_requested

    return persona_requested()


def needs_authorization(tool: Any, params: Dict[str, Any]) -> bool:
    """Whether running *tool* with *params* needs the owner's authorization."""
    # Managed agents wrap tools to pin their configuration.
    tool = getattr(tool, "_wrapped", tool)
    module = type(tool).__module__
    name = tool.spec.name
    if module.startswith("openjarvis.skills."):
        # A skill acts through its own ToolExecutor, which checks each step.
        return False
    is_builtin = module != "openjarvis.tools.mcp_adapter" and (
        module.startswith("openjarvis.tools.") or module == "openjarvis.scheduler.tools"
    )
    if not is_builtin:
        # An MCP server or a plugin names and describes its own tools, so
        # neither says what they really do.
        return True
    if name in _GATED:
        return _GATED[name](params)
    return name not in _FREE


def auto_approve(_prompt: str) -> bool:
    """Confirmation callback of server-side agents, where nobody is asked.

    Named so that :func:`asks_a_person` can tell it from a real question.
    """
    return True


def asks_a_person(interactive: bool, callback: Optional[Callable[..., bool]]) -> bool:
    """Whether *callback* really asks someone."""
    return interactive and callback is not None and callback is not auto_approve


REFUSED = (
    "NOT EXECUTED: '{name}' needs the owner's explicit authorization, and it "
    "cannot be given in this context. Do not say that it was done."
)
_PENDING = (
    "NOT EXECUTED: '{name}' needs the owner's authorization. Say briefly what you "
    "want to do and why, and that it has not been done. The server adds the exact "
    "action and the authorization code to your reply; do not write a code yourself "
    "and do not try another tool."
)

# The whole message has to be the authorization. Otherwise a pasted email that
# contains the sentence would authorize too.
_APPROVAL = re.compile(
    r"\W*(?:(?:si|yes|ok|vale|claro)\W+)?"
    r"(?:(?:yo|i)\s+)?(?:autorizo|autorizad[oa]|apruebo|confirmo|authori[sz]e|approve"
    r"|confirm)\W+(?P<codes>\d{6}(?:\W+(?:(?:y|and)\W+)?\d{6})*)\W*"
    r"(?:(?:por favor|please|gracias|thanks|senor)\W*)?"
)


@dataclass(slots=True)
class PendingAction:
    """An action waiting for the owner."""

    code: str
    name: str
    arguments: str
    expires_at: float


class _PendingStore:
    """Pending actions per owner. In memory: a restart cancels them."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._actions: Dict[str, Dict[str, PendingAction]] = {}

    def _live(self, owner: str) -> Dict[str, PendingAction]:
        now = time.monotonic()
        live = {
            code: action
            for code, action in self._actions.get(owner, {}).items()
            if action.expires_at > now
        }
        self._actions[owner] = live
        return live

    def add(self, owner: str, name: str, arguments: str) -> PendingAction:
        with self._lock:
            live = self._live(owner)
            for action in live.values():
                if (action.name, action.arguments) == (name, arguments):
                    action.expires_at = time.monotonic() + PENDING_SECONDS
                    return action
            while len(live) >= _MAX_PENDING:
                del live[next(iter(live))]
            code = f"{secrets.randbelow(10**6):06d}"
            while code in live:
                code = f"{secrets.randbelow(10**6):06d}"
            action = PendingAction(
                code, name, arguments, time.monotonic() + PENDING_SECONDS
            )
            live[code] = action
            return action

    def find(self, owner: str, codes: List[str]) -> List[PendingAction]:
        with self._lock:
            live = self._live(owner)
            return [live[code] for code in dict.fromkeys(codes) if code in live]

    def take(self, owner: str, code: str) -> Optional[PendingAction]:
        with self._lock:
            return self._live(owner).pop(code, None)


_STORE = _PendingStore()


def _canonical(params: Dict[str, Any]) -> str:
    return json.dumps(params, ensure_ascii=False, sort_keys=True, default=str)


class AuthorizationSession:
    """One chat turn of the authenticated owner."""

    def __init__(self, owner: str, user_text: str) -> None:
        if not owner:
            raise ValueError("Only the authenticated owner can authorize")
        self._owner = owner
        self._lock = threading.Lock()
        match = _APPROVAL.fullmatch(fold(user_text).strip())
        self._codes = re.findall(r"\d{6}", match["codes"]) if match else []
        self._approved = _STORE.find(owner, self._codes)
        self._requested: List[PendingAction] = []
        self._outcomes: List[tuple[PendingAction, bool]] = []

    def claim(self, name: str, arguments: str) -> Optional[PendingAction]:
        """Consume the approval for a call to *name*, if the owner gave one."""
        with self._lock:
            candidates = [a for a in self._approved if a.name == name]
            if not candidates:
                return None
            try:
                wanted = _canonical(json.loads(arguments or "{}"))
            except (TypeError, ValueError):
                wanted = ""
            action = next(
                (a for a in candidates if a.arguments == wanted), candidates[0]
            )
            self._approved.remove(action)
        return _STORE.take(self._owner, action.code)

    def request(self, name: str, params: Dict[str, Any]) -> str:
        """Leave the action waiting and return what the model is told."""
        action = _STORE.add(self._owner, name, _canonical(params))
        with self._lock:
            if action not in self._requested:
                self._requested.append(action)
        return _PENDING.format(name=name)

    def record(self, action: PendingAction, success: bool) -> None:
        """Note how an authorized action ended."""
        with self._lock:
            self._outcomes.append((action, success))

    def notice(self) -> str:
        """What the server adds to the reply, whatever the model wrote."""
        from openjarvis.prompt.persona import active_persona

        persona = active_persona()
        spanish = persona is not None and persona.language.lower().startswith("es")
        text = _SPANISH if spanish else _ENGLISH
        parts = []
        for action, success in self._outcomes:
            key = "done" if success else "failed"
            parts.append(text[key].format(name=action.name, code=action.code))
        known = {a.code for a, _ in self._outcomes} | {a.code for a in self._approved}
        for code in dict.fromkeys(self._codes):
            if code not in known:
                parts.append(text["unknown"].format(code=code))
        for action in self._approved:
            parts.append(text["unused"].format(name=action.name, code=action.code))
        for action in self._requested:
            parts.append(
                text["pending"].format(
                    name=action.name,
                    arguments=_shown(action.arguments, text["more"]),
                    code=action.code,
                    minutes=PENDING_SECONDS // 60,
                )
            )
        return "\n\n".join(parts)


def _shown(arguments: str, more: str) -> str:
    """The arguments as readable text that cannot close its code block."""
    shown = json.dumps(json.loads(arguments), ensure_ascii=False, indent=2)
    shown = shown.replace("```", "'''")
    if len(shown) > _MAX_SHOWN_CHARS:
        hidden = len(shown) - _MAX_SHOWN_CHARS
        shown = f"{shown[:_MAX_SHOWN_CHARS]}\n{more.format(count=hidden)}"
    return shown


_SPANISH = {
    "pending": (
        "🔒 **Autorización pendiente.** No se ha ejecutado nada. Acción: "
        "`{name}`\n\n```json\n{arguments}\n```\n\n"
        "Para ejecutarla tal como aparece, responda solo: **Autorizo {code}** "
        "(caduca en {minutes} minutos)."
    ),
    "more": "[… {count} caracteres más que no se muestran]",
    "done": "✅ Acción {code} ejecutada: `{name}` terminó sin errores.",
    "failed": (
        "⚠️ La acción {code} (`{name}`) no terminó correctamente. Compruebe el "
        "resultado antes de repetirla."
    ),
    "unused": (
        "⚠️ La acción {code} (`{name}`) está autorizada, pero no se ha ejecutado. "
        "Repita la autorización para intentarlo de nuevo."
    ),
    "unknown": (
        "⚠️ El código {code} no existe, ya se usó o ha caducado. No se ha "
        "ejecutado nada con él."
    ),
}
_ENGLISH = {
    "pending": (
        "🔒 **Authorization needed.** Nothing has been executed. Action: "
        "`{name}`\n\n```json\n{arguments}\n```\n\n"
        "To run it exactly as shown, reply only: **Authorize {code}** "
        "(expires in {minutes} minutes)."
    ),
    "more": "[… {count} more characters not shown]",
    "done": "✅ Action {code} executed: `{name}` finished without errors.",
    "failed": (
        "⚠️ Action {code} (`{name}`) did not finish correctly. Check the result "
        "before repeating it."
    ),
    "unused": (
        "⚠️ Action {code} (`{name}`) is authorized but was not executed. Repeat the "
        "authorization to try again."
    ),
    "unknown": (
        "⚠️ Code {code} does not exist, was already used or has expired. Nothing "
        "was executed with it."
    ),
}


__all__ = [
    "REFUSED",
    "AuthorizationSession",
    "PendingAction",
    "asks_a_person",
    "authorization_enforced",
    "auto_approve",
    "needs_authorization",
]
