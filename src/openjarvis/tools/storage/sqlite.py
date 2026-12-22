"""SQLite/FTS5 memory backend — zero-dependency default."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

from openjarvis.core.events import EventType, get_event_bus
from openjarvis.core.registry import MemoryRegistry
from openjarvis.tools.storage._stubs import (
    MemoryBackend,
    MemoryBackendUnavailable,
    RetrievalResult,
)

# Rows whose source starts with this are one user's personal memories. Generic
# searches never return them and generic writes cannot forge them; see
# ``openjarvis.memory.personal``.
PERSONAL_SOURCE_PREFIX = "personal-memory:"


def _reject_personal_source(source: str) -> None:
    if source.startswith(PERSONAL_SOURCE_PREFIX):
        raise ValueError(f"The source prefix {PERSONAL_SOURCE_PREFIX!r} is reserved.")


def _check_fts5(conn: sqlite3.Connection) -> bool:
    """Return True if the SQLite build includes FTS5."""
    try:
        opts = conn.execute("PRAGMA compile_options").fetchall()
        return any("FTS5" in o[0].upper() for o in opts)
    except sqlite3.Error:
        return False


@MemoryRegistry.register("sqlite")
class SQLiteMemory(MemoryBackend):
    """Full-text search memory backend using SQLite FTS5.

    Uses the built-in ``sqlite3`` module — no extra dependencies.
    """

    backend_id: str = "sqlite"

    def __init__(self, db_path: str | Path = "") -> None:
        if not db_path:
            from openjarvis.core.config import DEFAULT_CONFIG_DIR

            db_path = str(DEFAULT_CONFIG_DIR / "memory.db")

        self._db_path = str(db_path)

        from openjarvis._rust_bridge import get_rust_module

        # The Rust backend is mandatory and there is no Python fallback. When
        # the extension is missing from *this* venv, ``get_rust_module`` raises
        # ImportError; translate it into a clear, actionable error so callers
        # never degrade to a misleading "Failed to index path" or a silent
        # no-op (see #502).
        try:
            _rust = get_rust_module()
        except ImportError as exc:
            raise MemoryBackendUnavailable() from exc
        self._rust_impl = _rust.SQLiteMemory(self._db_path)
        self._conn = None  # type: ignore[assignment]

    def _create_tables(self) -> None:
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS documents (
                id       TEXT PRIMARY KEY,
                content  TEXT NOT NULL,
                source   TEXT NOT NULL DEFAULT '',
                metadata TEXT NOT NULL DEFAULT '{}',
                created_at REAL NOT NULL
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts
            USING fts5(
                content,
                source,
                tokenize='porter unicode61'
            );
        """)

    def store(
        self,
        content: str,
        *,
        source: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Persist *content* and return a unique document id."""
        _reject_personal_source(source)
        meta_json = json.dumps(metadata) if metadata else None
        doc_id = self._rust_impl.store(content, source, meta_json)
        bus = get_event_bus()
        bus.publish(
            EventType.MEMORY_STORE,
            {
                "backend": self.backend_id,
                "doc_id": doc_id,
                "source": source,
            },
        )
        return doc_id

    def replace_source(
        self,
        source: str,
        documents: List[tuple[str, Optional[Dict[str, Any]]]],
        *,
        allow_personal: bool = False,
    ) -> List[str]:
        """Atomically replace all documents associated with *source*."""
        if not allow_personal:
            _reject_personal_source(source)
        payload = [
            (content, json.dumps(metadata) if metadata else None)
            for content, metadata in documents
        ]
        doc_ids = self._rust_impl.replace_source(source, payload)
        bus = get_event_bus()
        for doc_id in doc_ids:
            bus.publish(
                EventType.MEMORY_STORE,
                {
                    "backend": self.backend_id,
                    "doc_id": doc_id,
                    "source": source,
                },
            )
        return doc_ids

    def retrieve(
        self,
        query: str,
        *,
        top_k: int = 5,
        **kwargs: Any,
    ) -> List[RetrievalResult]:
        """Search via FTS5 MATCH with BM25 ranking — always via Rust backend."""
        if not query.strip():
            return []

        from openjarvis._rust_bridge import retrieval_results_from_json

        limit = top_k
        while True:
            found = retrieval_results_from_json(self._rust_impl.retrieve(query, limit))
            results = [
                r for r in found if not r.source.startswith(PERSONAL_SOURCE_PREFIX)
            ]
            # Personal memories may have taken places that documents deserve.
            if len(results) == len(found) or len(found) < limit:
                break
            if len(results) >= top_k:
                break
            limit *= 2
        results = results[:top_k]
        bus = get_event_bus()
        bus.publish(
            EventType.MEMORY_RETRIEVE,
            {
                "backend": self.backend_id,
                "query": query,
                "num_results": len(results),
            },
        )
        return results

    @property
    def is_persistent(self) -> bool:
        """Whether the database is a file, rather than ``:memory:``."""
        return self._db_path != ":memory:"

    def list_personal(self, owner_token: str) -> List[RetrievalResult]:
        """Return every personal memory whose source names *owner_token*.

        The full-text index covers ``source``, so the token finds the rows. A
        second connection from Python's ``sqlite3`` would be simpler but unsafe:
        that is another copy of SQLite in the same process, and closing it
        releases the POSIX locks the native backend holds on the file.
        """
        from openjarvis._rust_bridge import retrieval_results_from_json

        found = retrieval_results_from_json(
            self._rust_impl.retrieve(owner_token, max(1, self.count()))
        )
        prefix = f"{PERSONAL_SOURCE_PREFIX}{owner_token}:"
        return [r for r in found if r.source.startswith(prefix)]

    def delete(self, doc_id: str) -> bool:
        """Delete a document by id — always via Rust backend."""
        return self._rust_impl.delete(doc_id)

    def clear(self) -> None:
        """Remove all stored documents — always via Rust backend."""
        self._rust_impl.clear()

    def count(self) -> int:
        """Return the number of stored documents — always via Rust backend."""
        return self._rust_impl.count()

    def close(self) -> None:
        """Close the database connection."""
        pass


__all__ = ["PERSONAL_SOURCE_PREFIX", "SQLiteMemory"]
