"""Download → convert → cache orchestration.

This is the single entry point the MCP tools call.  It owns:

* cache lookup (Markdown first, then PDF, then the network),
* resolver ordering (:func:`academic_mcp.resolvers.plan`),
* PDF validity checks (a corrupt cache entry must never be served),
* Markdown conversion (:mod:`academic_mcp.mineru`, the only path).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from . import mineru, storage, supplement
from .config import settings
from .resolvers import Attempt, Paper, plan, run

logger = logging.getLogger("academic_mcp.pipeline")

# Per-paper locks, NOT one global lock.
#
# The first version used a single asyncio.Lock around the whole fetch. That
# serialised *unrelated* papers too, and because MinerU conversion (30-60 s)
# happened while holding it, ten concurrent readers queued for ~10 minutes.
# What we actually need is deduplication per paper: the browser resolver has
# its own semaphore, so different papers can safely proceed in parallel.
_key_locks: dict[str, asyncio.Lock] = {}
_key_locks_guard = asyncio.Lock()


async def _lock_for(key: str) -> asyncio.Lock:
    async with _key_locks_guard:
        lock = _key_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            _key_locks[key] = lock
        return lock


@dataclass
class FetchOutcome:
    ok: bool
    key: str = ""
    doi: str = ""
    text: str = ""
    pdf_path: str = ""
    md_path: str = ""
    strategy: str = ""
    source: str = ""  # "cache" | "download" | "convert"
    attempts: list[Attempt] = field(default_factory=list)
    error: str = ""
    # The paper's supplementary material. Deliberately a separate field rather
    # than a merged text: the appendix is a different document with its own
    # path, and folding it into the article's Markdown would make every reader
    # pay for it whether or not it wanted the derivation.
    supp: supplement.SuppResult | None = None

    def succeed(self, text: str, strategy: str, source: str) -> FetchOutcome:
        self.ok = True
        self.text = text
        self.strategy = strategy
        self.source = source
        self.md_path = str(storage.md_path(self.key))
        return self

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "doi": self.doi,
            "key": self.key,
            "chars": len(self.text),
            "pdf_path": self.pdf_path,
            "md_path": self.md_path,
            "strategy": self.strategy,
            "source": self.source,
            "attempts": [a.as_dict() for a in self.attempts],
            "supp": self.supp.as_dict() if self.supp is not None else None,
            "error": self.error,
        }


class PipelineError(RuntimeError):
    pass


def _resolve_key(doi: str, title: str) -> str:
    key = storage.doi_to_key(doi)
    if not key and title:
        key = storage.doi_to_key(title[:80]) or "_".join(title.split()[:8])[:80]
    return key


async def _convert_with_budget(pdf_path: str, key: str, *, force: bool) -> str:
    """Convert one PDF under a hard outer deadline.

    The conversion is blocking (httpx + polling + zip extraction) and runs in a
    worker thread, so `asyncio.wait_for` can only stop WAITING for it — the
    thread finishes on its own. Stopping the wait is still the point: the tool
    call returns a named, actionable error instead of being killed by the
    harness after the retries multiplied the per-poll timeout, and the per-key
    lock is released with it.

    The bound exists because the inner numbers multiply: `_poll` waits
    `mineru_timeout` (900 s) per attempt, `convert_document` retries twice, and
    `convert_paper_pdf` retried twice more — about an hour in the worst case.
    An explicit `mineru_timeout` can still be LARGER than this for a genuinely
    huge document, so the budget wins and says so.
    """
    budget = max(60.0, settings.convert_budget)
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(mineru.convert_paper_pdf, pdf_path, key, force=force),
            timeout=budget,
        )
    except TimeoutError:
        raise mineru.MineruError(
            f"conversion exceeded the {budget:.0f}s budget (ACADEMIC_CONVERT_BUDGET). "
            "The PDF is cached, so a later call retries only the conversion step; "
            "for a very large document raise the budget or convert a page range first."
        ) from None


async def _resolve(paper: Paper, outcome: FetchOutcome) -> bytes | None:
    """Run the planned resolvers in order; return PDF bytes or None."""
    for resolver in plan(paper):
        data, attempt = await run(resolver, paper)
        outcome.attempts.append(attempt)
        if data:
            outcome.strategy = resolver.name
            return data
    return None


async def _supplements(
    doi: str, title: str, key: str, *, force: bool
) -> supplement.SuppResult | None:
    """Fetch this paper's supplementary material — never failing the paper.

    Under its own per-key lock, released by the article's step before this one
    starts: converting an SI takes a minute, and a second reader who only wants
    the article must not queue behind it. Two concurrent readers of the *same*
    paper still collapse into one supplement pass.
    """
    if not settings.supp_enabled or not key:
        return None
    async with await _lock_for(f"supp:{key}"):
        try:
            return await asyncio.wait_for(
                supplement.ensure(doi=doi, key=key, title=title, force=force),
                # The inner budget bounds the work; this bounds the call even if
                # a publisher stalls a page fetch that the inner budget cannot
                # interrupt (a blocking httpx read only ends at its timeout).
                timeout=max(60.0, settings.supp_budget) + 120.0,
            )
        except TimeoutError:
            logger.warning("supplement step exceeded its budget for %s", doi)
            return supplement.SuppResult(
                status="partial", key=key, doi=doi,
                notes=["supplement step timed out"],
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("supplement step failed for %s: %s", doi, exc)
            return supplement.SuppResult(
                status="unreachable", key=key, doi=doi,
                notes=[f"{type(exc).__name__}: {exc}"[:200]],
            )


async def ensure_supplements(
    doi: str = "", title: str = "", *, key: str = "", force: bool = False
) -> supplement.SuppResult | None:
    """Fetch only the supplementary material (article already on disk).

    The ``get_paper`` tool uses this when the article is cached: without it, a
    paper downloaded before this feature existed would never get its appendix,
    because the cached path returns before the pipeline is ever called.
    """
    if not settings.supp_enabled:
        return None
    key = key or _resolve_key(storage.normalize_doi(doi), title)
    if not key:
        return None
    settings.ensure_dirs()
    return await _supplements(storage.normalize_doi(doi), title, key, force=force)


async def _text(
    doi: str, title: str, first_author: str, *, key: str, force: bool
) -> FetchOutcome:
    """Cache → convert → network, under the per-key lock."""
    outcome = FetchOutcome(ok=False, key=key, doi=doi)

    # 1. Markdown cache.
    if not force:
        cached = storage.read_md(key)
        if cached:
            outcome.succeed(cached, "cache", "cache")
            return outcome

    async with await _lock_for(key):
        # Re-check inside the lock: another caller may have finished while we waited.
        if not force:
            cached = storage.read_md(key)
            if cached:
                outcome.succeed(cached, "cache", "cache")
                return outcome

        # 2. PDF cache → convert.
        pdf = storage.pdf_path(key)
        if not force and storage.is_valid_pdf(pdf):
            outcome.pdf_path = str(pdf)
            try:
                text = await _convert_with_budget(pdf, key, force=False)
                storage.write_md(key, text)
                outcome.succeed(text, f"cache-pdf+{settings.mineru_model}", "convert")
                return outcome
            except mineru.MineruError as exc:
                outcome.error = str(exc)
                return outcome
        elif pdf.exists():
            storage.discard_invalid_pdf(pdf)

        # 3. Network.
        paper = Paper(doi=doi, title=title, first_author=first_author, key=key)
        data: bytes | None = None
        try:
            data = await asyncio.wait_for(
                _resolve(paper, outcome), timeout=settings.download_budget
            )
        except TimeoutError:
            outcome.error = f"download exceeded {settings.download_budget:.0f}s budget"
            return outcome

        if not data:
            outcome.error = "all download strategies failed"
            return outcome

        if not storage.looks_like_pdf(data):
            outcome.error = f"downloaded {len(data)} bytes but it is not a PDF"
            return outcome

        outcome.pdf_path = str(storage.write_pdf(key, data))
        try:
            text = await _convert_with_budget(outcome.pdf_path, key, force=force)
        except mineru.MineruError as exc:
            # The PDF is cached, so a later call only needs the (cheap)
            # conversion step — this is a recoverable failure.
            outcome.error = f"downloaded PDF but conversion failed: {exc}"
            return outcome

        storage.write_md(key, text)
        outcome.succeed(text, f"{outcome.strategy}+{settings.mineru_model}", "download")
        return outcome


async def get_text(
    doi: str = "",
    title: str = "",
    first_author: str = "",
    *,
    force: bool = False,
    include_supp: bool = True,
) -> FetchOutcome:
    """Return the full text (Markdown) of a paper, downloading if needed.

    ``include_supp`` (default true) also obtains the paper's supplementary
    material: the appendix is a separate document under a publisher-chosen name,
    so it is stored and converted separately and reported in ``outcome.supp``.
    That step is best-effort — it can be missing, paywalled or slow, and none of
    those turn a downloaded paper into a failed one.
    """
    if not doi and not title:
        return FetchOutcome(ok=False, error="either doi or title is required")

    settings.ensure_dirs()
    doi = storage.normalize_doi(doi)
    key = _resolve_key(doi, title)
    if not key:
        return FetchOutcome(ok=False, error="could not derive a storage key")

    outcome = await _text(doi, title, first_author, key=key, force=force)
    # Outside the article's lock on purpose — see `_supplements`.
    if include_supp and outcome.ok:
        outcome.supp = await _supplements(doi, title, key, force=force)
    return outcome


async def get_pdf(
    doi: str = "",
    title: str = "",
    first_author: str = "",
    *,
    include_supp: bool = True,
) -> FetchOutcome:
    """Return the path to a downloaded PDF (no conversion of the article).

    Supplements are still fetched and converted when ``include_supp`` is set:
    asking for the PDF of a paper without its appendix has the same problem as
    asking for the text without it.
    """
    if not doi and not title:
        return FetchOutcome(ok=False, error="either doi or title is required")
    settings.ensure_dirs()
    doi = storage.normalize_doi(doi)
    key = _resolve_key(doi, title)
    outcome = FetchOutcome(ok=False, key=key, doi=doi)

    # Same per-key lock as get_text: two callers after the same paper would
    # otherwise both download it and both write the same file.
    async with await _lock_for(key):
        pdf = storage.pdf_path(key)
        if storage.is_valid_pdf(pdf):
            outcome.ok = True
            outcome.pdf_path = str(pdf)
            outcome.strategy = "cache"
            outcome.source = "cache"
        else:
            if pdf.exists():
                storage.discard_invalid_pdf(pdf)

            paper = Paper(doi=doi, title=title, first_author=first_author, key=key)
            try:
                data = await asyncio.wait_for(
                    _resolve(paper, outcome), timeout=settings.download_budget
                )
            except TimeoutError:
                outcome.error = f"download exceeded {settings.download_budget:.0f}s budget"
                return outcome

            if data and storage.looks_like_pdf(data):
                outcome.ok = True
                outcome.pdf_path = str(storage.write_pdf(key, data))
                outcome.strategy = outcome.strategy or "download"
                outcome.source = "download"
            else:
                outcome.error = "all download strategies failed"
                return outcome

    if include_supp:
        outcome.supp = await _supplements(doi, title, key, force=False)
    return outcome
