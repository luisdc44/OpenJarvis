"""Tool that lets a user manage their own memories in natural language."""

from __future__ import annotations

import logging
import re
from typing import Any, List, Optional

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.memory.personal import PersonalMemoryError, PersonalMemoryStore
from openjarvis.security.sensitive import fold
from openjarvis.tools._stubs import BaseTool, ToolSpec

logger = logging.getLogger(__name__)

TOOL_NAME = "memory_personal"

# All patterns below run on accent-stripped lowercase text (``fold``).
_NEGATED_FORGET = re.compile(
    r"\bno (?:te |se te |lo |la )*olvid\w*|\b(?:don'?t|do not|never) forget\b"
)
_SAVE_REQUEST = re.compile(
    r"\bguard(?:a|e|ar|es|ad)(?:me|te|se|lo|la|los|las)*\b"
    r"|\brecuerd(?:a|e|es)(?:me|te|lo|la|los|las)*\b"
    r"|\brecordar(?:me|te|lo|la|los|las)*\b|\brecuerde\w*"
    r"|\b(?:memoriz|apunt|anot|almacen|registr)\w*|\btoma(?:r)? nota\b"
    r"|\bten(?:er|lo|la)*\b.{0,12}\b(?:en cuenta|presente)\b"
    r"|\b(?:a partir de|de) ahora\b"
    r"|\b(?:remember|save|store|memori[sz]e|note|keep|jot|write (?:this |it )?down)\b"
    r"|\bfrom now on\b"
)
_UPDATE_REQUEST = re.compile(
    r"\b(?:actualiz|cambi|corrig|correg|modific|reemplaz|sustitu|rectific)\w*"
    r"|\b(?:update|change|correct|replace|edit|modify|fix)\b"
)
_DELETE_REQUEST = re.compile(
    r"\b(?:borr|elimin|olvid|suprim)\w*|\bquit(?:a|ar|e)\w*"
    r"|\b(?:forget|delete|remove|erase|clear|wipe|drop)\b"
)
_EVERYTHING = re.compile(r"\b(?:tod[oa]s?|all|everything)\b")
_AGREEMENT = re.compile(
    r"^\W*(?:si|claro|vale|dale|ok(?:ay)?|perfecto|adelante|de acuerdo|por favor"
    r"|confirm\w*|hazlo|correcto|yes|yeah|yep|sure|please|go ahead|do it)\b"
)

_NOT = r"(?<!\bno )(?<!\bno lo )(?<!\bno la )(?<!\bno se )(?<!\bnot )(?<!n't )"
_SAVE_CLAIM = re.compile(
    rf"{_NOT}\b(?:he|hemos|ha sido|han sido|queda|quedo|ha quedado|esta)\s+(?:ya\s+)?"
    r"(?:guardad|registrad|anotad|apuntad|almacenad|memorizad|actualizad|modificad"
    r"|cambiad|corregid)[oa]s?\b"
    r"|(?:^|[.!:\n]\s*)\W*(?:guardad|anotad|apuntad|registrad|actualizad)[oa]s?\b"
    rf"|{_NOT}\b(?:recordare|tendre en cuenta|guarde|anote|actualice)\b"
    r"|\b(?:i've|i have|i just|has been|have been|is now|it's)\s+(?:now\s+|just\s+)?"
    r"(?:saved|stored|noted|recorded|memori[sz]ed|remembered|updated|changed)\b"
    r"|(?:^|[.!:\n]\s*)\W*(?:saved|noted|stored|updated)\b"
    r"|\bi(?:'ll| will)\s+(?:always\s+|now\s+)?(?:remember|keep)\b"
)
_DELETE_CLAIM = re.compile(
    rf"{_NOT}\b(?:he|hemos|ha sido|han sido|queda|ha quedado)\s+(?:ya\s+)?"
    r"(?:borrad|eliminad|olvidad|suprimid|quitad)[oa]s?\b"
    r"|(?:^|[.!:\n]\s*)\W*(?:borrad|eliminad|olvidad)[oa]s?\b"
    rf"|{_NOT}\b(?:borre|elimine)\b"
    r"|\b(?:i've|i have|i just|has been|have been)\s+(?:now\s+|just\s+)?"
    r"(?:forgotten|deleted|removed|erased|cleared)\b"
    r"|(?:^|[.!:\n]\s*)\W*(?:forgotten|deleted|removed|erased)\b"
)
# Words that tie a request to the user's own memories. "Change the title" does
# not carry one; "change my name" does.
_PERSONAL = re.compile(
    r"\b(?:mi|mis|me|mio|mia|my|mine|memor\w*|recuerd\w*|remember\w*|olvid\w*|forget)\b"
)
_SPANISH = re.compile(
    r"\b(?:he|ha|queda|quedo|esta|recordare|tendre|guarde|anote|actualice|borre"
    r"|elimine|\w+ad[oa]s?|olvid\w*|recuerd\w*|que|el|la)\b"
)


@ToolRegistry.register("memory_personal")
class MemoryPersonalTool(BaseTool):
    """Save, search, list, update and delete the current user's memories.

    An instance does nothing until :meth:`for_request` binds it to one
    authenticated user and one conversation turn. The owner therefore never
    comes from the model, and a caller that does not know the user (a messaging
    channel, a scheduled agent) cannot reach anyone's memories.
    """

    tool_id = TOOL_NAME

    def __init__(self, backend: Any = None) -> None:
        self._backend = backend
        self._store: Optional[PersonalMemoryStore] = None
        self._owner = ""
        self._user_text = ""
        self._agreed_to = ""
        self._writes: List[str] = []

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=TOOL_NAME,
            description=(
                "Your permanent memory about this user. It survives new "
                "conversations and server restarts, so never say that you lack "
                "permanent memory. Works in any language.\n"
                "- save: only when the user asks you to remember something, or "
                "accepts your offer to remember it. One short, self-contained "
                "fact per call, in the user's language.\n"
                "- search / list: when the user asks what you know or remember.\n"
                "- update: when the user corrects something stored.\n"
                "- delete / delete_all: when the user asks you to forget.\n"
                "Never store passwords, tokens, API keys, bank data or identity "
                "numbers. Tell the user that something was saved, updated or "
                "deleted only after this tool returns success; otherwise tell "
                "them that it was not and why."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "save",
                            "search",
                            "list",
                            "update",
                            "delete",
                            "delete_all",
                        ],
                        "description": "What to do.",
                    },
                    "text": {
                        "type": "string",
                        "description": (
                            "save: the fact to remember. update: the new fact. "
                            "search: what to look for."
                        ),
                    },
                    "target": {
                        "type": "string",
                        "description": (
                            "update and delete: id of the memory, or words that "
                            "identify it."
                        ),
                    },
                    "context": {
                        "type": "string",
                        "enum": ["personal", "business"],
                        "description": (
                            "save and update: whether the fact is about the user's "
                            "private life or their work and companies. search and "
                            "list: return only that context."
                        ),
                    },
                },
                "required": ["action"],
            },
            category="memory",
            required_capabilities=["memory:read", "memory:write"],
        )

    def for_request(
        self, owner: str, user_text: str, previous_reply: str = ""
    ) -> "MemoryPersonalTool":
        """Return a copy bound to *owner* and to what they just wrote.

        *previous_reply* is the assistant message before it. It matters when the
        user only answers "yes" to an offer to remember something.
        """
        bound = MemoryPersonalTool(self._backend)
        if PersonalMemoryStore.supports(self._backend):
            if self._store is None:
                self._store = PersonalMemoryStore(self._backend)
            bound._store = self._store
        bound._owner = owner
        bound._user_text = fold(user_text)
        if _AGREEMENT.search(bound._user_text):
            bound._agreed_to = fold(previous_reply)
        return bound

    # -- explicit consent -----------------------------------------------------

    def _asked(self, pattern: re.Pattern[str]) -> bool:
        texts = (self._user_text, self._agreed_to)
        if pattern is _DELETE_REQUEST or pattern is _EVERYTHING:
            texts = tuple(_NEGATED_FORGET.sub(" ", text) for text in texts)
        elif any(_NEGATED_FORGET.search(text) for text in texts):
            return True
        return any(pattern.search(text) for text in texts)

    def _require_request(self, action: str) -> None:
        if action == "save":
            allowed = self._asked(_SAVE_REQUEST) or self._asked(_UPDATE_REQUEST)
        elif action == "update":
            allowed = self._asked(_UPDATE_REQUEST) or self._asked(_SAVE_REQUEST)
        elif action == "delete":
            allowed = self._asked(_DELETE_REQUEST)
        else:
            allowed = self._asked(_DELETE_REQUEST) and self._asked(_EVERYTHING)
        if not allowed:
            raise PersonalMemoryError(
                "The user did not explicitly ask for this. Ask them whether they "
                "want it, and do it only if they say yes."
            )

    # -- execution --------------------------------------------------------------

    def execute(self, **params: Any) -> ToolResult:
        action = str(params.get("action") or "").strip().lower()
        try:
            content = self._run(
                action,
                str(params.get("text") or ""),
                str(params.get("target") or ""),
                str(params.get("context") or "").strip().lower(),
            )
        except PersonalMemoryError as exc:
            return self._failure(str(exc))
        except Exception:
            logger.exception("Personal memory %r failed", action)
            return self._failure("The memory database is not available.")
        return ToolResult(tool_name=TOOL_NAME, content=content, success=True)

    @staticmethod
    def _failure(reason: str) -> ToolResult:
        return ToolResult(
            tool_name=TOOL_NAME,
            content=f"FAILED, the memory was not changed: {reason}",
            success=False,
        )

    def _run(self, action: str, text: str, target: str, context: str) -> str:
        if self._store is None or not self._owner:
            raise PersonalMemoryError(
                "Personal memory is not available in this context."
            )
        store, owner = self._store, self._owner
        if action == "list" or (action == "search" and not text.strip()):
            return self._format(store.list(owner), context)
        if action == "search":
            # Fall back to everything: the words may differ ("name" / "called").
            found = store.search(owner, text) or store.list(owner)
            return self._format(found, context)
        if action not in ("save", "update", "delete", "delete_all"):
            raise PersonalMemoryError(f"Unknown action {action!r}.")

        self._require_request(action)
        if action == "save":
            memory = store.save(owner, text, context)
            result = f"Saved and verified: [{memory.id}] {memory.describe()}"
        elif action == "update":
            memory = store.update(owner, target, text, context)
            result = f"Updated and verified: [{memory.id}] {memory.describe()}"
        elif action == "delete":
            memory = store.delete(owner, target)
            result = f"Deleted: [{memory.id}] {memory.text}"
        else:
            result = f"Deleted {store.delete_all(owner)} memories."
        self._writes.append(action)
        return result

    @staticmethod
    def _format(memories: list, context: str = "") -> str:
        if context:
            # Memories without a context could belong to either.
            memories = [m for m in memories if m.context in ("", context)]
        if not memories:
            return "No memories are stored for this user."
        return "\n".join(f"[{memory.id}] {memory.describe()}" for memory in memories)

    # -- honesty check ------------------------------------------------------------

    def correction_for(self, reply: str) -> str:
        """Return a notice when *reply* claims a write that did not happen.

        The model is told to confirm only after success. This catches the cases
        where it confirms anyway, using what was really written in this turn.
        """
        text = fold(reply)
        about_memory = bool(_PERSONAL.search(self._user_text)) or bool(self._agreed_to)
        saved = any(action in ("save", "update") for action in self._writes)
        deleted = any(action.startswith("delete") for action in self._writes)

        claim = None
        if not saved and (
            self._asked(_SAVE_REQUEST)
            or (about_memory and self._asked(_UPDATE_REQUEST))
        ):
            claim = _SAVE_CLAIM.search(text)
        if claim is None and not deleted and about_memory:
            if self._asked(_DELETE_REQUEST):
                claim = _DELETE_CLAIM.search(text)
        if claim is None and not saved:
            # A promise nobody asked for ("Nice to meet you, I'll remember that").
            claim = re.search(
                rf"{_NOT}\brecordare\b|\bi(?:'ll| will) (?:always )?remember\b", text
            )
        if claim is None:
            return ""
        if _SPANISH.search(claim.group(0)):
            return (
                "⚠️ Aviso: en este mensaje no se ha guardado, modificado ni "
                "eliminado nada en la memoria permanente."
            )
        return (
            "⚠️ Notice: nothing was saved, changed or deleted in permanent "
            "memory in this message."
        )


__all__ = ["TOOL_NAME", "MemoryPersonalTool"]
