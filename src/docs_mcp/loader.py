"""Document loading: files on disk -> normalised `Document` objects.

Why a normalisation layer? The MCP tools (search, retrieval) shouldn't care whether
content came from Markdown, plain text or a PDF. Every loader produces the same shape:
a title, the full text, and a list of *sections* (Markdown headings, or PDF pages).
Sections give the model a way to fetch just the part it needs instead of a whole file.

Adding a new format (e.g. .docx, .html, Confluence export) means writing one more
`_load_xxx` function and registering it in `_LOADERS` - nothing else changes.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .config import Settings

# IMPORTANT for stdio MCP servers: never print() to stdout. stdout *is* the JSON-RPC
# channel to the host, so stray output corrupts the protocol. Python's logging module
# writes to stderr by default, which hosts capture into their log files.
log = logging.getLogger("docs_mcp.loader")


@dataclass
class Section:
    """A navigable slice of a document: a Markdown heading block or a PDF page."""

    title: str
    text: str
    level: int = 1           # heading depth (1 = '#'); PDFs use 1 for every page
    page: int | None = None  # 1-based page number for PDFs, else None


@dataclass
class Document:
    doc_id: str              # stable ID = path relative to DOCS_DIR, POSIX style
    title: str
    kind: str                # "markdown" | "text" | "pdf"
    path: Path
    text: str
    sections: list[Section] = field(default_factory=list)
    size_bytes: int = 0
    modified: str = ""       # ISO-8601 UTC timestamp

    @property
    def char_count(self) -> int:
        return len(self.text)


# --------------------------------------------------------------------------- #
# Format-specific loaders
# --------------------------------------------------------------------------- #

_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")


def _load_markdown(path: Path) -> tuple[str, str, list[Section]]:
    raw = path.read_text(encoding="utf-8", errors="replace")

    # Optional YAML front matter (common in docs-as-code repos). We only need the
    # title, so a tiny regex is enough - no YAML dependency required.
    title: str | None = None
    if m := _FRONT_MATTER.match(raw):
        for line in m.group(1).splitlines():
            if line.lower().startswith("title:"):
                title = line.split(":", 1)[1].strip().strip("\"'")
        raw = raw[m.end():]

    # Split into sections on headings. We track fenced code blocks so that a
    # '# comment' inside a bash snippet isn't mistaken for a heading.
    sections: list[Section] = []
    current_title, current_level, buf = "Introduction", 1, []
    in_fence = False
    for line in raw.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
        heading = None if in_fence else _HEADING.match(line)
        if heading:
            if "".join(buf).strip():
                sections.append(Section(current_title, "\n".join(buf).strip(), current_level))
            current_level, current_title, buf = len(heading.group(1)), heading.group(2), []
            # First H1 becomes the document title if front matter didn't give one.
            if title is None and current_level == 1:
                title = current_title
        else:
            buf.append(line)
    if "".join(buf).strip():
        sections.append(Section(current_title, "\n".join(buf).strip(), current_level))

    return title or _title_from_filename(path), raw.strip(), sections


def _load_text(path: Path) -> tuple[str, str, list[Section]]:
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    # Plain text has no structure, so the first non-empty line is the best title guess.
    first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    title = first_line[:80] if first_line else _title_from_filename(path)
    return title, text, [Section(title, text)]


def _load_pdf(path: Path) -> tuple[str, str, list[Section]]:
    # Imported lazily so the server still starts (and serves Markdown) even if the
    # optional PDF dependency is missing in a minimal install.
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    sections: list[Section] = []
    for i, page in enumerate(reader.pages, start=1):
        # extract_text() works on text-based PDFs. Scanned (image-only) PDFs return
        # an empty string - those need OCR, which is out of scope for this server.
        page_text = (page.extract_text() or "").strip()
        if page_text:
            sections.append(Section(f"Page {i}", page_text, level=1, page=i))

    # Prefer the PDF's embedded metadata title; fall back to the filename.
    meta_title = (reader.metadata.title if reader.metadata else None) or ""
    title = meta_title.strip() or _title_from_filename(path)
    text = "\n\n".join(s.text for s in sections)
    if not text:
        log.warning("No extractable text in %s (scanned PDF?)", path.name)
    return title, text, sections


# Registry: extension -> (kind, loader). The single place to plug in new formats.
_LOADERS: dict[str, tuple[str, Callable[[Path], tuple[str, str, list[Section]]]]] = {
    ".md": ("markdown", _load_markdown),
    ".markdown": ("markdown", _load_markdown),
    ".txt": ("text", _load_text),
    ".pdf": ("pdf", _load_pdf),
}


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #

def iter_candidate_files(settings: Settings) -> Iterator[Path]:
    """Yield supported files under DOCS_DIR, skipping hidden files and folders.

    Hidden paths (.git, .env, .obsidian, ...) are excluded on purpose: they are
    rarely knowledge content and frequently contain things you must not leak.
    """
    for path in sorted(settings.docs_dir.rglob("*")):
        rel = path.relative_to(settings.docs_dir)
        if any(part.startswith(".") for part in rel.parts):
            continue
        if not (path.is_file() and path.suffix.lower() in settings.extensions):
            continue
        # A symlink inside the folder could point anywhere on disk (e.g. ~/.ssh).
        # Only index files whose *real* location is inside DOCS_DIR.
        if not path.resolve().is_relative_to(settings.docs_dir):
            log.warning("Skipping %s: symlink points outside DOCS_DIR", rel)
            continue
        yield path


def load_document(path: Path, settings: Settings) -> Document | None:
    """Load a single file. Returns None (and logs why) instead of raising, so one
    corrupt or oversized file never takes down indexing of the whole folder."""
    try:
        stat = path.stat()
        if stat.st_size > settings.max_file_bytes:
            log.warning("Skipping %s: %d bytes exceeds limit", path.name, stat.st_size)
            return None
        kind, loader = _LOADERS[path.suffix.lower()]
        title, text, sections = loader(path)
    except Exception as exc:  # noqa: BLE001 - deliberately broad: isolate bad files
        log.warning("Failed to load %s: %s", path, exc)
        return None

    return Document(
        doc_id=path.relative_to(settings.docs_dir).as_posix(),
        title=title,
        kind=kind,
        path=path,
        text=text,
        sections=sections,
        size_bytes=stat.st_size,
        modified=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
    )


def load_all(settings: Settings) -> list[Document]:
    docs = [d for p in iter_candidate_files(settings) if (d := load_document(p, settings))]
    log.info("Loaded %d documents from %s", len(docs), settings.docs_dir)
    return docs


def _title_from_filename(path: Path) -> str:
    return path.stem.replace("-", " ").replace("_", " ").strip().title()
