"""Configuration for the academic-mcp server.

All settings come from environment variables, with an optional fallback to
``<MCP_HOME>/.env`` — this server's own directory — and then ``~/.shellrc``.

Only settings that matter for *downloading and converting papers* live here —
the FastAPI monolith on wsl-zz-desktop carried ~60 unrelated settings (LLM
tiers, session DB, CORS, JWT, ...) which are deliberately not ported.
"""

from __future__ import annotations

import os
import platform
import re
from dataclasses import dataclass, field
from pathlib import Path

# This server's own directory — where its configuration file lives. The
# service no longer reads anything from a client's tree (it used to read the
# academic-search skill's .env, which coupled it to one particular agent).
MCP_HOME = Path(
    os.environ.get(
        "ACADEMIC_MCP_HOME",
        Path(__file__).resolve().parents[1],
    )
).expanduser()

# Files consulted for missing keys, in order.  Values already present in the
# process environment always win.
ENV_FILES = (
    MCP_HOME / ".env",
    Path.home() / ".shellrc",
)


def _load_env_files() -> dict[str, str]:
    """Return KEY=value pairs from the first file that defines each key."""
    out: dict[str, str] = {}
    for path in ENV_FILES:
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            # .shellrc lines are `export KEY="value"` — strip the export.
            key = key.removeprefix("export ").strip()
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                continue
            val = val.strip()
            if (val.startswith('"') and val.endswith('"')) or (
                val.startswith("'") and val.endswith("'")
            ):
                val = val[1:-1]
            val = re.sub(r"\s+#.*$", "", val).strip()
            if val and key not in out:
                out[key] = val
    return out


_FILE_ENV = _load_env_files()


def env(name: str, default: str = "") -> str:
    return os.environ.get(name) or _FILE_ENV.get(name) or default


def env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        raw = _FILE_ENV.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def env_int(name: str, default: int) -> int:
    raw = env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def env_float(name: str, default: float) -> float:
    raw = env(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _normalise_proxy(raw: str) -> str | None:
    """Treat empty / 'none' / 'off' as 'no proxy'."""
    raw = (raw or "").strip()
    if not raw or raw.lower() in ("none", "off", "false", "0"):
        return None
    return raw


def _case_insensitive_mount(path: Path) -> bool:
    """True for a path on a mount that folds case.

    WSL exposes Windows drives under ``/mnt/<letter>``; those are drvfs mounts
    where ``/mnt/c/users`` and ``/mnt/c/Users`` name the same directory. Linux
    ext4 (``/home``, ``/tmp``) is case-sensitive, so folding is deliberately
    limited to that shape rather than applied to every path.
    """
    if os.name == "nt":
        return True
    try:
        if "microsoft" not in platform.release().lower():
            return False
    except OSError:  # pragma: no cover - platform.release is effectively total
        return False
    parts = path.parts
    return len(parts) >= 3 and parts[1] == "mnt" and len(parts[2]) == 1 and parts[2].isalpha()


def _relative_under(path: Path, root: Path, *, fold: bool) -> tuple[str, ...] | None:
    """Path components below ``root``, or None when it is not underneath."""
    path_parts = path.parts
    root_parts = root.parts
    if fold:
        path_parts = tuple(part.casefold() for part in path_parts)
        root_parts = tuple(part.casefold() for part in root_parts)
    if len(path_parts) < len(root_parts) or path_parts[: len(root_parts)] != root_parts:
        return None
    return path_parts[len(root_parts) :]


@dataclass
class Settings:
    # ── Storage ────────────────────────────────────────────────────────
    # Reuses the academic-search skill's data dir so the existing cache of
    # ~235 converted papers stays valid after the migration.
    data_dir: Path = field(
        default_factory=lambda: Path(
            os.path.expanduser(env("ACADEMIC_DATA_DIR", str(MCP_HOME / "data")))
        )
    )

    # ── HTTP ───────────────────────────────────────────────────────────
    http_timeout: float = field(default_factory=lambda: env_float("ACADEMIC_HTTP_TIMEOUT", 45.0))
    http_connect_timeout: float = field(
        default_factory=lambda: env_float("ACADEMIC_HTTP_CONNECT_TIMEOUT", 15.0)
    )
    # Hard cap on a single response body. A 200 response is buffered whole, so
    # an unexpectedly large (or endless) body would otherwise sit in memory --
    # and a dozen concurrent fetches is all it takes to exhaust it.
    http_max_bytes: int = field(
        default_factory=lambda: env_int("ACADEMIC_HTTP_MAX_BYTES", 200 * 1024 * 1024)
    )

    # -- Deadlines -------------------------------------------------------
    # Total budget for "resolve + download one paper". Without this a stalled
    # resolver holds its per-key lock indefinitely.
    download_budget: float = field(
        default_factory=lambda: env_float("ACADEMIC_DOWNLOAD_BUDGET", 420.0)
    )

    # ── MinerU cloud API (the ONLY PDF→Markdown path) ──────────────────
    mineru_token: str = field(default_factory=lambda: env("MINERU_TOKEN") or env("MINERU_API_KEY"))
    mineru_api_base: str = field(
        default_factory=lambda: env("MINERU_API_BASE", "https://mineru.net/api/v4").rstrip("/")
    )
    # vlm = best quality (formulas/tables/layout); pipeline = faster, cheaper.
    mineru_model: str = field(default_factory=lambda: env("MINERU_MODEL", "vlm"))
    mineru_language: str = field(default_factory=lambda: env("MINERU_LANGUAGE", "en"))
    mineru_timeout: int = field(default_factory=lambda: env_int("MINERU_TIMEOUT", 900))
    mineru_poll_interval: float = field(default_factory=lambda: env_float("MINERU_POLL_INTERVAL", 4.0))

    # -- Token renewal ---------------------------------------------------
    # MINERU_TOKEN is an OpenXLab SSO JWT with a short lifetime (14 days measured
    # 2026-10-19; the one before that lasted 90, so the number is MinerU's to
    # change); when it
    # lapses every conversion fails with HTTP 401 (msgCode A0202) and the only
    # cure is a fresh token from a browser login. These settings let the service
    # do that login itself instead of waiting for an operator to notice.
    #
    # The account is whatever the SSO form accepts: email, phone number or
    # username. There is no HTTP login endpoint that works without the Aliyun
    # captcha, so renewal drives the real login page in a browser — see
    # academic_mcp/mineru_auth.py. Leave the password empty to disable renewal
    # and keep the manual workflow.
    mineru_account: str = field(
        default_factory=lambda: env("MINERU_ACCOUNT") or env("MINERU_USERNAME")
    )
    mineru_password: str = field(default_factory=lambda: env("MINERU_PASSWORD"))
    # Master switch, so a deployment that must not keep a password can still
    # get the expiry warning without ever attempting a login.
    mineru_token_renew: bool = field(
        default_factory=lambda: env_bool("MINERU_TOKEN_RENEW", True)
    )
    # Renew this many days BEFORE expiry. The login is cheap; a lapsed token in
    # the middle of a literature review is not.
    mineru_token_renew_days: int = field(
        default_factory=lambda: env_int("MINERU_TOKEN_RENEW_DAYS", 7)
    )
    # Where the renewed token is persisted. Deliberately NOT .env: the systemd
    # unit runs with ProtectSystem=strict and only `~/.local/state/academic-mcp`,
    # the data dir and the cache are writable, so a service-side edit of .env
    # would fail with EROFS.
    mineru_token_file: Path = field(
        default_factory=lambda: Path(
            os.path.expanduser(
                env("MINERU_TOKEN_FILE", "~/.local/state/academic-mcp/mineru_token.json")
            )
        )
    )
    # The page that redirects to the SSO login form; also the URL a browser
    # session returns to once authenticated.
    mineru_login_url: str = field(
        default_factory=lambda: env("MINERU_LOGIN_URL", "https://mineru.net/apiManage/token")
    )
    # Hard ceiling for one login (page load + credentials + captcha + redirect).
    mineru_login_timeout: int = field(
        default_factory=lambda: env_int("MINERU_LOGIN_TIMEOUT", 180)
    )

    # ── Elsevier / ScienceDirect API ───────────────────────────────────
    elsevier_api_key: str = field(default_factory=lambda: env("ELSEVIER_API_KEY"))

    # ── Supplementary material ─────────────────────────────────────────
    # A paper's appendix/supporting information is a *separate* document the
    # publisher hosts under a name of its own choosing ("Supplementary
    # Information", "Supplemental Material", "Supporting Information",
    # "Ancillary files", "Document S1", ...).  These settings control whether
    # a download also fetches it, and how much of it.
    #
    # On by default: a paper read without its SI is a paper half-read, and the
    # physics papers this deployment is for routinely carry the derivation in
    # the supplement.  A deployment that wants the old, faster behaviour sets
    # ACADEMIC_SUPP_ENABLED=false.
    supp_enabled: bool = field(
        default_factory=lambda: env_bool("ACADEMIC_SUPP_ENABLED", True)
    )
    # Convert the supplementary PDFs with MinerU (otherwise they are only
    # stored). Costs quota: one SI is usually 5–30 pages.
    supp_convert: bool = field(
        default_factory=lambda: env_bool("ACADEMIC_SUPP_CONVERT", True)
    )
    # When the publisher's landing page answers 403 to a plain GET, render it
    # in the real browser and read the links from there. Without this, APS,
    # Wiley, Science and Elsevier supplements are invisible to us — their
    # article pages are Cloudflare-fronted. It serialises on the browser lock,
    # so it is a per-paper cost of ~20–60 s, paid only when HTTP found nothing.
    supp_browser: bool = field(
        default_factory=lambda: env_bool("ACADEMIC_SUPP_BROWSER", True)
    )
    # Caps. A Nature paper can list five items; 8 leaves room for that without
    # letting one "Source data" bundle of 40 files dominate a batch import.
    supp_max_files: int = field(
        default_factory=lambda: env_int("ACADEMIC_SUPP_MAX_FILES", 8)
    )
    supp_max_bytes: int = field(
        default_factory=lambda: env_int("ACADEMIC_SUPP_MAX_BYTES", 80 * 1024 * 1024)
    )
    supp_total_bytes: int = field(
        default_factory=lambda: env_int("ACADEMIC_SUPP_TOTAL_BYTES", 250 * 1024 * 1024)
    )
    # Whole supplement step (discover + download + convert), separate from
    # download_budget so a slow SI conversion cannot eat the paper's budget.
    # 300 s, not 600: clients cap one `get_paper` call at 600 s, and a supplement
    # that runs past that would report a *failed paper* for a paper that is on
    # disk. Everything here is resumable anyway — an interrupted run leaves its
    # index behind, and the next call retries only what is missing.
    supp_budget: float = field(
        default_factory=lambda: env_float("ACADEMIC_SUPP_BUDGET", 300.0)
    )

    # ── Literature search (Scopus + OpenAlex) ──────────────────────────
    openalex_api_key: str = field(default_factory=lambda: env("OPENALEX_API_KEY"))
    # Budget for one search request across every engine.
    search_timeout: float = field(default_factory=lambda: env_float("ACADEMIC_SEARCH_TIMEOUT", 120.0))

    # ── Proxies ────────────────────────────────────────────────────────
    # download_proxy: used for plain-HTTP publisher downloads.
    download_proxy: str | None = field(
        default_factory=lambda: _normalise_proxy(env("DOWNLOAD_PROXY"))
    )
    # "primary"  – always go through DOWNLOAD_PROXY
    # "fallback" – direct first, DOWNLOAD_PROXY on a transport failure
    # "failover" – normal route first (direct, or DOWNLOAD_PROXY when set),
    #              then DOWNLOAD_PROXY on a transport failure
    # "none"     – never (except arXiv, which is not paywalled)
    #
    # `failover` used to take its rescue route from a THIRD key,
    # DOWNLOAD_PROXY_FALLBACK, which made it the one mode DOWNLOAD_PROXY could
    # not configure: a deployment that set only DOWNLOAD_PROXY declared a proxy
    # it would never hop to. That key is gone. There are exactly two proxy
    # settings — GFW_PROXY (arXiv / search engines / OpenAlex) and
    # DOWNLOAD_PROXY (publishers and APIs) — and `failover` now means
    # "primary route first, DOWNLOAD_PROXY if that fails at the transport level".
    download_proxy_mode: str = field(
        default_factory=lambda: (env("DOWNLOAD_PROXY_MODE", "fallback").lower())
    )
    # gfw_proxy: primary proxy for arXiv / search-engine / OpenAlex access.
    gfw_proxy: str | None = field(default_factory=lambda: _normalise_proxy(env("GFW_PROXY")))

    # ── Camoufox browser automation ────────────────────────────────────
    camoufox_enabled: bool = field(default_factory=lambda: env_bool("CAMOUFOX_ENABLED", True))
    camoufox_timeout: int = field(default_factory=lambda: env_int("CAMOUFOX_TIMEOUT", 90))
    # None = auto: run headful when a display is available (Xvfb or WSLg),
    # headless otherwise.  Headful matters — headless Firefox is challenged
    # harder by CloudFlare and the Turnstile checkbox is unreliable headless.
    camoufox_headless: bool | None = field(
        default_factory=lambda: (
            None if env("CAMOUFOX_HEADLESS", "auto").lower() == "auto"
            else env_bool("CAMOUFOX_HEADLESS", False)
        )
    )
    # Hard ceiling for one browser session — protects the global browser lock.
    camoufox_budget: int = field(default_factory=lambda: env_int("CAMOUFOX_BUDGET", 240))

    # ── Local document conversion ──────────────────────────────────────
    # Roots a `convert_document` LOCAL path may live under. The service listens
    # on 127.0.0.1 with no application-level auth, so before this existed any
    # local process (or a prompt-injected agent turn) could POST an arbitrary
    # path and have the file uploaded to MinerU's cloud — a private key renamed
    # `.pdf`, a contract `.docx`, a spreadsheet. Colon-separated, `~` expanded.
    # A caller that legitimately converts documents elsewhere (an agent reading a
    # file the user uploaded) adds that directory:
    # `ACADEMIC_DOC_ROOTS=~/data/academic:/mnt/c/Users/project`.
    doc_roots_raw: str = field(
        default_factory=lambda: env("ACADEMIC_DOC_ROOTS", str(Path.home() / "data" / "academic"))
    )
    # Hard ceiling for ONE conversion (upload + poll + download), enforced with
    # asyncio.wait_for around the blocking MinerU call. `mineru_timeout` bounds a
    # single poll loop; without an outer bound the ×2 retries inside and the ×2
    # attempts above multiplied it into a ~1 hour tool call holding the per-key
    # lock for the whole of it.
    convert_budget: float = field(
        default_factory=lambda: env_float("ACADEMIC_CONVERT_BUDGET", 900.0)
    )

    # ── DeepSeek Search API (the arXiv title-search engine) ────────────
    # Answering the web-search half of `arxiv-title-search`. Billed per
    # successful request (5 CNY / 1000) rather than per result, limited to
    # 5 QPS per account, and reached directly — it is the same host the
    # DeepSeek model API uses, so the GFW proxy is neither needed nor wanted.
    deepseek_api_key: str = field(default_factory=lambda: env("DEEPSEEK_API_KEY"))
    deepseek_search_base: str = field(
        default_factory=lambda: env("DEEPSEEK_SEARCH_BASE", "https://api.deepseek.com").rstrip("/")
    )

    # ── arXiv title search ─────────────────────────────────────────────
    arxiv_search_enabled: bool = field(default_factory=lambda: env_bool("ARXIV_SEARCH_ENABLED", True))
    # Enforced with asyncio.wait_for around the blocking discovery call. The
    # search runs in a thread and can stall on the network; unwrapped, that
    # would hold the caller's lock forever and stall every other fetch behind it.
    arxiv_search_timeout: float = field(
        default_factory=lambda: env_float("ARXIV_SEARCH_TIMEOUT", 35.0)
    )
    # Which web engine is consulted after the arXiv API comes back empty:
    #   auto     — deepseek when DEEPSEEK_API_KEY is set, else ddgs (default)
    #   deepseek — DeepSeek Search API
    #   ddgs     — DuckDuckGo/Brave/Google fan-out (measured refusing us; opt-in)
    #   none     — API only, never a search engine
    # The arXiv API is always tried first: this selects the *rescue* engine,
    # not the primary one (see resolver's `_search_sync`).
    arxiv_search_engine: str = field(
        default_factory=lambda: env("ARXIV_SEARCH_ENGINE", "auto").strip().lower()
    )

    # ── Session identity ───────────────────────────────────────────────
    # Fallback only: callers pass `session_id` explicitly on every tool call.
    session_id: str = field(default_factory=lambda: env("PI_SESSION"))

    # ── Server ─────────────────────────────────────────────────────────
    host: str = field(default_factory=lambda: env("ACADEMIC_MCP_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: env_int("ACADEMIC_MCP_PORT", 8790))
    log_level: str = field(default_factory=lambda: env("ACADEMIC_MCP_LOG_LEVEL", "INFO").upper())
    log_file: str | None = field(default_factory=lambda: env("ACADEMIC_MCP_LOG_FILE") or None)

    def __post_init__(self) -> None:
        self.data_dir = Path(self.data_dir).expanduser()
        # An unknown mode used to behave differently in each call site (the
        # pooled client ignored it, the browser honoured it). Normalise once,
        # here, so every consumer sees the same policy.
        if self.download_proxy_mode not in ("primary", "fallback", "failover", "none"):
            self.download_proxy_mode = "fallback"

    @property
    def arxiv_web_engine(self) -> str | None:
        """The web engine the arXiv title rescue consults, or None for neither.

        ``auto`` resolves to DeepSeek when a key is configured and to DDGS
        otherwise, so a deployment that has not added a key yet keeps its
        previous behaviour instead of silently losing the rescue path.
        """
        engine = self.arxiv_search_engine
        if engine == "auto":
            engine = "deepseek" if self.deepseek_api_key else "ddgs"
        return engine if engine in ("deepseek", "ddgs") else None

    @property
    def pdf_dir(self) -> Path:
        return self.data_dir / "pdfs"

    @property
    def md_dir(self) -> Path:
        return self.data_dir / "texts"

    @property
    def supp_dir(self) -> Path:
        """One subdirectory per paper for supplementary material + index."""
        return self.data_dir / "supp"

    @property
    def can_renew(self) -> bool:
        """Whether a token renewal could succeed at all.

        The three conditions are independent on purpose: an operator may want
        the expiry warning (``MINERU_TOKEN_RENEW=true``) while withholding the
        password, or may have a password but have switched renewal off.
        """
        return bool(
            self.mineru_token_renew and self.mineru_account and self.mineru_password
        )

    @property
    def search_cache_dir(self) -> Path:
        return self.data_dir / "search_cache"

    @property
    def doc_roots(self) -> list[Path]:
        """Resolved roots a local `convert_document` path may live under.

        Resolved (not merely expanded) so a symlink cannot be used to point at a
        directory outside the allow-list, and so a `/tmp` root that is itself a
        symlink still compares equal to the path a caller passes.
        """
        roots: list[Path] = []
        for raw in str(self.doc_roots_raw).split(":"):
            text = raw.strip()
            if not text:
                continue
            try:
                roots.append(Path(text).expanduser().resolve())
            except OSError:
                continue
        if not roots:
            roots.append(self.data_dir.resolve())
        # The library's own directories are always permitted.  `convert_document`
        # refuses a local path for disclosure reasons — it uploads the file to
        # MinerU — but a file this service downloaded into its own cache is not
        # a caller-chosen path, and requiring the operator to list `data/` in
        # ACADEMIC_DOC_ROOTS would make supplementary conversion fail on every
        # deployment whose data dir moved.
        try:
            library = self.data_dir.resolve()
            if library not in roots:
                roots.append(library)
        except OSError:
            pass
        return roots

    @property
    def dsh_attachments(self) -> Path:
        """Where the DSH web UI stores a file the user dragged into the chat.

        Overridable because `DSH_HOME` may move; the default matches the store
        the GUI actually writes to (`<DSH_HOME>/attachments/v1/files`).
        """
        home = Path(os.environ.get("DSH_HOME") or (Path.home() / ".dsh"))
        return (home / "attachments").expanduser()

    def permits_doc_path(self, path: Path) -> bool:
        """True when `path` may be uploaded to the conversion backend.

        Two rules, both about paths the caller chose rather than paths a user
        chose: the resolved path must sit under an allowed root, and no path
        component may be a dot-directory — a `.git`, `.ssh` or `.config` object
        is not what "convert my document" means.

        The comparison is exact on case-sensitive Linux mounts. On WSL's
        ``/mnt/<letter>`` drvfs mounts the filesystem itself folds case, so a
        root of ``/mnt/c/Users`` must accept the ``/mnt/c/users/...`` spelling
        the user actually typed; otherwise the same file is refused depending
        on capitalisation.

        The one documented exception is DSH's own attachment store
        (`~/.dsh/attachments/…`), which is where a file the user dragged into the
        chat actually lives. Without it the dot-rule would refuse every uploaded
        file, which is the most legitimate case there is. The exception is a
        prefix, not a blanket dot-allowance: `.ssh`, `.gnupg`, `.config` and
        friends stay refused, and the FINAL component must still be a normal
        filename.
        """
        try:
            resolved = path.resolve()
        except OSError:
            return False
        if resolved.name.startswith("."):
            return False
        for root in self.doc_roots:
            relative = _relative_under(resolved, root, fold=False)
            if relative is None and _case_insensitive_mount(resolved) and _case_insensitive_mount(root):
                relative = _relative_under(resolved, root, fold=True)
            if relative is None:
                continue
            if any(part.startswith(".") for part in relative):
                prefix = tuple(self.dsh_attachments.parts)
                same_prefix = tuple(resolved.parts[: len(prefix)]) == prefix
                if not same_prefix and _case_insensitive_mount(resolved):
                    same_prefix = tuple(part.casefold() for part in resolved.parts[: len(prefix)]) == tuple(
                        part.casefold() for part in prefix
                    )
                if not same_prefix:
                    return False
            return True
        return False

    def ensure_dirs(self) -> None:
        for d in (self.pdf_dir, self.md_dir, self.supp_dir):
            d.mkdir(parents=True, exist_ok=True)

    def as_public_dict(self) -> dict:
        """Settings safe to expose over the wire (no secrets)."""

        def _mask(value: str | None) -> str:
            if not value:
                return ""
            return f"***{value[-4:]}" if len(value) > 8 else "***"

        return {
            "data_dir": str(self.data_dir),
            "pdf_dir": str(self.pdf_dir),
            "md_dir": str(self.md_dir),
            "supp_dir": str(self.supp_dir),
            "supp_enabled": self.supp_enabled,
            "supp_convert": self.supp_convert,
            "supp_browser": self.supp_browser,
            "supp_max_files": self.supp_max_files,
            "mineru_configured": bool(self.mineru_token),
            "mineru_api_base": self.mineru_api_base,
            "mineru_model": self.mineru_model,
            # Renewal is visible but the password never is — same rule as every
            # other secret here: report whether it is configured, nothing more.
            "mineru_account": self.mineru_account,
            "mineru_renew_enabled": bool(self.mineru_token_renew and self.can_renew),
            "mineru_renew_days": self.mineru_token_renew_days,
            "elsevier_configured": bool(self.elsevier_api_key),
            "openalex_configured": bool(self.openalex_api_key),
            "download_proxy": _mask(self.download_proxy) if self.download_proxy else None,
            "download_proxy_mode": self.download_proxy_mode,
            "gfw_proxy": _mask(self.gfw_proxy) if self.gfw_proxy else None,
            "camoufox_enabled": self.camoufox_enabled,
            "camoufox_timeout": self.camoufox_timeout,
            "arxiv_search_enabled": self.arxiv_search_enabled,
            "arxiv_search_engine": self.arxiv_web_engine or "none",
            "deepseek_configured": bool(self.deepseek_api_key),
            "deepseek_search_base": self.deepseek_search_base,
        }


settings = Settings()
