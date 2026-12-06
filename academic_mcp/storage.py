"""Filesystem storage for downloaded PDFs, supplements and converted Markdown.

Everything is keyed by a DOI-derived safe filename so that cache lookups are
pure string operations and independent of which resolver produced the file.

Supplement layouts are *directories*, not single files, because one paper may
carry several of them (Springer Nature ships "Supplementary Information" and
"Peer Review File" separately; APS ships one PDF per figure).  Each directory
keeps the index that names them, so an interrupted run is visible rather than
silently half-cached.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from .config import settings

logger = logging.getLogger("academic_mcp.storage")

MIN_PDF_BYTES = 5000
_PDF_MAGIC = b"%PDF"

_UNSAFE = re.compile(r'[<>:"|?*\\/ ]')
_TRAILING_PUNCT = re.compile(r"[.,;)\]\}]+$")


def normalize_doi(doi: str) -> str:
    """Strip a ``https://doi.org/`` prefix and trailing punctuation.

    >>> normalize_doi("HTTPS://DOI.ORG/10.1038/foo")
    '10.1038/foo'
    >>> normalize_doi("10.1038/foo.")
    '10.1038/foo'
    """
    if not doi:
        return ""
    s = doi.strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi.org/"):
        if s.lower().startswith(prefix):
            s = s[len(prefix):]
            break
    s = _TRAILING_PUNCT.sub("", s)
    if "/" in s:
        head, _, tail = s.partition("/")
        s = f"{head.lower()}/{tail}"
    else:
        s = s.lower()
    return s


def doi_to_key(doi: str) -> str:
    """Filesystem-safe key for a DOI (``10.1038/x`` → ``10.1038_x``)."""
    clean = normalize_doi(doi)
    if not clean:
        return ""
    return _UNSAFE.sub("_", clean)


def pdf_path(key: str) -> Path:
    return settings.pdf_dir / f"{key}.pdf"


def md_path(key: str) -> Path:
    return settings.md_dir / f"{key}.md"


def supp_dir(key: str) -> Path:
    """Directory holding one paper's supplementary files and their index."""
    return settings.supp_dir / key


def supp_index_path(key: str) -> Path:
    return supp_dir(key) / "index.json"


def read_supp_index(key: str) -> dict | None:
    """The stored supplement index, or None when absent or unreadable."""
    import json

    path = supp_index_path(key)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_supp_index(key: str, data: dict) -> Path:
    import json

    directory = supp_dir(key)
    directory.mkdir(parents=True, exist_ok=True)
    path = supp_index_path(key)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    # Atomic replace: a reader must never observe a half-written index and
    # conclude the paper has no supplements.
    tmp.replace(path)
    return path


def is_valid_pdf(path: Path) -> bool:
    """Magic bytes + size check.

    Guards against a poisoned cache: any process can drop a garbage ``.pdf``
    into the directory, and without this check every later download would
    silently return the corrupt file forever.
    """
    try:
        if not path.is_file() or path.stat().st_size < MIN_PDF_BYTES:
            return False
        with path.open("rb") as fh:
            return fh.read(4) == _PDF_MAGIC
    except OSError:
        return False


def looks_like_pdf(data: bytes) -> bool:
    return bool(data) and data[:4] == _PDF_MAGIC and len(data) > MIN_PDF_BYTES


def discard_invalid_pdf(path: Path) -> None:
    """Delete a corrupt cache entry so the next call re-downloads."""
    try:
        path.unlink()
        logger.warning("Discarded corrupt cached PDF: %s", path.name)
    except OSError:
        pass


def write_pdf(key: str, data: bytes) -> Path:
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    path = pdf_path(key)
    path.write_bytes(data)
    return path


def write_md(key: str, text: str) -> Path:
    settings.md_dir.mkdir(parents=True, exist_ok=True)
    path = md_path(key)
    path.write_text(text, encoding="utf-8")
    return path


def read_md(key: str) -> str | None:
    path = md_path(key)
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None
