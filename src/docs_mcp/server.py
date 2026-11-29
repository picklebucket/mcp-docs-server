"""The MCP layer: exposes the knowledge base to AI applications.

MCP in one paragraph
--------------------
The Model Context Protocol is a JSON-RPC protocol between a *host* (Claude Desktop,
Claude Code, an IDE, your own agent) and *servers* that provide capabilities. A server
can offer three kinds of primitive:

    * Tools     - functions the MODEL decides to call      (search_docs, get_document)
    * Resources - read-only data the APPLICATION can attach (docs://<doc_id>)
    * Prompts   - reusable templates the USER can pick      (answer_from_docs)

This file registers one or more of each. The SDK turns Python type hints + docstrings
into the JSON Schemas and descriptions that the model sees, so the docstrings below are
not just documentation - they are effectively part of the prompt. Write them for an LLM.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from . import __version__
from .config import Settings, load_settings
from .knowledge_base import KnowledgeBase

log = logging.getLogger("docs_mcp.server")


# --------------------------------------------------------------------------- #
# Output schemas
#
# Returning Pydantic models (instead of plain strings) gives each tool an
# `outputSchema`. Clients receive both `structuredContent` (typed JSON that code can
# rely on) and a text rendering (for models). That makes the server equally usable by
# an LLM and by a deterministic program, e.g. the demo client or a test suite.
# --------------------------------------------------------------------------- #

class DocumentInfo(BaseModel):
    doc_id: str = Field(description="Stable ID to pass to get_document")
    title: str
    kind: str = Field(description="markdown | text | pdf")
    sections: list[str] = Field(description="Section headings (or 'Page N' for PDFs)")
    char_count: int
    modified: str = Field(description="Last modified time, ISO-8601 UTC")


class DocumentList(BaseModel):
    count: int
    documents: list[DocumentInfo]


class SearchResult(BaseModel):
    doc_id: str
    title: str
    section: str = Field(description="Heading or PDF page the match came from")
    page: int | None = None
    score: float = Field(description="BM25 relevance score; only comparable within one query")
    snippet: str


class SearchResults(BaseModel):
    query: str
    results: list[SearchResult]
    hint: str = Field(description="Guidance for the next step")


class DocumentContent(BaseModel):
    doc_id: str
    title: str
    section: str | None = Field(description="Section returned, or null for the whole document")
    content: str
    offset: int
    total_chars: int
    truncated: bool
    next_offset: int | None = Field(description="Pass as `offset` to read the next part")


# Tool annotations are hints to the host about side effects. Marking tools read-only
# and closed-world lets hosts auto-approve them safely instead of prompting the user
# on every call - an important UX detail for retrieval tools that get called a lot.
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False, idempotent_hint=True)

SERVER_INSTRUCTIONS = """\
This server gives read-only access to an internal document collection (handbooks,
policies, runbooks). Recommended workflow:
1. search_docs with specific keywords to find relevant passages.
2. get_document on the best doc_id (optionally with `section`) to read the full text.
3. Answer from the retrieved text and cite doc_id + section. If nothing relevant is
   found, say so rather than guessing. Use list_documents to browse what exists.
"""


def create_server(settings: Settings) -> MCPServer:
    """Factory rather than a module-level global: it lets tests spin up a server
    against a temporary folder, and keeps configuration explicit."""

    kb = KnowledgeBase(settings)

    mcp = MCPServer(
        name="docs-mcp",
        title="Document Knowledge Server",
        version=__version__,
        # `instructions` is sent to the host during the initialize handshake; many
        # hosts add it to the model's system prompt. It teaches the model the intended
        # search -> fetch -> cite workflow across all the tools.
        instructions=SERVER_INSTRUCTIONS,
    )

    # ------------------------------------------------------------------ tools --

    @mcp.tool(annotations=READ_ONLY)
    def list_documents(
        path_prefix: Annotated[
            str | None,
            Field(description="Only list documents whose doc_id starts with this, e.g. 'policies/'"),
        ] = None,
    ) -> DocumentList:
        """List the documents available in the knowledge base, with their section
        headings. Use this to browse or to discover valid doc_ids."""
        kb.refresh()  # pick up any files added/edited since the last call
        docs = [d for d in kb.list() if not path_prefix or d.doc_id.startswith(path_prefix)]
        return DocumentList(
            count=len(docs),
            documents=[
                DocumentInfo(
                    doc_id=d.doc_id, title=d.title, kind=d.kind,
                    sections=[s.title for s in d.sections],
                    char_count=d.char_count, modified=d.modified,
                )
                for d in docs
            ],
        )

    @mcp.tool(annotations=READ_ONLY)
    def search_docs(
        query: Annotated[str, Field(min_length=2, max_length=500,
                                    description="Keywords or a short question, e.g. 'rotate API keys'")],
        top_k: Annotated[int, Field(ge=1, le=20, description="Maximum results to return")] = 5,
        path_prefix: Annotated[
            str | None, Field(description="Restrict search to a sub-folder, e.g. 'runbooks/'")
        ] = None,
    ) -> SearchResults:
        """Full-text search across all documents. Returns the most relevant passages
        ranked by BM25, each with a doc_id, section and snippet. Specific terms work
        best (product names, error codes, policy names). Follow up with get_document
        to read the full section before answering."""
        kb.refresh()
        hits = kb.search(query, top_k=top_k, path_prefix=path_prefix)

        # The `hint` field steers the model's *next* action. Telling it what to do on
        # an empty result (rephrase, browse) reduces hallucinated answers noticeably.
        if hits:
            hint = "Call get_document with a doc_id (and section) to read the full passage."
        else:
            hint = "No matches. Try different or fewer keywords, or call list_documents to browse."

        return SearchResults(
            query=query,
            results=[SearchResult(**vars(h)) for h in hits],
            hint=hint,
        )

    @mcp.tool(annotations=READ_ONLY)
    def get_document(
        doc_id: Annotated[str, Field(description="doc_id from search_docs or list_documents")],
        section: Annotated[
            str | None,
            Field(description="Optional section heading (or 'Page 3' for PDFs) to return only that part. "
                              "Case-insensitive; partial matches allowed."),
        ] = None,
        offset: Annotated[int, Field(ge=0, description="Character offset for paging through long content")] = 0,
        max_chars: Annotated[
            int | None, Field(ge=500, le=50_000, description="Maximum characters to return")
        ] = None,
    ) -> DocumentContent:
        """Retrieve the text of a document, or of one section of it. Long content is
        paginated: if `truncated` is true, call again with `offset=next_offset`."""
        kb.refresh()
        doc = kb.get(doc_id)
        if doc is None:
            # ToolError = an *expected* failure. Its message is returned to the model
            # (isError=true) so it can recover, e.g. by searching for the right ID.
            # Any other exception is treated as a crash and its details stay
            # server-side, so internal paths/stack traces never leak to the client.
            raise ToolError(f"Unknown doc_id {doc_id!r}. Use search_docs or list_documents to find valid IDs.")

        text, section_title = doc.text, None
        if section:
            wanted = section.strip().lower()
            # Exact heading match first, then substring - so 'Page 1' doesn't grab 'Page 12'.
            match = next((s for s in doc.sections if s.title.lower() == wanted), None) or \
                    next((s for s in doc.sections if wanted in s.title.lower()), None)
            if match is None:
                available = ", ".join(s.title for s in doc.sections)
                raise ToolError(f"No section matching {section!r} in {doc_id}. Available: {available}")
            text, section_title = match.text, match.title

        # Pagination protects the model's context window: a 200-page PDF dumped in one
        # response would crowd out the conversation (and may exceed host limits).
        limit = max_chars or settings.default_max_chars
        if offset > len(text):
            raise ToolError(f"offset {offset} is beyond the end of the content ({len(text)} chars)")
        page = text[offset: offset + limit]
        end = offset + len(page)
        truncated = end < len(text)

        return DocumentContent(
            doc_id=doc.doc_id, title=doc.title, section=section_title,
            content=page, offset=offset, total_chars=len(text),
            truncated=truncated, next_offset=end if truncated else None,
        )

    # -------------------------------------------------------------- resources --

    # Resources are the "application-controlled" counterpart to tools: instead of the
    # model calling them, a user or host attaches them to the conversation (e.g. the
    # "@" / attach menu in Claude Desktop). `{+doc_id}` is RFC 6570 reserved
    # expansion, which allows '/' so nested paths like 'runbooks/x.md' resolve.
    # The SDK's default ResourceSecurity also rejects '..' traversal in parameters.
    @mcp.resource(
        "docs://{+doc_id}",
        name="document",
        description="Full text of a document in the knowledge base",
        mime_type="text/plain",
    )
    def read_document(doc_id: str) -> str:
        kb.refresh()
        doc = kb.get(doc_id)
        if doc is None:
            raise ResourceError(f"Unknown doc_id {doc_id!r}")
        return doc.text

    # ---------------------------------------------------------------- prompts --

    # Prompts are "user-controlled": hosts show them as slash-commands or menu items.
    # This one packages the grounded-answer workflow so users get consistent,
    # cited answers without writing the instructions themselves.
    @mcp.prompt(name="answer_from_docs", description="Answer a question using only the knowledge base, with citations")
    def answer_from_docs(question: str) -> str:
        return (
            f"Answer the following question using only the internal documents.\n\n"
            f"Question: {question}\n\n"
            "Steps: call search_docs (try 2-3 phrasings if needed), read the most relevant "
            "sections with get_document, then answer concisely. Cite every claim as "
            "[doc_id § section]. If the documents don't cover it, say so explicitly."
        )

    log.info("docs-mcp ready: %d documents, %d chunks", len(kb.list()), kb.chunk_count)
    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description="MCP server for document / knowledge access")
    parser.add_argument("--docs-dir", help="Folder to serve (default: $DOCS_DIR or ./docs)")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio",
                        help="stdio for local hosts (default); streamable-http to serve over the network")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    # Log to stderr only (see note in loader.py): stdout belongs to the protocol.
    logging.basicConfig(level=os.environ.get("DOCS_LOG_LEVEL", "INFO").upper(), stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    server = create_server(load_settings(args.docs_dir))

    if args.transport == "stdio":
        # stdio: the host spawns this process and talks JSON-RPC over stdin/stdout.
        # Simplest and most secure option for a local, single-user server - nothing
        # listens on a network port.
        server.run("stdio")
    else:
        # Streamable HTTP: one long-running server shared by many clients (e.g. a team
        # deployment). Binds to localhost by default; put auth in front before exposing it.
        server.run("streamable-http", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
