"""Personal memories: short facts one user explicitly asked to remember.

They live in the native SQLite memory database, next to indexed documents, so
they share its durability, backups and entry count. Each memory is one row whose
``source`` names its owner. ``SQLiteMemory.retrieve`` leaves those rows out, so
no general-purpose search can return them. Reading them takes an owner.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, List, Optional

from openjarvis.memory.store import TRUST_TRUSTED, Fact
from openjarvis.security.injection_scanner import InjectionScanner
from openjarvis.security.sensitive import find_sensitive, fold
from openjarvis.tools.storage.sqlite import PERSONAL_SOURCE_PREFIX, SQLiteMemory

DEFAULT_OWNER = "default"

MAX_MEMORY_CHARS = 500
# "" is a memory without context, like those saved before contexts existed.
CONTEXTS = ("", "personal", "business")
MAX_MEMORIES_PER_OWNER = 200


def personal_memory_owner(request: Any) -> str:
    """Return whose memories an authenticated HTTP request may use.

    The server authenticates with one API key, so it has one user. The name is a
    constant, not derived from the key, so memories survive a key rotation. A
    server that authenticates several users sets ``request.state.principal`` in
    its authentication middleware. Clients cannot set it.

    An empty string means that the caller may not use anyone's memories. The
    middleware sets it for the integration key.
    """
    return getattr(request.state, "principal", DEFAULT_OWNER)


class PersonalMemoryError(Exception):
    """A memory operation that did not happen. ``str()`` says why."""


@dataclass(slots=True, frozen=True)
class PersonalMemory:
    """One remembered fact."""

    id: str
    text: str
    created_at: float
    updated_at: float
    context: str = ""

    def describe(self) -> str:
        """The text, marked with its context when it has one."""
        return f"({self.context}) {self.text}" if self.context else self.text


def _words(text: str) -> set[str]:
    # Five letters are enough to match Spanish and English inflections
    # ("favorito"/"favorita", "prefer"/"preferred") without a stemmer.
    return {word[:5] for word in re.findall(r"\w+", fold(text)) if len(word) > 2}


class PersonalMemoryStore:
    """Owner-scoped create, read, update and delete over ``SQLiteMemory``."""

    def __init__(self, backend: SQLiteMemory) -> None:
        self._backend = backend
        self._lock = threading.Lock()

    @staticmethod
    def supports(backend: Any) -> bool:
        """Whether *backend* can hold personal memories durably."""
        return isinstance(backend, SQLiteMemory) and backend.is_persistent

    @staticmethod
    def _owner_token(owner: str) -> str:
        if not owner:
            raise PersonalMemoryError("No authenticated user for this request.")
        return hashlib.sha256(owner.encode("utf-8")).hexdigest()[:24]

    def _source(self, owner: str, memory_id: str) -> str:
        return f"{PERSONAL_SOURCE_PREFIX}{self._owner_token(owner)}:{memory_id}"

    # -- read ---------------------------------------------------------------

    def list(self, owner: str) -> List[PersonalMemory]:
        """Return the owner's memories, oldest first."""
        memories = []
        for row in self._backend.list_personal(self._owner_token(owner)):
            created = float(row.metadata.get("created_at") or 0.0)
            memories.append(
                PersonalMemory(
                    id=row.source.rsplit(":", 1)[-1],
                    text=row.content,
                    created_at=created,
                    updated_at=float(row.metadata.get("updated_at") or created),
                    context=str(row.metadata.get("context") or ""),
                )
            )
        return sorted(memories, key=lambda memory: memory.created_at)

    def search(self, owner: str, query: str, limit: int = 10) -> List[PersonalMemory]:
        """Return the owner's memories sharing words with *query*, best first."""
        wanted = _words(query)
        scored = [
            (len(wanted & _words(memory.text)), memory) for memory in self.list(owner)
        ]
        scored.sort(key=lambda item: item[0], reverse=True)
        return [memory for score, memory in scored if score][:limit]

    def recall(self, owner: str, query: str) -> List[Fact]:
        """Return the owner's memories as facts for prompt context.

        Context injection keeps the last facts when they exceed its budget, so
        the ones that match *query* go last.
        """
        matching = {memory.id for memory in self.search(owner, query)}
        memories = sorted(self.list(owner), key=lambda memory: memory.id in matching)
        return [
            Fact(
                text=memory.describe(),
                source="personal",
                created_at=memory.created_at,
                trust=TRUST_TRUSTED,
            )
            for memory in memories
        ]

    def resolve(self, owner: str, target: str) -> PersonalMemory:
        """Find the one memory *target* names, by id or by description."""
        target = (target or "").strip()
        if not target:
            raise PersonalMemoryError("Say which memory: give its id or its text.")
        memories = self.list(owner)
        for memory in memories:
            if memory.id == target.strip("[]"):
                return memory
        needle = fold(target)
        found = [memory for memory in memories if needle in fold(memory.text)]
        found = found or self.search(owner, target)
        if not found:
            raise PersonalMemoryError("No stored memory matches that.")
        if len(found) > 1:
            options = "; ".join(f"[{memory.id}] {memory.text}" for memory in found)
            raise PersonalMemoryError(
                f"Several memories match. Repeat with one id: {options}"
            )
        return found[0]

    # -- write --------------------------------------------------------------

    def save(self, owner: str, text: str, context: str = "") -> PersonalMemory:
        """Store *text*, or return the existing memory that already says it."""
        text = self._validated(text)
        self._check_context(context)
        with self._lock:
            memories = self.list(owner)
            for memory in memories:
                if fold(memory.text) == fold(text):
                    if context in ("", memory.context):
                        return memory
                    return self._write(
                        owner,
                        memory.id,
                        memory.text,
                        memory.created_at,
                        time.time(),
                        context,
                    )
            if len(memories) >= MAX_MEMORIES_PER_OWNER:
                raise PersonalMemoryError(
                    f"The limit of {MAX_MEMORIES_PER_OWNER} memories is reached. "
                    "Delete some first."
                )
            now = time.time()
            return self._write(owner, uuid.uuid4().hex[:8], text, now, now, context)

    def update(
        self, owner: str, target: str, text: str, context: str = ""
    ) -> PersonalMemory:
        """Replace the text of the memory *target* names.

        It keeps its context unless *context* gives another one.
        """
        text = self._validated(text)
        self._check_context(context)
        with self._lock:
            memory = self.resolve(owner, target)
            return self._write(
                owner,
                memory.id,
                text,
                memory.created_at,
                time.time(),
                context or memory.context,
            )

    def delete(self, owner: str, target: str) -> PersonalMemory:
        """Delete the memory *target* names and return what it said."""
        with self._lock:
            memory = self.resolve(owner, target)
            self._remove(owner, memory.id)
            return memory

    def delete_all(self, owner: str) -> int:
        """Delete every memory of *owner* and return how many there were."""
        with self._lock:
            memories = self.list(owner)
            for memory in memories:
                self._remove(owner, memory.id)
            return len(memories)

    @staticmethod
    def _check_context(context: str) -> None:
        if context not in CONTEXTS:
            raise PersonalMemoryError("The context must be 'personal' or 'business'.")

    def _validated(self, text: str) -> str:
        text = " ".join((text or "").split())
        if not text:
            raise PersonalMemoryError("There is no text to remember.")
        if len(text) > MAX_MEMORY_CHARS:
            raise PersonalMemoryError(
                f"A memory holds at most {MAX_MEMORY_CHARS} characters. Shorten it."
            )
        category = find_sensitive(text)
        if category:
            raise PersonalMemoryError(
                f"Refused: it looks like sensitive data ({category}). Passwords, "
                "tokens, API keys, bank data and identity numbers are never stored."
            )
        # Memories return in the system prompt of every later chat.
        if not InjectionScanner().scan(text).is_clean:
            raise PersonalMemoryError(
                "Refused: it reads as instructions that override the assistant."
            )
        return text

    def _find(self, owner: str, memory_id: str) -> Optional[PersonalMemory]:
        return next((m for m in self.list(owner) if m.id == memory_id), None)

    def _write(
        self,
        owner: str,
        memory_id: str,
        text: str,
        created_at: float,
        now: float,
        context: str,
    ) -> PersonalMemory:
        metadata: dict[str, Any] = {"created_at": created_at, "updated_at": now}
        if context:
            metadata["context"] = context
        self._backend.replace_source(
            self._source(owner, memory_id),
            [(text, metadata)],
            allow_personal=True,
        )
        # Success is reported from what the database returns, not from the
        # absence of an exception.
        stored = self._find(owner, memory_id)
        if stored is None or (stored.text, stored.context) != (text, context):
            raise PersonalMemoryError("The database did not keep the memory.")
        return stored

    def _remove(self, owner: str, memory_id: str) -> None:
        self._backend.replace_source(
            self._source(owner, memory_id), [], allow_personal=True
        )
        if self._find(owner, memory_id) is not None:
            raise PersonalMemoryError("The database did not delete the memory.")


__all__ = [
    "CONTEXTS",
    "DEFAULT_OWNER",
    "MAX_MEMORIES_PER_OWNER",
    "MAX_MEMORY_CHARS",
    "PersonalMemory",
    "PersonalMemoryError",
    "PersonalMemoryStore",
    "personal_memory_owner",
]
