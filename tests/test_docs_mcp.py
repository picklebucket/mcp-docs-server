"""Tests for the loader, the search index and the MCP tools.

The MCP-level tests use the SDK's in-process transport (`Client(server)`): the full
protocol runs - schema validation, structured output, error handling - but without
spawning a subprocess, so the suite stays fast and deterministic.
"""

from __future__ import annotations

import asyncio
import os
import shutil
from pathlib import Path

import pytest
from mcp import Client

from docs_mcp.config import load_settings
from docs_mcp.loader import load_all
from docs_mcp.search import BM25Index
from docs_mcp.server import create_server

SAMPLE_DOCS = Path(__file__).resolve().parent.parent / "docs"


@pytest.fixture()
def docs_dir(tmp_path: Path) -> Path:
    """A private copy of the sample docs, so tests can add/edit files freely."""
    target = tmp_path / "docs"
    shutil.copytree(SAMPLE_DOCS, target)
    return target


def call(server, tool: str, args: dict | None = None):
    """Run one tool call through a real MCP client session (in-process)."""
    async def _go():
        async with Client(server) as c:
            return await c.call_tool(tool, args or {})
    return asyncio.run(_go())


# ------------------------------------------------------------------ loader --

def test_loads_all_supported_formats(docs_dir: Path):
    docs = {d.doc_id: d for d in load_all(load_settings(docs_dir))}
    assert {d.kind for d in docs.values()} == {"markdown", "text", "pdf"}
    # Front-matter title wins over the H1; PDF title comes from metadata.
    assert docs["handbook/onboarding.md"].title == "Engineering Onboarding Guide"
    assert docs["policies/security-policy.pdf"].title == "Information Security Policy"
    assert [s.page for s in docs["policies/security-policy.pdf"].sections] == [1, 2, 3]


def test_headings_inside_code_fences_are_ignored(docs_dir: Path):
    doc = next(d for d in load_all(load_settings(docs_dir)) if d.doc_id == "handbook/onboarding.md")
    titles = [s.title for s in doc.sections]
    assert "Day 2: Development environment" in titles
    assert not any("This is a comment" in t for t in titles)


def test_hidden_and_unsupported_files_are_skipped(docs_dir: Path):
    (docs_dir / ".env").write_text("SECRET=1")
    (docs_dir / ".git").mkdir()
    (docs_dir / ".git" / "notes.md").write_text("# secret")
    (docs_dir / "image.png").write_bytes(b"\x89PNG")
    ids = {d.doc_id for d in load_all(load_settings(docs_dir))}
    assert not any(i.startswith(".") or i.endswith(".png") for i in ids)


@pytest.mark.skipif(os.name == "nt", reason="symlinks need admin rights on Windows")
def test_symlinks_pointing_outside_are_skipped(docs_dir: Path, tmp_path: Path):
    outside = tmp_path / "private.md"
    outside.write_text("# Private\nsalary data")
    (docs_dir / "link.md").symlink_to(outside)
    assert "link.md" not in {d.doc_id for d in load_all(load_settings(docs_dir))}


# ------------------------------------------------------------------ search --

@pytest.fixture()
def index(docs_dir: Path) -> BM25Index:
    settings = load_settings(docs_dir)
    idx = BM25Index()
    idx.build(load_all(settings), settings.chunk_chars)
    return idx


@pytest.mark.parametrize(
    ("query", "expected_doc", "expected_section"),
    [
        ("postmortem deadline", "runbooks/incident-response.md", "Closing and postmortem"),
        ("promote replica", "runbooks/database-failover.md", "Manual failover procedure"),
        ("hardware security keys MFA", "policies/security-policy.pdf", "Page 2"),
        ("squash merge", "handbook/code-review-guidelines.md", "Merging"),
    ],
)
def test_top_hit_is_the_right_section(index, query, expected_doc, expected_section):
    top = index.search(query, top_k=1)[0]
    assert (top.doc_id, top.section) == (expected_doc, expected_section)


def test_compound_terms_and_plurals(index):
    # 'fail over' should find 'failover'; 'policies' should match 'policy'.
    assert index.search("fail over", top_k=1)[0].doc_id == "runbooks/database-failover.md"
    assert index.search("security policies", top_k=3)


def test_path_prefix_and_diversity(index):
    hits = index.search("incident", top_k=10, path_prefix="runbooks/")
    assert hits and all(h.doc_id.startswith("runbooks/") for h in hits)
    per_doc = [h.doc_id for h in index.search("the incident severity postmortem", top_k=10)]
    assert max(per_doc.count(d) for d in per_doc) <= 2  # max_per_doc cap


def test_no_results_for_stopwords_or_unknown_terms(index):
    assert index.search("the and of", top_k=5) == []
    assert index.search("kubernetes helm", top_k=5) == []


# --------------------------------------------------------------- MCP tools --

def test_tools_are_registered_read_only(docs_dir: Path):
    async def _go():
        async with Client(create_server(load_settings(docs_dir))) as c:
            return (await c.list_tools()).tools
    tools = {t.name: t for t in asyncio.run(_go())}
    assert set(tools) == {"list_documents", "search_docs", "get_document"}
    assert all(t.annotations and t.annotations.read_only_hint for t in tools.values())
    assert all(t.output_schema for t in tools.values())  # structured output enabled


def test_search_then_get_section(docs_dir: Path):
    server = create_server(load_settings(docs_dir))
    hit = call(server, "search_docs", {"query": "breach notification 72 hours"}).structured_content["results"][0]
    assert hit["doc_id"] == "policies/security-policy.pdf"
    doc = call(server, "get_document", {"doc_id": hit["doc_id"], "section": hit["section"]})
    assert "72 hours" in doc.structured_content["content"]


def test_get_document_pagination(docs_dir: Path):
    server = create_server(load_settings(docs_dir))
    args = {"doc_id": "runbooks/incident-response.md", "max_chars": 500}
    first = call(server, "get_document", args).structured_content
    assert first["truncated"] and first["next_offset"] == 500
    rest = call(server, "get_document", {**args, "offset": first["next_offset"], "max_chars": 50_000})
    assert not rest.structured_content["truncated"]
    assert first["content"] + rest.structured_content["content"] == \
        call(server, "get_document", {"doc_id": args["doc_id"], "max_chars": 50_000}).structured_content["content"]


@pytest.mark.parametrize("bad_id", ["../../etc/passwd", "/etc/passwd", "nope.md", ".env"])
def test_unknown_or_malicious_doc_ids_are_rejected(docs_dir: Path, bad_id: str):
    (docs_dir / ".env").write_text("SECRET=1")
    result = call(create_server(load_settings(docs_dir)), "get_document", {"doc_id": bad_id})
    assert result.is_error
    assert "Unknown doc_id" in result.content[0].text


def test_invalid_arguments_are_validated(docs_dir: Path):
    result = call(create_server(load_settings(docs_dir)), "search_docs", {"query": "x", "top_k": 500})
    assert result.is_error


def test_index_refreshes_when_files_change(docs_dir: Path):
    server = create_server(load_settings(docs_dir))
    assert not call(server, "search_docs", {"query": "zebra migration"}).structured_content["results"]
    (docs_dir / "new-note.md").write_text("# Zebra migration\nThe zebra migration ships in Q3.")
    hits = call(server, "search_docs", {"query": "zebra migration"}).structured_content["results"]
    assert hits and hits[0]["doc_id"] == "new-note.md"


def test_resource_and_prompt(docs_dir: Path):
    async def _go():
        async with Client(create_server(load_settings(docs_dir))) as c:
            res = await c.read_resource("docs://runbooks/database-failover.md")
            prompt = await c.get_prompt("answer_from_docs", {"question": "Who approves exceptions?"})
            return res, prompt
    res, prompt = asyncio.run(_go())
    assert res.contents[0].text.startswith("# Postgres Database Failover")
    assert "Who approves exceptions?" in prompt.messages[0].content.text
