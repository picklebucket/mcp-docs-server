"""KnowledgeBase: owns the loaded documents + search index and keeps them fresh.

This sits between the raw building blocks (loader, search) and the MCP layer, so
server.py stays a thin, readable list of tools.
"""

from __future__ import annotations

import logging
import threading

from .config import Settings
from .loader import Document, iter_candidate_files, load_all
from .search import BM25Index, SearchHit

log = logging.getLogger("docs_mcp.kb")


class KnowledgeBase:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._docs: dict[str, Document] = {}
        self._index = BM25Index()
        self._fingerprint: tuple = ()
        # MCP hosts can issue tool calls concurrently; the lock makes sure two calls
        # don't rebuild the index at the same time or read it half-built.
        self._lock = threading.Lock()
        self.refresh(force=True)

    # ---------------------------------------------------------------- freshness --

    def _current_fingerprint(self) -> tuple:
        """(path, mtime, size) for every candidate file. Cheap to compute (stat only,
        no reads), and it changes whenever a file is added, edited or deleted."""
        out = []
        for p in iter_candidate_files(self.settings):
            st = p.stat()
            out.append((str(p), st.st_mtime_ns, st.st_size))
        return tuple(out)

    def refresh(self, force: bool = False) -> bool:
        """Re-index if the folder changed since the last build. Returns True if rebuilt.

        Called at the start of every tool call. This gives "edit a doc, ask again,
        get the new answer" behaviour without a file-watcher thread or a restart -
        the right trade-off for a small knowledge base (hundreds of files).
        """
        with self._lock:
            fp = self._current_fingerprint()
            if not force and fp == self._fingerprint:
                return False
            docs = load_all(self.settings)
            self._docs = {d.doc_id: d for d in docs}
            self._index.build(docs, self.settings.chunk_chars)
            self._fingerprint = fp
            log.info("Index built: %d docs, %d chunks", len(docs), len(self._index.chunks))
            return True

    # ------------------------------------------------------------------ queries --

    def list(self) -> list[Document]:
        return sorted(self._docs.values(), key=lambda d: d.doc_id)

    def get(self, doc_id: str) -> Document | None:
        # Lookup is by exact key in the in-memory index - an allow-list. We never
        # build a filesystem path from the caller's input, so a doc_id such as
        # '../../etc/passwd' simply isn't found. This matters because tool arguments
        # come from an LLM, which can be steered by text inside documents
        # (prompt injection) - always treat tool input as untrusted.
        return self._docs.get(doc_id.strip().replace("\\", "/").removeprefix("./"))

    def search(self, query: str, top_k: int, path_prefix: str | None) -> list[SearchHit]:
        return self._index.search(query, top_k=top_k, path_prefix=path_prefix)

    @property
    def chunk_count(self) -> int:
        return len(self._index.chunks)
