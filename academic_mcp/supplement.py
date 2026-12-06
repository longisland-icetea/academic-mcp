"""Supplementary material — the rest of the paper.

A paper is two documents far more often than not: the article, and a separate
file the publisher hosts under a name of its own choosing.  Measured across the
papers this deployment reads:

    Springer Nature   "Supplementary information"  → static-content.springer.com/esm/…
    APS               "Supplemental Material"      → journals.aps.org/<j>/supplemental/…
    Science           "Supplementary Materials"    → science.org/doi/suppl/…
    Elsevier          "Document S1"                → ars.els-cdn.com/…-mmc1.pdf
    Wiley             "Supporting Information"     → …/action/downloadSupplement?…
    arXiv             "Ancillary files"            → arxiv.org/src/<id>/anc/…
    PMC / BMC         "Additional file"            → …/bin/….

So there is no name to hard-code and no single URL shape to build.  Discovery is
therefore *content-driven*: fetch whatever page lists the paper's assets, collect
the anchors, and accept one only when it carries a supplement cue **and** points
at a storable document.  A link with neither is a figure, a reference, or the
article's own PDF — all of which must not be mistaken for the appendix.

Two properties are deliberate:

* **The paper is never failed by its supplement.**  Everything here is
  best-effort and reported separately; a paywalled SI leaves the article intact.
* **The index is the state.**  ``data/supp/<key>/index.json`` names every file,
  whether it downloaded, and whether it converted.  A run that dies mid-way
  leaves enough behind for the next call to resume instead of re-downloading —
  and a conversion failure costs only the conversion retry, never the download.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urljoin, urlparse

from . import httpclient, mineru, storage
from .config import settings
from .markdown import clean_markdown

logger = logging.getLogger("academic_mcp.supplement")

# ── What counts as supplementary material ──────────────────────────────────
#
# Three independent cues.  At least one must fire, and the URL must point at a
# storable document; that combination is what keeps "Download PDF" (the article
# itself) and "Fig. 4" out of the list.
_SUPP_TEXT = re.compile(
    r"(?i)(supplement|supporting\s+information|electronic\s+supplementary|"
    r"auxiliary\s+material|additional\s+file|ancillary|supporting\s+material|"
    r"appendi(x|ces)|annex(es)?|extended\s+data|data\s+supplement)"
)
# URL shapes that only ever carry a supplement, whatever the anchor text says.
_HREF_CUE = re.compile(
    r"(?i)(supplement|supp-info|suppl_file|/suppl/|esm/|moesm|mmc\d|"
    r"/anc/|downloadsupplement|supporting[-_]?information|/bin/|"
    r"article-supplement|supplementary-data)"
)
# A path that only ever serves a supplement, whatever its shape. ACS is the
# reason this exists: its SI URL is `/ancac3/article-supplement/<id>/pdf/
# <name>_si_001/` — no extension, and a `/pdf/` segment that the article-PDF
# rule read as "this is the paper itself". Both readings were wrong.
_SUPP_PATH = re.compile(
    r"(?i)(article-supplement|supplementary-data|/suppl_file/|/supplemental/|"
    r"esm/|moesm|downloadsupplement|/anc/)"
)
# Containers (section/div ids and classes) that qualify every link inside them.
_CONTAINER = re.compile(
    r"(?i)(supplement|supporting|ancillary|additional-file|electronic-supplementary)"
)
# Assets that are part of the *record* but not of the paper's scientific
# appendix.  A Nature "Peer Review File" is a 40-page referee transcript: it
# would cost a MinerU conversion and add nothing to a derivation.
#
# "Source data" (the ``MOESM*.xlsx`` behind each figure) stays blocked on
# purpose: it is the numbers behind a plot, not the paper's appendix. Audited
# 2026-12-07 against nature.com itself — the 17 Nature papers that failed that
# batch carry Source Data and/or a Peer Review File and **no Supplementary
# Information PDF at all**, so "none" is their correct answer. What was wrong
# was saying so with an empty `notes`; see `skipped_summary()`.
_BLOCKED = re.compile(
    r"(?i)(peer[-_ ]?review|reporting[-_ ]?summary|decision[-_ ]?letter|"
    r"author[-_ ]?response|transparent[-_ ]?peer|editor'?s?[-_ ]?summary|"
    r"figshare|source[-_ ]?data|supplementary[-_ ]?video|supplementary[-_ ]?movie|"
    # Springer Nature exports every figure as a one-slide .ppt under the SAME
    # "Supplementary information" heading. Measured on 10.1038/nature26154:
    # four such files, 4 MinerU conversions, ~300 characters each, and no
    # actual appendix — the section is a figure-download service, not the SI.
    r"powerpoint|slides?\s+for\s+fig)"
)
# The article's own PDF, in every spelling the publishers use.  Downloading it
# again as a "supplement" would double the cache and confuse the reader.
_MAIN_PDF_PATH = re.compile(
    r"(?i)/(pdf|pdfdirect|epdf|articlepdf|pdfft|content/pdf|doi/pdf|doi/epdf|"
    r"fulltext|stampPDF)(/|$)"
)

# Ranked: the appendix is a document, and when a page offers several kinds the
# PDF is the one that carries the derivation. Slides are the weakest evidence a
# page has anything to do with the paper's supplement.
_DOC_EXTS = {".pdf", ".doc", ".docx", ".rtf", ".odt"}
_SHEET_EXTS = {".xls", ".xlsx", ".csv", ".tsv"}
_SLIDE_EXTS = {".ppt", ".pptx"}
_ARCHIVE_EXTS = {".zip", ".tar", ".gz", ".tgz", ".7z", ".rar"}
_TEXT_EXTS = {
    ".txt", ".tex", ".dat", ".json", ".xml", ".m", ".nb", ".py",
    ".f90", ".f", ".c", ".h", ".ipynb", ".md", ".h5", ".hdf5",
}
_STORABLE = _DOC_EXTS | _SHEET_EXTS | _SLIDE_EXTS | _ARCHIVE_EXTS | _TEXT_EXTS
# MinerU can parse exactly these; anything else is stored but not converted.
_CONVERTIBLE_KINDS = {"pdf", "doc", "docx", "ppt", "pptx", "xls", "xlsx"}
# A conversion that failed three times is not going to succeed on the fourth:
# the file itself is the problem. Bounded so one corrupt SI does not cost a
# MinerU round trip every time the paper is read.
CONVERT_ATTEMPTS = 3
# Failures that say nothing about the file: a lapsed token, an exhausted quota,
# a busy service. Counting those against the retry budget would let one bad
# afternoon permanently mark a perfectly good supplement as unconvertible —
# measured 2026-12-06, when a revoked MinerU token burned the budget of two
# Elsevier files in one call.
_TRANSIENT_CONVERT = ("token", "authenticat", "quota", "renew", "busy",
                      "rate limit", "429", "502", "503", "timed out", "timeout")

_CT_SUFFIX = {
    "application/pdf": ".pdf",
    "application/zip": ".zip",
    "application/x-zip-compressed": ".zip",
    "application/msword": ".doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.ms-powerpoint": ".ppt",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
}

# Browser-rendered discovery is only worth its ~20-60 s when the plain GET was
# refused rather than merely empty: a 200 page with no supplement links means
# the paper has none, and a real browser would find the same nothing.
_REFUSED = ("denied", "403", "401", "429", "challenge")

# Links found by a browser session belong to publishers that refuse plain
# clients, so their FILES refuse us too: those get one browser fetch instead of
# a second httpx attempt that is certain to 403.
_BROWSER_SOURCES = {"landing-page-browser", "browser-direct", "aps-supplemental",
                    "template"}


@dataclass
class SuppLink:
    """One candidate found on a page, before it is downloaded."""

    url: str
    label: str = ""
    source: str = "landing"
    score: int = 0
    # Set when the browser already has the bytes (a URL that *is* the
    # supplement). Re-downloading it over httpx would be refused, since the
    # browser session's cookies are what made it reachable.
    data: bytes = b""


@dataclass
class SuppFile:
    """One supplementary file: downloaded, maybe converted."""

    name: str
    kind: str = "other"
    url: str = ""
    source: str = ""
    path: str = ""
    md_path: str = ""
    size: int = 0
    chars: int = 0
    ok: bool = False
    converted: bool = False
    error: str = ""
    convert_error: str = ""
    # How many times a conversion was attempted. Bounded so a genuinely
    # unconvertible file (a corrupt PDF) stops costing a MinerU round trip on
    # every later read of the paper, while a transient failure still retries.
    convert_attempts: int = 0

    def as_dict(self) -> dict:
        out = {
            "name": self.name,
            "kind": self.kind,
            "bytes": self.size,
            "ok": self.ok,
            "converted": self.converted,
            "path": self.path,
        }
        if self.md_path:
            out["md_path"] = self.md_path
            out["chars"] = self.chars
        if self.url:
            out["url"] = self.url
        if self.source:
            out["source"] = self.source
        if self.error:
            out["error"] = self.error
        if self.convert_error:
            out["convert_error"] = self.convert_error
        return out


@dataclass
class SuppResult:
    """Outcome of one supplement pass, cached as the paper's index."""

    status: str = "none"  # ok | partial | none | unreachable | disabled
    key: str = ""
    doi: str = ""
    title: str = ""
    files: list[SuppFile] = field(default_factory=list)
    md_path: str = ""
    chars: int = 0
    article_url: str = ""
    sources: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    seconds: float = 0.0
    cached: bool = False
    fetched_at: str = ""

    def age(self) -> float:
        """Seconds since this verdict was written (inf when unknown)."""
        try:
            then = time.mktime(time.strptime(self.fetched_at, "%Y-%m-%d %H:%M:%S"))
        except (ValueError, AttributeError):
            return float("inf")
        return max(0.0, time.time() - then)

    @property
    def downloaded(self) -> int:
        return sum(1 for f in self.files if f.ok)

    @property
    def converted(self) -> int:
        return sum(1 for f in self.files if f.converted)

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "count": len(self.files),
            "downloaded": self.downloaded,
            "converted": self.converted,
            "files": [f.as_dict() for f in self.files],
            "md_path": self.md_path,
            "chars": self.chars,
            "article_url": self.article_url,
            "sources": self.sources,
            "errors": self.notes[:6],
            "cached": self.cached,
            "seconds": round(self.seconds, 1),
        }

    def summary(self) -> str:
        """One line for a tool header — never the text itself."""
        if self.status == "disabled":
            return "supplementary: disabled"
        if self.status == "unreachable":
            return "supplementary: publisher page unreachable"
        if not self.files:
            return "supplementary: none found"
        bits = f"{self.downloaded} file(s)"
        if self.converted:
            bits += f", {self.converted} converted"
        if self.md_path:
            bits += f" → {self.md_path}"
        return f"supplementary: {self.status} ({bits})"


# ══════════════════════════════════════════════════════════════════════
# Reading links out of a publisher page
# ══════════════════════════════════════════════════════════════════════


class _Anchors(HTMLParser):
    """Collect ``(href, text, inside_supplement_container)`` for every anchor.

    ``HTMLParser`` rather than a regex because the anchor's *text* is half the
    evidence ("Supplementary Information" as a label is stronger than a URL),
    and because nesting has to be tracked to know whether a link sits inside a
    ``<div class="supplementary-material">``.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str, bool]] = []
        self._stack: list[tuple[str, bool]] = []
        self._depth = 0
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        values = dict(attrs)
        blob = " ".join(
            str(values.get(key) or "")
            for key in ("id", "class", "data-test", "rel", "aria-label")
        )
        qualifies = bool(_CONTAINER.search(blob))
        self._stack.append((tag, qualifies))
        if qualifies:
            self._depth += 1
        if tag == "a":
            href = values.get("href")
            if href:
                self._href = str(href)
                self._text = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href is not None:
            text = " ".join("".join(self._text).split())
            self.links.append((self._href, text, self._depth > 0))
            self._href = None
            self._text = []
        while self._stack:
            name, qualifies = self._stack.pop()
            if qualifies:
                self._depth = max(0, self._depth - 1)
            if name == tag:
                break

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)


def _collect_links(html: str) -> list[tuple[str, str, bool]]:
    parser = _Anchors()
    try:
        parser.feed(html)
        parser.close()
    except Exception as exc:  # noqa: BLE001 — a malformed page must not raise
        logger.debug("anchor parse stopped early: %s", exc)
    return parser.links


def _normalise_url(href: str, base: str) -> str:
    """Absolute, fragment-free, tracking-parameter-free URL (or "")."""
    href = (href or "").strip()
    if not href or href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
        return ""
    url = urljoin(base, href)
    parts = urlparse(url)
    if parts.scheme not in ("http", "https"):
        return ""
    query = "&".join(
        piece
        for piece in parts.query.split("&")
        if piece and not piece.lower().startswith(("utm_", "ref=", "src="))
    )
    return parts._replace(fragment="", query=query).geturl()


def _url_suffix(url: str) -> str:
    """The file type a URL names, looking in the query when the path has none.

    Wiley spells its supplement links ``/action/downloadSupplement?doi=…&file=…pdf``
    — the path is an endpoint, the filename is a parameter. Without the query
    fallback those links score zero and every Wiley SI is silently missed.
    """
    parts = urlparse(url)
    suffix = Path(parts.path).suffix.lower()
    if suffix:
        return suffix
    for _key, value in parse_qsl(parts.query):
        candidate = Path(value).suffix.lower()
        if candidate in _STORABLE:
            return candidate
    return ""


def _is_main_pdf(url: str, page_url: str) -> bool:
    path = urlparse(url).path
    if _SUPP_PATH.search(path):
        return False  # a supplement endpoint is never the article, `/pdf/` or not
    if _MAIN_PDF_PATH.search(path):
        return True
    page_path = urlparse(page_url).path.rstrip("/")
    return bool(page_path) and path.rstrip("/") == page_path + ".pdf"


def _labels(url: str, text: str) -> tuple[str, str]:
    """(label, slug source) for a link: its text, else its filename."""
    label = " ".join((text or "").split())
    # "Supplementary Information (download PDF )" / "SI (1.2 MB)" — the
    # parenthetical is UI noise, the part before it is the name.
    label = re.sub(r"(?i)\s*\([^)]*(?:download|pdf|[km]b|file)[^)]*\)", "", label)
    label = re.sub(r"(?i)^(download|view|open)\b[\s:]*", "", label).strip(" .-–—:;,|")
    stem = unquote(Path(urlparse(url).path).stem)
    stem = re.sub(r"[_+]+", " ", stem).strip()
    # ACS labels its SI link with the first thing inside the file ("Figure S1"),
    # which reads as if the file were one figure; Science labels it "Download".
    # Both are named for what the file is instead.
    raw_stem = Path(urlparse(url).path).stem
    numbered = re.search(r"(?i)_si_(\d+)$", raw_stem)
    if numbered:
        label = f"Supporting Information {int(numbered.group(1))}"
    elif re.search(r"(?i)_sm$", raw_stem) and not label:
        label = "Supplementary Materials"
    elif re.match(r"(?i)^(fig(ure)?|table|scheme|movie|video)s?\s*s?\d", label):
        label = "Supporting Information" if not stem else stem
    return (label or stem), (label or stem)


def _score_link(url: str, text: str, in_container: bool) -> tuple[int, bool]:
    """How strongly this anchor looks like the paper's supplementary material."""
    suffix = _url_suffix(url)
    strong_path = bool(_SUPP_PATH.search(urlparse(url).path))
    if suffix not in _STORABLE and not strong_path:
        # A generic anchor without an extension is a page, not a file. The
        # exception is a path that only ever serves supplements (ACS), where
        # the bytes will name themselves at download time.
        return 0, False
    if _BLOCKED.search(f"{text} {url}"):
        return 0, False

    base = (
        3 if suffix in _DOC_EXTS
        else 2 if suffix in _SHEET_EXTS or suffix in _ARCHIVE_EXTS or suffix in _TEXT_EXTS
        else 2 if strong_path
        else 1
    )
    text_cue = bool(_SUPP_TEXT.search(text or ""))
    href_cue = bool(_HREF_CUE.search(url))
    score = base + (3 if text_cue else 0) + (2 if href_cue else 0) + (1 if in_container else 0)
    return score, (text_cue or href_cue or in_container or strong_path)


def _dedupe(links: list[SuppLink]) -> list[SuppLink]:
    seen: set[str] = set()
    out: list[SuppLink] = []
    for link in sorted(links, key=lambda item: -item.score):
        if link.url in seen:
            continue
        seen.add(link.url)
        out.append(link)
    return out


def links_from_html(html: str, base_url: str) -> list[SuppLink]:
    """Supplementary links on an article page, best evidence first."""
    found: list[SuppLink] = []
    for href, text, in_container in _collect_links(html):
        url = _normalise_url(href, base_url)
        if not url or _is_main_pdf(url, base_url):
            continue
        score, cue = _score_link(url, text, in_container)
        if score < 4 or not cue:
            continue
        label, _ = _labels(url, text)
        found.append(SuppLink(url=url, label=label, score=score))
    return _dedupe(found)


# The block ends at an explicit comment marker; the `</div>` form is the
# fallback for older templates, and is only safe because these blocks are flat.
_ANC_BLOCK = re.compile(r'<div class="ancillary">(.*?)<!--\s*end ancillary', re.S)
_ANC_BLOCK_FALLBACK = re.compile(r'<div class="ancillary">(.*?)</div>', re.S)
_ANC_HREF = re.compile(r'href="(/src/[^"]+/anc/[^"]+?)"', re.S)


def links_from_arxiv(html: str, arxiv_id: str) -> list[SuppLink]:
    """arXiv's "Ancillary files" block.

    These are not per-publisher links but files attached to the e-print, and
    they frequently have **no extension at all** (``deltaQ``, ``gamQ``) — so
    this extractor accepts what the generic one must reject.  ``/src/<id>/anc``
    without a trailing filename is the "details" link, not a file.
    """
    block = _ANC_BLOCK.search(html) or _ANC_BLOCK_FALLBACK.search(html)
    if not block:
        return []
    found: list[SuppLink] = []
    for href in _ANC_HREF.findall(block.group(1)):
        if href.rstrip("/").endswith("/anc"):
            continue
        url = _normalise_url(href, "https://arxiv.org")
        if not url:
            continue
        name = unquote(href.rsplit("/", 1)[-1])
        suffix = Path(name).suffix.lower()
        # `.zip`/`.pdf`/text are worth having; a bare Mathematica file is still
        # stored (it is the paper's own ancillary data), just not converted.
        found.append(
            SuppLink(
                url=url,
                label=f"arXiv ancillary: {name}",
                source="arxiv-ancillary",
                score=5 if suffix in _STORABLE else 3,
            )
        )
    logger.debug("arxiv %s: %d ancillary file(s)", arxiv_id, len(found))
    return found


# ══════════════════════════════════════════════════════════════════════
# Fetching the page(s) that list them
# ══════════════════════════════════════════════════════════════════════


def _looks_like_challenge(html: str) -> bool:
    head = html[:4000].lower()
    return (
        ("just a moment" in head and "challenge" in head)
        or "enable javascript and cookies to continue" in head
        or "<title>access denied" in head
    )


async def _get_html(url: str, *, fresh: bool = False) -> tuple[str | None, str]:
    """Plain-GET an HTML page. Returns (html, error).

    ``fresh`` (used by ``force``) asks every cache in the path to revalidate.
    Without it a re-run can be answered from an intermediary's copy of the page
    that produced the bad verdict in the first place — which is why deleting an
    index and calling again used to reproduce the same empty result.
    """
    headers = {
        "User-Agent": httpclient.BROWSER_UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "no-cache, no-store, max-age=0" if fresh else "no-cache",
        "Pragma": "no-cache",
    }
    if fresh:
        headers["Cache-Control"] = "no-cache, no-store, max-age=0"
    result = await httpclient.fetch(
        url, headers=headers, attempts=1, timeout=min(settings.http_timeout, 30.0)
    )
    if not result.ok:
        return None, result.error or f"HTTP {result.status}"
    ctype = (result.content_type or "").lower()
    if "html" not in ctype and "xml" not in ctype:
        return None, f"not HTML (content-type={ctype or 'unknown'})"
    html = result.content.decode("utf-8", errors="replace")
    if _looks_like_challenge(html):
        return None, "Cloudflare challenge"
    return html, ""


@dataclass
class _BrowserPage:
    """What one browser session returned: HTML variants and/or a file body."""

    docs: list[str] = field(default_factory=list)
    body: bytes = b""
    base: str = ""


async def _browser_html(url: str) -> tuple[_BrowserPage | None, str]:
    """Render the page in the real browser, for Cloudflare-fronted publishers.

    APS, Wiley, Science and ScienceDirect answer a plain GET with 403; the same
    page in Camoufox carries the supplement links.  The cost (~20–60 s and the
    global browser lock) is why this only runs when HTTP found nothing *and*
    was refused.
    """
    if not (settings.supp_browser and settings.camoufox_enabled):
        return None, "browser discovery disabled"
    if importlib.util.find_spec("camoufox") is None:
        return None, "camoufox not installed"
    try:
        from .resolvers import camoufox
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"
    try:
        page = await camoufox.fetch_page(url)
    except Exception as exc:  # noqa: BLE001 — a browser failure is not a paper failure
        return None, f"{type(exc).__name__}: {exc}"[:200]
    if page is None:
        return None, "browser returned no content"
    # `page.url` is where doi.org actually landed (science.org, wiley.com, …):
    # relative links in the page resolve against THAT, not against doi.org.
    result = _BrowserPage(base=page.url or url)
    if page.body[:4] == b"%PDF":
        result.body = page.body
        return result, ""
    docs = [doc for doc in (page.htmls or [page.html]) if doc]
    result.docs = [doc for doc in docs if not _looks_like_challenge(doc)]
    if not result.docs:
        return None, "browser returned no usable HTML"
    return result, ""


_MMC = re.compile(r"-mmc\d+\.[A-Za-z0-9]+$", re.I)
_ELSEVIER_CDN = "https://ars.els-cdn.com/content/image/{eid}"


def _local(tag: str) -> str:
    """Element tag without its namespace (`{ns}attachment` → `attachment`)."""
    return tag.rsplit("}", 1)[-1]


def _child_text(element, name: str) -> str:
    for child in element:
        if _local(child.tag) == name:
            return " ".join((child.text or "").split())
    return ""


def elsevier_links_from_xml(xml: str) -> list[SuppLink] | None:
    """Supplementary files named in an Elsevier Article Retrieval response.

    The API returns the article twice (compact and extended views of the
    appendix), each listing the same ``<ce:e-component>`` blocks, and the
    attachment metadata block names the actual files: ``attachment-eid`` is
    ``1-s2.0-<PII>-mmc1.pdf``, which is exactly the last path segment of
    ``https://ars.els-cdn.com/content/image/…``. Nothing has to be guessed and
    nothing has to be rendered — this is the route the ScienceDirect page itself
    uses, minus Cloudflare.

    Captions are joined in by the component's ``locator`` (``mmc1``), because
    "MMC 1: this file contains detailed data about DFT…" is a far better name
    for a reader than ``mmc1.pdf``.

    Returns ``[]`` when the response parsed and names no supplementary file (a
    real answer), and ``None`` when the response could not be used at all.
    """
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None

    captions: dict[str, str] = {}
    for element in root.iter():
        if _local(element.tag) != "e-component":
            continue
        locator = ""
        for child in element.iter():
            if _local(child.tag) == "link":
                locator = (
                    child.get("{http://www.w3.org/1999/xlink}locator")
                    or child.get("locator")
                    or ""
                )
                break
        if not locator:
            continue
        label = _child_text(element, "label")
        caption = ""
        for child in element.iter():
            if _local(child.tag) == "simple-para":
                caption = " ".join((child.text or "").split())
                break
        if not (label or caption):
            # Some components carry only a short alt-text ("Image, application 1").
            for child in element.iter():
                if _local(child.tag) == "alt-text":
                    caption = " ".join((child.text or "").split())
                    break
        if label or caption:
            captions[locator] = f"{label}: {caption}" if label and caption else (label or caption)

    found: list[SuppLink] = []
    seen: set[str] = set()
    for element in root.iter():
        if _local(element.tag) != "attachment":
            continue
        eid = _child_text(element, "attachment-eid")
        if not _MMC.search(eid) or eid in seen:
            continue
        seen.add(eid)
        basename = _child_text(element, "file-basename") or eid.rsplit("-mmc", 1)[-1].split(".")[0]
        name = captions.get(basename) or basename or eid
        found.append(
            SuppLink(
                url=_ELSEVIER_CDN.format(eid=eid),
                label=name[:160],
                source="elsevier-api",
                score=10,
            )
        )
    return found


async def _elsevier_links(doi: str) -> list[SuppLink] | None:
    """Ask the Elsevier API for the paper's supplementary files.

    One request, no browser: the same key that fetches the PDF returns the full
    text XML, and that XML carries the appendix as ``<ce:e-component>`` plus the
    attachment list that names each file. `ars.els-cdn.com` serves them to a
    plain client, which is the one thing ScienceDirect proper never does.
    """
    if not settings.elsevier_api_key or not doi.startswith("10.1016/"):
        return None
    url = f"https://api.elsevier.com/content/article/doi/{doi}"
    result = await httpclient.fetch(
        url,
        headers={"X-ELS-APIKey": settings.elsevier_api_key, "Accept": "text/xml"},
        attempts=1,
        timeout=min(settings.http_timeout, 60.0),
    )
    if not result.ok:
        # 401/403 = the key has no entitlement for this article; that is not an
        # answer about the paper's supplement, so the caller must keep looking.
        logger.info("Elsevier API for %s: %s", doi, result.error or result.status)
        return None
    return elsevier_links_from_xml(result.content.decode("utf-8", errors="replace"))


def _publisher(doi: str) -> str | None:
    """The resolver's own publisher name for a DOI (None when unknown)."""
    try:
        from .resolvers.camoufox import detect_publisher

        return detect_publisher(doi)
    except Exception:  # noqa: BLE001
        return None


async def _aps_links(doi: str) -> list[SuppLink] | None:
    """APS supplemental files — the JSON section endpoint, via the browser.

    Returns ``None`` when APS could not be asked, and ``[]`` when it answered
    "this paper has no supplemental material".  The distinction matters because
    only the second one may be cached as a final answer.

    This is not an HTML scrape: APS renders an empty
    ``<div id="supplemental-content" data-loaded="no">`` and its own JS fills it
    from ``/<journal>/supplemental/<doi>`` — an endpoint that answers the file
    list only to ``Accept: application/json`` (with the default Accept it serves
    the degraded article page).  The files themselves need the same Cloudflare
    clearance, so they are fetched in the same session and carried back as bytes.
    """
    if not (settings.supp_browser and settings.camoufox_enabled):
        return None
    if importlib.util.find_spec("camoufox") is None:
        return None
    try:
        from .resolvers import camoufox

        files = await camoufox.fetch_aps_supplement(
            doi,
            max_files=settings.supp_max_files,
            max_bytes=settings.supp_total_bytes,
        )
    except Exception as exc:  # noqa: BLE001 — a browser failure is not a paper failure
        logger.info("APS supplemental lookup failed for %s: %s", doi, exc)
        return None
    if files is None:
        return None
    return [
        SuppLink(
            url=item["url"],
            label=item["label"],
            source="aps-supplemental",
            score=9,
            data=item["data"],
        )
        for item in files
    ]


_HUB_LIMIT = 2


def template_links(doi: str) -> list[SuppLink]:
    """The publisher's known SI URL, for pages that never render for us.

    Science's supplement path is derivable: `/doi/suppl/<doi>/suppl_file/
    <doi-suffix>_sm.pdf` (verified against the section science.org renders when
    it does render: `science.adh1506_sm.pdf`). Its article page is 403 to a
    plain client and a consent stub in the browser, so this is the only lever
    left — and the browser fetch behind it can tell a 404 from a challenge.
    """
    if doi.startswith("10.1126/"):
        slug = doi.split("/", 1)[-1]
        return [
            SuppLink(
                url=f"https://www.science.org/doi/suppl/{doi}/suppl_file/{slug}_sm.pdf",
                label="Supplementary Materials",
                source="template",
                score=8,
            )
        ]
    return []


def skipped_summary(html: str, base_url: str) -> dict[str, int]:
    """Supplement-looking files that were deliberately NOT taken, by label.

    A ``status: none`` with an empty ``notes`` is the worst possible answer: the
    reader cannot tell "this paper has no appendix" from "we never opened the
    page". On Nature the distinction is concrete — a paper may list thirteen
    ``Source Data`` spreadsheets and a ``Peer Review File`` and no
    Supplementary Information at all, and saying so costs one line.
    """
    counts: dict[str, int] = {}
    for href, text, _container in _collect_links(html):
        url = _normalise_url(href, base_url)
        if not url or _url_suffix(url) not in _STORABLE:
            continue
        label = _labels(url, text)[0]
        blob = f"{label} {url}"
        if not _BLOCKED.search(blob):
            continue
        if not _SUPP_TEXT.search(label) and not _BLOCKED.search(label):
            continue
        # Classify by the reason, not by the verbose label.
        key = "Peer Review File" if re.search(r"(?i)peer[-_ ]?review", blob) else \
              "Source Data" if re.search(r"(?i)source[-_ ]?data", blob) else \
              "figure slide" if re.search(r"(?i)powerpoint|slides?\s+for\s+fig", blob) else \
              "video" if re.search(r"(?i)video|movie", blob) else "other"
        counts[key] = counts.get(key, 0) + 1
    return counts


def hub_links(html: str, base_url: str) -> list[str]:
    """Links to a *page* that lists the supplement, rather than to a file.

    IOP is the measured case: the article page carries
    ``<a id="supplDataLink" href="/article/10.1088/…/data">Supplementary
    data</a>`` — a page, not a PDF, so the file-oriented scorer rejects it and
    the paper looked like it had no supplement at all. One same-host hop is
    enough to reach the file list; more than one is a crawl.
    """
    out: list[str] = []
    host = urlparse(base_url).netloc
    for href, text, _container in _collect_links(html):
        url = _normalise_url(href, base_url)
        if not url or _is_main_pdf(url, base_url):
            continue
        if _url_suffix(url) in _STORABLE or _SUPP_PATH.search(urlparse(url).path):
            continue  # a file: the ordinary scorer already had its chance
        if urlparse(url).netloc != host:
            continue
        if _BLOCKED.search(f"{text} {url}"):
            continue
        if not _SUPP_TEXT.search(text or ""):
            continue
        out.append(url)
    return list(dict.fromkeys(out))[:_HUB_LIMIT]


def _article_urls(doi: str) -> list[str]:
    """Where the paper's own page lives, best guess first, then doi.org."""
    urls: list[str] = []
    try:
        # Imported here: camoufox pulls in playwright-adjacent imports that are
        # not needed to *read* an index from disk.
        from .resolvers.camoufox import build_urls, detect_publisher

        publisher = detect_publisher(doi)
        if publisher:
            article, _ = build_urls(doi, publisher)
            if article:
                urls.append(article)
    except Exception as exc:  # noqa: BLE001
        logger.debug("publisher table unavailable: %s", exc)
    urls.append(f"https://doi.org/{doi}")
    return list(dict.fromkeys(urls))


@dataclass
class Discovery:
    links: list[SuppLink] = field(default_factory=list)
    article_url: str = ""
    sources: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    page_read: bool = False
    # "We read the page and it lists nothing" versus "we never got the page".
    # Only the first may be stored as a final answer: a browser render can come
    # back as a 6 KB consent stub (measured on science.org), and caching THAT as
    # "this paper has no supplement" would freeze a wrong answer forever.
    confident: bool = False


async def discover(doi: str, *, force: bool = False) -> Discovery:
    """Every supplementary link we can find for a DOI, from every route."""
    found = Discovery()
    seen: set[str] = set()

    def absorb(links: list[SuppLink], source: str, article_url: str = "") -> None:
        fresh = [link for link in links if link.url not in seen]
        for link in fresh:
            seen.add(link.url)
            link.source = source or link.source
            found.links.append(link)
        if fresh and source not in found.sources:
            found.sources.append(source)
        if fresh and article_url and not found.article_url:
            found.article_url = article_url

    # 1. arXiv ancillary files. Cheap, free, and the only route that works
    #    when the publisher's page is paywalled — which is the common case.
    arxiv_id = ""
    try:
        from .resolvers.arxiv import extract_arxiv_id

        arxiv_id = extract_arxiv_id(doi) or ""
    except Exception:  # noqa: BLE001
        arxiv_id = ""
    if arxiv_id:
        html, err = await _get_html(f"https://arxiv.org/abs/{arxiv_id}")
        if html:
            found.page_read = True
            absorb(links_from_arxiv(html, arxiv_id), "arxiv-ancillary")
        else:
            found.notes.append(f"arxiv abs: {err}")

    # 2. APS answers questions about its supplement through a section endpoint
    #    rather than through its HTML (see `_aps_links`), so it is asked first:
    #    its article page is Cloudflare-blocked to plain HTTP anyway, and a
    #    definitive 404 ("no supplement") saves the browser a second session.
    publisher = _publisher(doi)
    answered = False
    if publisher == "elsevier":
        # The Article Retrieval API is the only route that reaches a
        # ScienceDirect supplement without a browser: one request returns the
        # appendix and the filenames, and the CDN serves them to a plain client.
        els = await _elsevier_links(doi)
        if els is not None:
            answered = True
            found.page_read = True
            found.confident = True
            found.article_url = found.article_url or f"https://doi.org/{doi}"
            absorb(els, "elsevier-api", found.article_url)
            if not els:
                found.notes.append(
                    "Elsevier API answered: this paper names no supplementary files"
                )
    if publisher == "aps":
        aps = await _aps_links(doi)
        if aps is not None:
            answered = True
            found.page_read = True
            found.confident = True
            found.article_url = found.article_url or f"https://doi.org/{doi}"
            absorb(aps, "aps-supplemental", found.article_url)
            if not aps:
                found.notes.append(
                    "APS answered: this paper has no supplemental material"
                )

    # 3. The publisher's article page — which is not the same thing as "any
    #    200 response". A Cloudflare/consent shell also answers 200 and carries
    #    the right <title>; before this check it satisfied "we read the page",
    #    produced no links, and the paper was filed as having no supplement.
    urls = _article_urls(doi)
    for url in ([] if answered else urls):
        html, err = await _get_html(url, fresh=force)
        if not html:
            found.notes.append(f"{url[:80]}: {err}")
            continue

        if _looks_like_challenge(html) or len(html) < 5000:
            # 200, but not the article: a challenge, a consent wall or a stub.
            # Treat it exactly like a refusal so the browser gets its turn —
            # and keep trying the remaining URLs rather than giving up.
            found.notes.append(
                f"{url[:80]}: not the article page ({len(html)} bytes, "
                "challenge/consent shell)"
            )
            continue

        found.page_read = True
        found.confident = len(html) > 20000
        found.article_url = found.article_url or url
        absorb(links_from_html(html, url), "landing-page", url)
        if found.links:
            break
        skipped = skipped_summary(html, url)
        if skipped:
            detail = ", ".join(f"{name} ×{count}" for name, count in sorted(skipped.items()))
            found.notes.append(
                f"article page read ({len(html) // 1024} KB); it lists only {detail} "
                "-- deliberately not taken as the appendix"
            )

        # No file on the page: some publishers put the files one hop away,
        # behind a "Supplementary data" page (IOP) rather than inline.
        for hub in hub_links(html, url):
            hub_html, hub_err = await _get_html(hub, fresh=force)
            if not hub_html:
                found.notes.append(f"{hub[:80]}: {hub_err}")
                continue
            absorb(links_from_html(hub_html, hub), "landing-page-hub", hub)
            if found.links:
                break
        if found.links:
            break
        if found.confident:
            # A well-formed article page with nothing on it IS the answer. Only
            # a weak page is worth re-trying through the next URL (doi.org,
            # which redirects to the same publisher).
            break
        continue

    # 4. Browser fallback. Reached when no trustworthy article page could be
    #    read at all — the exact case the first version missed: `_get_html`
    #    answers a 200 consent stub without error, so "we read the page" was
    #    true of a document that was not the article, and the browser was
    #    skipped.
    if (
        not found.links
        and settings.supp_enabled
        and not answered
        and not (found.page_read and found.confident)
    ):
        # `doi.org` rather than the publisher table's article URL: the table
        # exists to reach a PDF, and for Science it names the *reader* view
        # (`/doi/reader/…`), which renders without the supplementary section.
        # The DOI's own landing page is the article page for every publisher.
        target = f"https://doi.org/{doi}"
        page, err = await _browser_html(target)
        if page is not None and page.body:
            found.page_read = True
            found.confident = True
            found.article_url = found.article_url or page.base
            found.links.append(
                SuppLink(
                    url=page.base or target,
                    label="Supplementary Material",
                    source="browser-direct",
                    score=9,
                    data=page.body,
                )
            )
            found.sources.append("browser-direct")
        elif page is not None and page.docs:
            found.page_read = True
            # NOT confident, deliberately. A browser render is what we do when
            # the plain page could not be read, and publishers hide the SI block
            # from a session without entitlement (AIP is the measured case).
            # Absence of evidence here is not evidence of absence, so this
            # yields `unresolved` — retried — rather than a frozen "none".
            found.article_url = found.article_url or page.base
            before = len(found.links)
            # Both variants: the rendered DOM and the HTML the server sent.
            for doc in page.docs:
                absorb(links_from_html(doc, page.base), "landing-page-browser", page.base)
                if not found.links:
                    for hub in hub_links(doc, page.base):
                        hub_html, hub_err = await _get_html(hub, fresh=force)
                        if hub_html:
                            absorb(links_from_html(hub_html, hub), "landing-page-hub", hub)
                            if found.links:
                                break
            if len(found.links) == before:
                found.notes.append(
                    "rendered the article page in the browser: neither the DOM "
                    "nor the server HTML lists supplementary links — which for "
                    "a login-gated publisher does not prove there is none"
                )
        else:
            found.notes.append(f"browser: {err}")

    # 5. Last resort: the publisher's known SI URL, which needs no page at all.
    if not found.links and settings.supp_enabled and not answered:
        templates = template_links(doi)
        if templates:
            found.notes.append(
                "no readable page; trying the publisher's known supplement URL"
            )
            for link in templates:
                found.links.append(link)
            found.sources.append("template")

    if found.links:
        found.links.sort(key=lambda link: -link.score)
        found.links = found.links[: settings.supp_max_files]
    logger.info(
        "supplement discovery for %s: %d link(s) from %s",
        doi,
        len(found.links),
        ", ".join(found.sources) or "nothing",
    )
    return found


# ══════════════════════════════════════════════════════════════════════
# Download → disk → Markdown
# ══════════════════════════════════════════════════════════════════════


def _claimed_type_ok(data: bytes, url: str) -> bool:
    """Is this body the file the URL promised?

    A Cloudflare challenge arrives as a 200 with ~600 KB of JavaScript, which is
    neither HTML nor a PDF — it was stored as a Science supplement and sent to
    MinerU, which answered "parsing failed". The URL's extension is the only
    claim that can be tested cheaply, and testing it is what turns the silent
    wrong answer into a miss the caller can retry.
    """
    suffix = _url_suffix(url)
    if suffix == ".pdf":
        return data[:4] == b"%PDF"
    if suffix in (".zip", ".docx", ".xlsx", ".pptx", ".doc", ".xls", ".ppt"):
        return data[:2] == b"PK"
    return not _is_html_document(data)


def _is_html_document(data: bytes) -> bool:
    head = data[:400].lstrip().lower()
    return head.startswith((b"<!doctype", b"<html", b"<?xml")) or b"<html" in head


async def _browser_files(urls: list[str], referer: str) -> dict[str, bytes]:
    """Fetch documents in one browser session (Cloudflare + entitlement)."""
    if not urls or not (settings.supp_browser and settings.camoufox_enabled):
        return {}
    if importlib.util.find_spec("camoufox") is None:
        return {}
    try:
        from .resolvers import camoufox

        return await camoufox.fetch_files(
            urls, referer=referer, max_bytes=settings.supp_total_bytes
        )
    except Exception as exc:  # noqa: BLE001 — a browser failure is not a paper failure
        logger.info("browser file fetch failed for %d url(s): %s", len(urls), exc)
        return {}


async def _download(link: SuppLink, referer: str) -> tuple[bytes | None, str, str]:
    """GET one supplementary file. Returns (bytes, content_type, error)."""
    if link.data:
        return link.data, "application/pdf", ""
    headers = {"User-Agent": httpclient.BROWSER_UA, "Accept": "*/*"}
    if referer:
        headers["Referer"] = referer
    result = await httpclient.fetch(link.url, headers=headers, attempts=2)
    if not result.ok:
        return None, "", result.error or f"HTTP {result.status}"
    data = result.content
    if len(data) < 200:
        return None, "", f"too small ({len(data)} bytes)"
    if not _claimed_type_ok(data, link.url):
        # Most often a Cloudflare interstitial that answered 200.
        return None, "", "served a challenge page instead of the file"
    ctype = (result.content_type or "").lower()
    if data[:4] != b"%PDF" and _is_html_document(data):
        # A login wall or a consent interstitial, not a file.  The content type
        # alone is NOT evidence: arXiv serves an ancillary plain-text file as
        # `text/html` (measured 2026-12-06), so the bytes decide.
        return None, "", "served an HTML page instead of a file"
    return data, ctype, ""


def _suffix_for(url: str, content_type: str, data: bytes) -> str:
    """A filename extension for a downloaded supplement.

    The URL is trusted when it names a storable type; otherwise the bytes
    decide (an arXiv ancillary file has *no* extension, and calling it `.bin`
    would hide that it is a readable script).
    """
    suffix = _url_suffix(url)
    if suffix in _STORABLE:
        return suffix
    if data[:4] == b"%PDF":
        return ".pdf"
    if data[:2] == b"PK":
        return ".zip"
    if data[4:8] == b"ftyp":
        return ".mp4"  # an extension-less "Supplementary Video" used to land as .bin
    ctype = (content_type or "").split(";")[0].strip().lower()
    if ctype in _CT_SUFFIX:
        return _CT_SUFFIX[ctype]
    if ctype in ("application/json", "application/ld+json"):
        return ".json"
    if ctype in ("application/xml", "text/xml"):
        return ".xml"
    if ctype.startswith("text/"):
        return ".txt"
    sample = data[:2048]
    if sample and all(byte in b"\t\n\r" or 32 <= byte < 127 or byte > 127 for byte in sample):
        return ".txt"
    return ".bin"


def _filename(index: int, label: str, url: str, suffix: str) -> str:
    # A caption can be a whole paragraph ("MMC 1: this file contains detailed
    # data about DFT…"). The part before the colon names the file; the rest is
    # the description, and it stays in the index and the combined Markdown.
    short = label.split(":")[0] if ":" in label else label
    slug = re.sub(r"[^A-Za-z0-9]+", "_", short).strip("_")[:40]
    if not slug:
        slug = Path(urlparse(url).path).stem or "supplement"
        slug = re.sub(r"[^A-Za-z0-9]+", "_", slug).strip("_")[:60] or "supplement"
    return f"{index:02d}_{slug}{suffix}"


async def _convert(path: Path, directory: Path, deadline: float) -> tuple[str, int, str]:
    """MinerU-convert one supplementary file. Returns (md_path, chars, error)."""
    remaining = deadline - time.monotonic()
    if remaining <= 10:
        return "", 0, "budget exhausted before conversion"
    stem = path.stem
    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(
                mineru.convert_document,
                str(path),
                out_dir=directory,
                name=stem,
                lang=settings.mineru_language,
            ),
            timeout=max(30.0, min(settings.convert_budget, remaining)),
        )
    except TimeoutError:
        return "", 0, "conversion exceeded its time budget"
    except mineru.MineruError as exc:
        return "", 0, str(exc)[:300]
    except Exception as exc:  # noqa: BLE001
        return "", 0, f"{type(exc).__name__}: {exc}"[:300]

    text = clean_markdown(result.text)
    md_path = directory / f"{stem}.md"
    try:
        md_path.write_text(text, encoding="utf-8")
    except OSError as exc:
        return "", 0, f"could not write markdown: {exc}"
    return str(md_path), len(text), ""


def _write_combined(
    directory: Path, result: SuppResult
) -> None:
    """One Markdown file holding every converted supplement, in order.

    This is what a reader actually opens: one path, so the appendix is not a
    directory listing the caller has to loop over.
    """
    parts = [
        f"# Supplementary material — {result.title or result.doi}",
        "",
        f"<!-- academic-mcp: doi={result.doi} key={result.key} "
        f"files={len(result.files)} converted={result.converted} -->",
        "",
    ]
    body: list[str] = []
    for item in result.files:
        if not item.md_path or not Path(item.md_path).is_file():
            continue
        try:
            text = Path(item.md_path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        body.extend([f"## {item.name}", ""])
        if item.url:
            body.extend([f"*Source: {item.url}*", ""])
        body.extend([text.strip(), "", "---", ""])

    if not body:
        body = ["*No supplementary file could be converted.*", ""]
        for item in result.files:
            reason = item.convert_error or item.error or "not convertible"
            body.append(f"- **{item.name}** — {reason}")
        body.append("")

    path = directory / "supplementary.md"
    text = "\n".join(parts + body).strip() + "\n"
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        result.notes.append(f"could not write {path.name}: {exc}")
        return
    result.md_path = str(path)
    result.chars = len(text)


# ══════════════════════════════════════════════════════════════════════
# The index: state that survives an interrupted run
# ══════════════════════════════════════════════════════════════════════


def _save(result: SuppResult) -> None:
    payload = {
        "version": 1,
        "key": result.key,
        "doi": result.doi,
        "title": result.title,
        "status": result.status,
        "article_url": result.article_url,
        "sources": result.sources,
        "notes": result.notes[:12],
        "md_path": result.md_path,
        "chars": result.chars,
        "fetched_at": result.fetched_at or time.strftime("%Y-%m-%d %H:%M:%S"),
        "files": [
            {
                "name": f.name,
                "kind": f.kind,
                "url": f.url,
                "source": f.source,
                "path": f.path,
                "md_path": f.md_path,
                "bytes": f.size,
                "chars": f.chars,
                "ok": f.ok,
                "converted": f.converted,
                "error": f.error,
                "convert_error": f.convert_error,
                "convert_attempts": f.convert_attempts,
            }
            for f in result.files
        ],
    }
    try:
        storage.write_supp_index(result.key, payload)
    except OSError as exc:
        logger.warning("could not write supplement index for %s: %s", result.key, exc)


def _from_index(key: str, data: dict) -> SuppResult | None:
    """Rebuild a result from the index, or None when the files are gone."""
    files: list[SuppFile] = []
    for raw in data.get("files") or []:
        if not isinstance(raw, dict):
            continue
        item = SuppFile(
            name=str(raw.get("name") or ""),
            kind=str(raw.get("kind") or "other"),
            url=str(raw.get("url") or ""),
            source=str(raw.get("source") or ""),
            path=str(raw.get("path") or ""),
            md_path=str(raw.get("md_path") or ""),
            size=int(raw.get("bytes") or 0),
            chars=int(raw.get("chars") or 0),
            ok=bool(raw.get("ok")),
            converted=bool(raw.get("converted")),
            error=str(raw.get("error") or ""),
            convert_error=str(raw.get("convert_error") or ""),
            convert_attempts=int(raw.get("convert_attempts") or 0),
        )
        if item.ok and item.path and not Path(item.path).is_file():
            # The file was deleted behind our back: the index no longer
            # describes the disk, so the paper is re-examined.
            logger.info("supplement file missing, re-fetching %s", item.path)
            return None
        if item.converted and (not item.md_path or not Path(item.md_path).is_file()):
            # Same rule for the conversion: a pruned markdown must be rebuilt,
            # not reported as converted-but-empty.
            item.converted, item.md_path, item.chars = False, "", 0
        files.append(item)

    md_path = str(data.get("md_path") or "")
    if md_path and not Path(md_path).is_file():
        md_path = ""
    return SuppResult(
        status=str(data.get("status") or "none"),
        key=key,
        doi=str(data.get("doi") or ""),
        title=str(data.get("title") or ""),
        files=files,
        md_path=md_path,
        chars=int(data.get("chars") or 0),
        article_url=str(data.get("article_url") or ""),
        sources=[str(item) for item in (data.get("sources") or [])],
        notes=[str(item) for item in (data.get("notes") or [])],
        cached=True,
        fetched_at=str(data.get("fetched_at") or ""),
    )


def _load(key: str) -> SuppResult | None:
    data = storage.read_supp_index(key)
    if not data:
        return None
    return _from_index(key, data)


# How long an "unresolved" verdict is trusted before another attempt is made.
# It is NOT a final answer (that would re-freeze the bug this exists to fix):
# it only stops a paper read in a loop from opening a browser session every
# time. `force` ignores it.
UNRESOLVED_RETRY_SECONDS = 2 * 3600


def _needs_retry(result: SuppResult) -> bool:
    """True when the cached run found links but downloaded none of them.

    A publisher that answered 403 today may answer tomorrow, and a "partial"
    entry with zero bytes on disk is a failed attempt, not a final answer.
    Keeping it would freeze the miss into the cache — which is exactly how a
    supplement silently stays missing forever.
    """
    return result.status == "partial" and result.downloaded == 0


def _satisfied(result: SuppResult) -> bool:
    """Every stored file is either converted or of a type MinerU cannot take.

    With conversion switched off globally, a convertible file counts as
    satisfied: the operator asked for download-only, and reporting that as
    "partial" would make every such paper look broken.
    """
    return all(
        item.ok
        and (
            item.converted
            or not settings.supp_convert
            or item.kind not in _CONVERTIBLE_KINDS
        )
        for item in result.files
    )


def _pending(result: SuppResult) -> list[SuppFile]:
    """Files that are on disk but were never converted (a recoverable miss)."""
    if not settings.supp_convert:
        return []
    return [
        item
        for item in result.files
        if item.ok
        and item.kind in _CONVERTIBLE_KINDS
        and not item.converted
        and item.convert_attempts < CONVERT_ATTEMPTS
    ]


async def _run_conversions(directory: Path, result: SuppResult, deadline: float) -> None:
    for item in result.files:
        if not (item.ok and item.kind in _CONVERTIBLE_KINDS and not item.converted):
            continue
        if item.convert_attempts >= CONVERT_ATTEMPTS:
            continue
        if time.monotonic() > deadline:
            break
        md_path, chars, error = await _convert(Path(item.path), directory, deadline)
        if md_path:
            item.md_path, item.chars, item.converted = md_path, chars, True
            item.convert_error = ""
            logger.info("supplement converted: %s (%d chars)", Path(item.path).name, chars)
        else:
            item.convert_error = error
            if not any(cue in error.lower() for cue in _TRANSIENT_CONVERT):
                item.convert_attempts += 1
            logger.warning("supplement conversion failed for %s: %s", item.path, error)


# ══════════════════════════════════════════════════════════════════════
# Public entry point
# ══════════════════════════════════════════════════════════════════════


async def ensure(
    *, doi: str, key: str, title: str = "", force: bool = False
) -> SuppResult:
    """Make the paper's supplementary material available locally.

    Idempotent and cheap when it has already happened: a stored index short-
    circuits discovery and download, and only an unconverted file is retried.
    Never raises — the caller reports the status next to the paper.
    """
    started = time.monotonic()
    result = SuppResult(key=key, doi=doi, title=title)
    if not settings.supp_enabled:
        result.status = "disabled"
        return result
    if not key:
        result.status = "unreachable"
        result.notes.append("no storage key")
        return result

    try:
        settings.ensure_dirs()
        directory = storage.supp_dir(key)
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        result.status = "unreachable"
        result.notes.append(f"cannot create {key}: {exc}")
        return result

    deadline = started + max(60.0, settings.supp_budget)

    # 1. Cached? Then the only work left is a conversion that previously failed.
    if not force:
        cached = _load(key)
        if cached is not None and cached.status == "unresolved":
            # Not a verdict, so it may be retried — but not on every read.
            if cached.age() < UNRESOLVED_RETRY_SECONDS:
                cached.seconds = time.monotonic() - started
                return cached
            logger.info("re-examining %s: the last attempt could not read the page", doi)
            cached = None
        if (
            cached is not None
            and cached.status in ("ok", "partial", "none")
            and not _needs_retry(cached)
        ):
            pending = _pending(cached)
            if not pending:
                cached.seconds = time.monotonic() - started
                return cached
            logger.info("retrying %d supplement conversion(s) for %s", len(pending), doi)
            cached.cached = False
            await _run_conversions(directory, cached, deadline)
            _write_combined(directory, cached)
            cached.status = "ok" if _satisfied(cached) else "partial"
            _save(cached)
            cached.seconds = time.monotonic() - started
            return cached

    # 2. Discover.
    try:
        found = await discover(doi, force=force)
    except Exception as exc:  # noqa: BLE001
        logger.warning("supplement discovery failed for %s: %s", doi, exc)
        result.status = "unreachable"
        result.notes.append(f"{type(exc).__name__}: {exc}"[:200])
        return result

    result.article_url = found.article_url
    result.sources = found.sources
    result.notes.extend(found.notes)

    if not found.links:
        # Three answers, not two: the page listed nothing, the page was never
        # read, or the page was read but could not be trusted. Only the first
        # is a verdict worth storing as one; the third is stored with a retry
        # window so a reader is never told "this paper has no appendix" because
        # a consent wall answered 200 that afternoon.
        result.status = "none" if (found.page_read and found.confident) else "unresolved"
        if not result.notes:
            result.notes.append("the article page lists no supplementary material")
        _save(result)  # written for every status: an empty `notes` is unreadable
        result.seconds = time.monotonic() - started
        logger.info(
            "supplement: %s for %s (%d bytes of page read, %d note(s))",
            result.status, doi, len(found.notes), len(result.notes),
        )
        return result

    # 3. Download each link, bounded by count, per-file size, total size, time.
    referer = found.article_url or f"https://doi.org/{doi}"
    fetched: list[list] = []  # [link, data, ctype, error]
    for link in found.links:
        if time.monotonic() > deadline:
            result.notes.append("budget exhausted before every file was downloaded")
            break
        data, ctype, error = await _download(link, referer)
        fetched.append([link, data, ctype, error])

    # 3b. One browser pass for what only a browser can fetch. A link found in a
    #     browser session came from a publisher that refuses plain clients, and
    #     those refuse the FILE too — so retrying over httpx would just 403.
    stuck = [item for item in fetched if item[1] is None and item[0].source in _BROWSER_SOURCES]
    if stuck:
        blobs = await _browser_files([item[0].url for item in stuck], referer)
        for item in stuck:
            blob = blobs.get(item[0].url)
            if blob:
                item[1], item[2], item[3] = blob, "application/octet-stream", ""

    total = 0
    for index, (link, data, ctype, error) in enumerate(fetched, start=1):
        if data is None:
            result.files.append(
                SuppFile(name=link.label, url=link.url, source=link.source, error=error)
            )
            continue
        if len(data) > settings.supp_max_bytes:
            result.files.append(
                SuppFile(
                    name=link.label,
                    url=link.url,
                    source=link.source,
                    size=len(data),
                    error=f"too large ({len(data) / 1e6:.0f} MB > "
                          f"{settings.supp_max_bytes / 1e6:.0f} MB)",
                )
            )
            continue
        total += len(data)
        if total > settings.supp_total_bytes:
            result.notes.append(
                f"total size cap reached after {total / 1e6:.0f} MB"
            )
            break

        if not _claimed_type_ok(data, link.url):
            result.files.append(
                SuppFile(name=link.label, url=link.url, source=link.source,
                         size=len(data), error="challenge page instead of the file")
            )
            continue
        suffix = _suffix_for(link.url, ctype, data)
        path = directory / _filename(index, link.label, link.url, suffix)
        try:
            path.write_bytes(data)
        except OSError as exc:
            result.files.append(
                SuppFile(name=link.label, url=link.url, source=link.source,
                         error=f"could not save: {exc}")
            )
            continue
        result.files.append(
            SuppFile(
                # The page's own wording ("Supplementary Information") reads far
                # better than a slug derived from the file name.
                name=(link.label or path.stem)[:120],
                kind=suffix.lstrip("."),
                url=link.url,
                source=link.source,
                path=str(path),
                size=len(data),
                ok=True,
            )
        )
        logger.info("supplement stored: %s (%d bytes)", path.name, len(data))

    # 4. Convert.
    if settings.supp_convert:
        await _run_conversions(directory, result, deadline)

    # 5. One Markdown file + the index.
    _write_combined(directory, result)
    if result.files and _satisfied(result):
        result.status = "ok"
    else:
        result.status = "partial"
    _save(result)
    result.seconds = time.monotonic() - started
    logger.info(
        "supplement: %s for %s (%d/%d stored, %d converted) in %.1fs",
        result.status,
        doi,
        result.downloaded,
        len(result.files),
        result.converted,
        result.seconds,
    )
    return result


# ══════════════════════════════════════════════════════════════════════
# CLI — for checking one paper by hand
# ══════════════════════════════════════════════════════════════════════


def _main(argv: list[str]) -> int:
    import sys

    if not argv:
        print("usage: python -m academic_mcp.supplement <doi> [--force]", file=sys.stderr)
        return 2
    doi = storage.normalize_doi(argv[0])
    key = storage.doi_to_key(doi)
    result = asyncio.run(ensure(doi=doi, key=key, force="--force" in argv))
    print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
    return 0 if result.status in ("ok", "none") else 1


if __name__ == "__main__":  # pragma: no cover - operator convenience
    import sys

    raise SystemExit(_main(sys.argv[1:]))
