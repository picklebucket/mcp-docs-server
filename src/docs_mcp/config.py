"""Runtime configuration.

Settings come from environment variables so the server can be configured from an MCP
client's config file (Claude Desktop, Claude Code, Cursor, ...) without code changes.
Each MCP host launches the server as a subprocess and lets you pass `env` - that is the
idiomatic way to configure a stdio MCP server.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# File types the loader understands. Keeping an explicit allow-list (rather than
# "read everything") stops the server from accidentally exposing binaries, secrets
# such as `.env`, or huge files that happen to live in the folder.
SUPPORTED_EXTENSIONS: frozenset[str] = frozenset({".md", ".markdown", ".txt", ".pdf"})


@dataclass(frozen=True)
class Settings:
    # Root folder that holds the knowledge base. Everything the server can ever
    # return lives under this path - it is the security boundary of the server.
    docs_dir: Path

    # Skip files bigger than this. A guard-rail so one giant PDF can't stall
    # indexing or blow up memory. 10 MB is plenty for handbooks, policies, runbooks.
    max_file_bytes: int = 10 * 1024 * 1024

    # Default cap on characters returned by get_document. LLM context windows are
    # finite and shared with the conversation, so large documents are paginated.
    default_max_chars: int = 8_000

    # Target size of a search chunk. Small enough that a snippet is focused,
    # large enough that a chunk carries a complete thought (a paragraph or two).
    chunk_chars: int = 1_200

    extensions: frozenset[str] = field(default=SUPPORTED_EXTENSIONS)


def load_settings(docs_dir: str | os.PathLike[str] | None = None) -> Settings:
    """Build Settings from an explicit argument, falling back to env vars.

    Precedence: explicit argument (e.g. CLI flag) > DOCS_DIR env var > ./docs
    """
    raw = docs_dir or os.environ.get("DOCS_DIR") or "docs"
    root = Path(raw).expanduser().resolve()

    # Fail fast with a clear message: a misconfigured path is the #1 setup problem,
    # and a stdio server that crashes silently is very hard to debug from a host app.
    if not root.is_dir():
        raise SystemExit(f"[docs-mcp] DOCS_DIR does not exist or is not a folder: {root}")

    return Settings(
        docs_dir=root,
        max_file_bytes=int(os.environ.get("DOCS_MAX_FILE_BYTES", 10 * 1024 * 1024)),
        default_max_chars=int(os.environ.get("DOCS_MAX_CHARS", 8_000)),
    )
