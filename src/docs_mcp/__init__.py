"""docs-mcp: a small Model Context Protocol server for document / knowledge access.

Package layout:
    config.py  - runtime settings (which folder, size limits) read from env vars / CLI
    loader.py  - turns files on disk (Markdown, text, PDF) into normalised Document objects
    search.py  - chunking + BM25 ranking + snippet extraction (pure Python, no deps)
    knowledge_base.py - holds documents + index, re-indexes automatically when files change
    server.py  - the MCP layer: registers tools, a resource and a prompt, and runs the transport
"""

__version__ = "0.1.0"
