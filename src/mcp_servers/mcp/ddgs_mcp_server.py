import asyncio
import logging
import os
import random
import re
import time
from typing import Any

import primp
import pymupdf
import pymupdf4llm
from bs4 import BeautifulSoup
from ddgs import DDGS
from rank_bm25 import BM25Okapi
from snowballstemmer import stemmer
from fastmcp import FastMCP
from browser_fetch import allowed_url, browser_fetch

# --- CONFIGURATION ---
HOST = os.getenv("DDGS_MCP_HOST", "0.0.0.0")
PORT = int(os.getenv("DDGS_MCP_PORT", "9082"))
MIN_DELAY_SEC = float(os.getenv("DDGS_MIN_DELAY", "1.5"))
MAX_DELAY_SEC = float(os.getenv("DDGS_MAX_DELAY", "4.0"))
PLAYWRIGHT_URL = os.getenv("DDGS_PLAYWRIGHT_URL")
PLAYWRIGHT_HOSTS = {host.strip().lower() for host in os.getenv("DDGS_PLAYWRIGHT_HOSTS", "").split(",") if host.strip()}
logger = logging.getLogger(__name__)

# Standalone FastMCP v2+ initialization (host/port go in mcp.run)
mcp = FastMCP("ddgs-mcp")

_rate_lock = asyncio.Lock()
_last_request_ts = 0.0


async def _respect_rate_limit() -> float:
    """Enforces randomized delay between outbound search/fetch calls."""
    global _last_request_ts
    target_gap = random.uniform(MIN_DELAY_SEC, MAX_DELAY_SEC)
    elapsed = time.monotonic() - _last_request_ts
    slept = 0.0
    if elapsed < target_gap:
        slept = target_gap - elapsed
        await asyncio.sleep(slept)
    _last_request_ts = time.monotonic()
    return round(slept, 2)


MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024
STOPWORDS = frozenset("a an and are as at be by for from how in is it of on or that the to was what when where which why with".split())
HEADINGS = re.compile(r"^\s*(?:#{1,6}\s+.+|\*\*.+\*\*\s*)$", re.MULTILINE)


def _toc_window(toc, terms, tokenize, page_count):
    matches = [(len(terms.intersection(tokenize(title))), index)
               for index, (_, title, _) in enumerate(toc)]
    if not matches:
        return []
    score, index = max(matches, key=lambda item: (item[0], -item[1]))
    level, _, start = toc[index]
    if not score or not 1 <= start <= page_count:
        return []
    end = next((page for depth, _, page in toc[index + 1:]
                if depth <= level and page > start), page_count + 1)
    return list(range(start - 1, min(end - 1, start + 19, page_count)))


def _pdf_excerpt(pdf_bytes: bytes, query: str, max_chars: int, expansion_terms: list[str]) -> dict[str, Any]:
    english = stemmer("english")

    def tokenize(text):
        words = re.findall(r"[^\W_]+", text.casefold())
        return english.stemWords([word for word in words if word not in STOPWORDS])

    terms = set(tokenize(query))
    expanded = set(tokenize(" ".join(expansion_terms))) - terms

    def rank(doc, indices):
        chunks = pymupdf4llm.to_markdown(doc, pages=indices, page_chunks=True, use_ocr=False)
        pages = [(index, chunk["text"].strip()) for index, chunk in zip(indices, chunks) if chunk["text"].strip()]
        if not pages or not (terms or expanded):
            return pages
        corpus = [tokenize(text) + tokenize(" ".join(HEADINGS.findall(text))) * 2 for _, text in pages]
        if not any(corpus):
            return []
        index = BM25Okapi(corpus)
        for term in (terms | expanded) & index.idf.keys():
            index.idf[term] = max(index.idf[term], 0.1)
        scores = 2 * index.get_scores(sorted(terms)) + index.get_scores(sorted(expanded))
        matches = [i for i, tokens in enumerate(corpus) if (terms | expanded).intersection(tokens)]
        return [pages[i] for i in sorted(matches, key=lambda i: (-scores[i], pages[i][0]))]

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        page_count = len(doc)
        text_length = 0
        for page in doc:
            text_length += len(page.get_text().strip())
            if text_length >= 20:
                break
        if text_length < 20:
            return {"format": "pdf_markdown", "content": "", "page_count": page_count,
                    "selected_pages": [], "truncated": False, "error": "PDF has insufficient embedded text"}
        candidates = _toc_window(doc.get_toc(), terms, tokenize, page_count) if terms else []
        pages = rank(doc, candidates) if candidates else []
        if not pages:
            pages = rank(doc, list(range(page_count)))
        metadata = [{"pdf_page": number + 1, "page_label": doc[number].get_label() or None}
                    for number, _ in pages[:12]]

    excerpts = []
    selected = []
    remaining = max_chars
    clipped = False
    for info, (_, text) in zip(metadata, pages):
        heading = f"\n\n## PDF page {info['pdf_page']}\n\n" if excerpts else f"## PDF page {info['pdf_page']}\n\n"
        if remaining <= len(heading):
            break
        excerpt = (heading + text)[:remaining]
        clipped = len(excerpt) < len(heading) + len(text)
        excerpts.append(excerpt)
        selected.append(info)
        remaining -= len(excerpt)

    return {
        "format": "pdf_markdown",
        "content": "".join(excerpts),
        "page_count": page_count,
        "selected_pages": [info["pdf_page"] for info in selected],
        "page_references": selected,
        "truncated": len(selected) < len(pages) or clipped,
    }


@mcp.tool
async def search(query: str, max_results: int = 5) -> dict[str, Any]:
    """
    Search the web using ddgs metasearch with randomized rate-limit spacing.
    Returns titles, URLs, and snippets.
    """
    clamped_max = max(1, min(max_results, 10))
    async with _rate_lock:
        waited = await _respect_rate_limit()

        def _do_search():
            with DDGS() as ddgs:
                return list(ddgs.text(query, max_results=clamped_max))

        try:
            raw_results = await asyncio.to_thread(_do_search)
        except Exception as exc:
            return {"query": query, "error": str(exc), "results": []}

    cleaned = [
        {
            "title": r.get("title", ""),
            "url": r.get("href", ""),
            "snippet": r.get("body", ""),
        }
        for r in raw_results
    ]
    return {
        "query": query,
        "rate_limit_delay_sec": waited,
        "count": len(cleaned),
        "results": cleaned,
    }


@mcp.tool
async def fetch_content(url: str, max_chars: int = 10000, query: str = "", expansion_terms: list[str] | None = None) -> dict[str, Any]:
    """
    Fetch a webpage or PDF URL using primp (Chrome TLS impersonation)
    with randomized rate-limit spacing. For PDFs, supply a query to select
    up to 12 pages using TOC-guided BM25. Supply related terms in expansion_terms.
    Without a query or expansion terms, return the first pages containing text.
    """
    if max_chars <= 0:
        return {"url": url, "error": "max_chars must be positive", "content": ""}

    async with _rate_lock:
        waited = await _respect_rate_limit()
        try:
            async with primp.AsyncClient(
                impersonate="chrome_145",
                follow_redirects=True,
                timeout=20.0,
            ) as client:
                resp = await client.get(url, stream=True)
                try:
                    status = resp.status_code
                    if status != 200 and not (status == 403 and PLAYWRIGHT_URL and allowed_url(url, PLAYWRIGHT_HOSTS)):
                        return {"url": url, "error": f"HTTP {resp.status_code}", "content": ""}

                    if status == 200:
                        content_type = resp.headers.get("content-type", "").lower()
                        final_url = str(resp.url)
                        raw_bytes = bytearray()
                        async for chunk in resp.aiter_bytes(65536):
                            if len(raw_bytes) + len(chunk) > MAX_DOWNLOAD_BYTES:
                                return {"url": final_url, "error": "Download exceeds 25 MiB", "content": ""}
                            raw_bytes.extend(chunk)
                finally:
                    await resp.aclose()
        except Exception as exc:
            return {"url": url, "error": str(exc), "content": ""}
        if status == 403:
            try:
                await _respect_rate_limit()
                raw_bytes, content_type, final_url = await browser_fetch(
                    PLAYWRIGHT_URL, url, PLAYWRIGHT_HOSTS, MAX_DOWNLOAD_BYTES)
            except Exception as exc:
                logger.warning("Playwright fallback failed (%s)", type(exc).__name__)
                return {"url": url, "error": "HTTP 403", "content": ""}

    is_pdf = ("application/pdf" in content_type or raw_bytes.startswith(b"%PDF-")
              or final_url.lower().endswith(".pdf"))
    if is_pdf:
        try:
            excerpt = await asyncio.to_thread(_pdf_excerpt, bytes(raw_bytes), query, max_chars, expansion_terms or [])
        except (RuntimeError, ValueError) as exc:
            return {"url": final_url, "error": str(exc), "content": ""}
        return {"url": final_url, "rate_limit_delay_sec": waited, **excerpt}

    soup = BeautifulSoup(raw_bytes.decode("utf-8", errors="replace"), "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
        tag.decompose()
    text = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
    return {
        "url": final_url,
        "format": "html_text",
        "rate_limit_delay_sec": waited,
        "truncated": len(text) > max_chars,
        "content": text[:max_chars],
    }


if __name__ == "__main__":
    mcp.run(transport="http", host=HOST, port=PORT)
