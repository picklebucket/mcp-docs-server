"""Keyword search: chunking + BM25 ranking + snippet extraction.

Why BM25 and not embeddings?
    * Zero extra dependencies, no model download, no API key, no vector DB.
    * Deterministic and explainable - you can tell a stakeholder *why* a result ranked.
    * Very strong on enterprise docs, which are full of exact terms (product names,
      error codes, policy IDs) where keyword matching beats semantic similarity.
The `BM25Index` interface (build -> search) is deliberately small so it can be swapped
for a vector or hybrid index later without touching the MCP layer.

Why chunk documents?
    Ranking whole documents favours long files and returns snippets from the wrong
    place. Ranking ~1k-character chunks finds the *paragraph* that answers the question,
    which is exactly what an LLM wants to read first.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from .loader import Document

# Very common words carry no signal for ranking; dropping them sharpens scores.
_STOPWORDS = frozenset(
    "a an and are as at be by can do does for from how i if in is it its of on or "
    "our should that the their them then there these this to was we what when where "
    "which who why will with you your".split()
)
_TOKEN = re.compile(r"[a-z0-9]+")


def _stem(tok: str) -> str:
    """Tiny plural-folding stemmer so 'policies' matches 'policy' and 'tokens'
    matches 'token'. Deliberately conservative: aggressive stemmers (Porter etc.)
    can merge unrelated technical terms, which hurts precision on docs."""
    if len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith(("ss", "us", "is")):
        return tok[:-1]
    return tok


def tokenize(text: str) -> list[str]:
    return [_stem(t) for t in _TOKEN.findall(text.lower()) if t not in _STOPWORDS]


@dataclass
class Chunk:
    doc_id: str
    doc_title: str
    section: str
    page: int | None
    text: str


@dataclass
class SearchHit:
    doc_id: str
    title: str
    section: str
    page: int | None
    score: float
    snippet: str


def chunk_document(doc: Document, target_chars: int) -> list[Chunk]:
    """Split each section into paragraph-aligned chunks of roughly `target_chars`.

    Chunks never cross a section boundary, so every hit can report the heading (or
    PDF page) it came from - that's what lets the model cite its source precisely.
    """
    chunks: list[Chunk] = []
    for sec in doc.sections:
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", sec.text) if p.strip()]
        buf = ""
        for para in paragraphs:
            if buf and len(buf) + len(para) > target_chars:
                chunks.append(Chunk(doc.doc_id, doc.title, sec.title, sec.page, buf))
                buf = ""
            buf = f"{buf}\n\n{para}" if buf else para
        if buf:
            chunks.append(Chunk(doc.doc_id, doc.title, sec.title, sec.page, buf))
    return chunks


class BM25Index:
    """Okapi BM25 over chunks. ~40 lines; fine for thousands of chunks in memory."""

    def __init__(self, k1: float = 1.5, b: float = 0.75) -> None:
        # k1: how quickly repeated terms saturate. b: how strongly long chunks are
        # penalised. These are the standard defaults used by Lucene/Elasticsearch.
        self.k1, self.b = k1, b
        self.chunks: list[Chunk] = []
        self._tf: list[Counter[str]] = []
        self._len: list[int] = []
        self._df: Counter[str] = Counter()
        self._avg_len = 0.0

    def build(self, docs: list[Document], chunk_chars: int) -> None:
        self.chunks = [c for d in docs for c in chunk_document(d, chunk_chars)]
        self._tf, self._len, self._df = [], [], Counter()
        for c in self.chunks:
            # Headings are strong relevance signals, so the document title and section
            # title are indexed alongside the body text (a cheap form of field boosting).
            tokens = tokenize(f"{c.doc_title} {c.section} {c.text}")
            tf = Counter(tokens)
            self._tf.append(tf)
            self._len.append(len(tokens))
            self._df.update(tf.keys())
        self._avg_len = (sum(self._len) / len(self._len)) if self._len else 0.0

    def search(
        self,
        query: str,
        top_k: int = 5,
        path_prefix: str | None = None,
        max_per_doc: int = 2,
    ) -> list[SearchHit]:
        terms = tokenize(query)
        if not terms or not self.chunks:
            return []
        # Also try adjacent words joined together, so 'fail over' / 'on call' match
        # 'failover' / 'oncall'. Compounds that don't exist in the corpus score 0.
        terms += [a + b for a, b in zip(terms, terms[1:])]

        n = len(self.chunks)
        scored: list[tuple[float, int]] = []
        for i, tf in enumerate(self._tf):
            if path_prefix and not self.chunks[i].doc_id.startswith(path_prefix):
                continue
            score = 0.0
            for t in terms:
                f = tf.get(t)
                if not f:
                    continue
                # Rare terms (low document frequency) are worth more than common ones.
                idf = math.log(1 + (n - self._df[t] + 0.5) / (self._df[t] + 0.5))
                norm = self.k1 * (1 - self.b + self.b * self._len[i] / self._avg_len)
                score += idf * (f * (self.k1 + 1)) / (f + norm)
            if score > 0:
                scored.append((score, i))

        scored.sort(reverse=True)

        # Diversify: cap hits per document so one long file can't fill every slot.
        # For an LLM, 5 hits from 4 docs are far more useful than 5 hits from 1 doc.
        hits: list[SearchHit] = []
        per_doc: Counter[str] = Counter()
        for score, i in scored:
            c = self.chunks[i]
            if per_doc[c.doc_id] >= max_per_doc:
                continue
            per_doc[c.doc_id] += 1
            hits.append(SearchHit(c.doc_id, c.doc_title, c.section, c.page,
                                  round(score, 3), make_snippet(c.text, terms)))
            if len(hits) >= top_k:
                break
        return hits


def make_snippet(text: str, terms: list[str], width: int = 300) -> str:
    """Return the ~`width`-char window of `text` containing the most query terms.

    Snippets let the model judge relevance cheaply *before* it spends context on a
    full get_document call - this two-step "search, then fetch" pattern is the main
    way an MCP knowledge server keeps token usage low.
    """
    flat = " ".join(text.split())  # collapse newlines/indentation for a clean preview
    if len(flat) <= width:
        return flat

    # Find where query terms occur (prefix match so 'polic' finds 'policy'/'policies').
    pattern = re.compile(r"\b(" + "|".join(re.escape(t[:5]) for t in set(terms)) + r")", re.I)
    positions = [m.start() for m in pattern.finditer(flat)]
    if not positions:
        return flat[:width].rsplit(" ", 1)[0] + " …"

    # Pick the window that covers the most matches.
    best = max(positions, key=lambda p: sum(1 for q in positions if p <= q < p + width))
    start = max(0, best - width // 4)
    end = min(len(flat), start + width)
    snippet = flat[start:end]
    if start > 0:
        snippet = "… " + snippet.split(" ", 1)[-1]
    if end < len(flat):
        snippet = snippet.rsplit(" ", 1)[0] + " …"
    return snippet
