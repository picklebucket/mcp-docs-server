"""Demo MCP client: launches the docs server over stdio and calls its tools.

This plays the role that Claude Desktop / Claude Code / an IDE plays in real use:
it spawns the server as a subprocess, performs the MCP initialize handshake,
discovers the tools, and calls them. No LLM is involved - which makes it a handy way
to show (and debug) exactly what a model would see.

Usage:
    python client/demo_client.py                       # guided walkthrough
    python client/demo_client.py "rotate api keys"     # search, then open the top hit
    python client/demo_client.py --docs-dir ~/notes "quarterly planning"
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import textwrap
from pathlib import Path

from mcp import Client, StdioServerParameters

ROOT = Path(__file__).resolve().parent.parent


def rule(title: str) -> None:
    print(f"\n\033[1m── {title} {'─' * max(0, 70 - len(title))}\033[0m")


def server_params(docs_dir: Path) -> StdioServerParameters:
    # Exactly what an MCP host's config file describes: a command, its args and env.
    # `sys.executable` ensures we launch the server with the same Python/venv.
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "docs_mcp", "--docs-dir", str(docs_dir)],
        # Stdio servers inherit only a minimal environment by default (for safety),
        # so anything the server needs must be passed explicitly.
        env={**os.environ, "DOCS_LOG_LEVEL": "WARNING"},
    )


async def run(docs_dir: Path, query: str | None) -> None:
    # `async with Client(...)` = spawn process + initialize handshake + clean shutdown.
    async with Client(server_params(docs_dir)) as client:
        info = client.server_info
        rule(f"Connected to {info.name} v{info.version}")

        # 1) Discovery. Hosts call tools/list and hand these schemas to the model -
        #    the descriptions printed here are literally what the LLM reads.
        tools = (await client.list_tools()).tools
        for t in tools:
            summary = " ".join((t.description or "").split()).split(". ")[0]
            print(f"  • {t.name}({', '.join(t.input_schema.get('properties', {}))})\n      {summary}")

        # 2) Browse the collection.
        rule("list_documents")
        listing = await client.call_tool("list_documents", {})
        for d in listing.structured_content["documents"]:
            print(f"  {d['doc_id']:<38} {d['kind']:<9} {d['title']}")

        # 3) Search. structured_content is the typed JSON matching the tool's outputSchema.
        queries = [query] if query else ["how do I rotate API keys", "SEV1 postmortem deadline"]
        top_hit = None
        for q in queries:
            rule(f'search_docs("{q}")')
            res = await client.call_tool("search_docs", {"query": q, "top_k": 3})
            hits = res.structured_content["results"]
            if not hits:
                print("  " + res.structured_content["hint"])
            for h in hits:
                print(f"  [{h['score']:5.2f}] {h['doc_id']} § {h['section']}")
                print(textwrap.indent(textwrap.fill(h["snippet"], 90), "          "))
            top_hit = top_hit or (hits[0] if hits else None)

        # 4) Fetch: read just the matching section, the way a model would before answering.
        if top_hit:
            rule(f'get_document("{top_hit["doc_id"]}", section="{top_hit["section"]}")')
            doc = await client.call_tool(
                "get_document",
                {"doc_id": top_hit["doc_id"], "section": top_hit["section"], "max_chars": 1200},
            )
            body = doc.structured_content
            print(textwrap.indent(body["content"], "  "))
            if body["truncated"]:
                print(f"  … truncated; next_offset={body['next_offset']} of {body['total_chars']} chars")

        # 5) Errors are results too: the model gets a readable message and can recover.
        rule('get_document("../../etc/passwd")  - path traversal attempt')
        bad = await client.call_tool("get_document", {"doc_id": "../../etc/passwd"})
        print(f"  isError={bad.is_error}: {bad.content[0].text}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("query", nargs="?", help="Optional search query")
    ap.add_argument("--docs-dir", type=Path, default=ROOT / "docs")
    args = ap.parse_args()
    asyncio.run(run(args.docs_dir.expanduser().resolve(), args.query))


if __name__ == "__main__":
    main()
