"""Application configuration, loaded from environment variables / .env."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import find_dotenv, load_dotenv

DEFAULT_BASE_URL = "http://localhost:1234/v1"
DEFAULT_CHECK_TIMEOUT = 5.0
# Per-attempt generation deadline in seconds. The OpenAI SDK defaults to 600s
# and retries twice, which silently caps a slow local generation at 30 minutes.
DEFAULT_GENERATION_TIMEOUT = 1800.0
DEFAULT_GENERATION_RETRIES = 0
DEFAULT_API_KEY = "lm-studio"
DEFAULT_INTERVIEWER_MODEL = "ibm/granite-3.3-8b-instruct"
DEFAULT_WRITER_MODEL = "google/gemma-3-12b"
DEFAULT_METADATA_MODEL = "ibm/granite-4-h-tiny"
DEFAULT_LOG_LEVEL = "INFO"
DEFAULT_RESEARCH_TIMEOUT = 30.0
DEFAULT_RESEARCH_MAX_CHARS = 20_000
DEFAULT_RESEARCH_TEMPERATURE = 0.0
DEFAULT_UNSPLASH_TIMEOUT = 10.0
UNSPLASH_UTM_SOURCE = "aem_magazine"

LOG_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
}


def _env_path(name: str, default: Path) -> Path:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default.expanduser().resolve()
    return Path(raw).expanduser().resolve()


def _env_float(name: str) -> float | None:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return None
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc


def _env_int(name: str) -> int | None:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc


def _env_bool(name: str) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return False
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_log_level() -> int:
    raw = (
        os.getenv("AEM_LOG_LEVEL", DEFAULT_LOG_LEVEL).strip().upper()
        or DEFAULT_LOG_LEVEL
    )
    if raw not in LOG_LEVELS:
        allowed = ", ".join(LOG_LEVELS)
        raise ValueError(
            f"AEM_LOG_LEVEL must be one of {allowed}, got {raw!r}"
        )
    return LOG_LEVELS[raw]


def normalize_base_url(raw: str) -> str:
    """Normalize an OpenAI-compatible base URL.

    LM Studio serves its API under ``/v1``. When the configured URL has no
    path at all (for example ``http://localhost:1234``), append ``/v1`` so
    both the self-check and PydanticAI hit the right endpoint. A missing
    scheme gets ``http://``. Custom paths (``/v1``, proxies, ...) are left
    untouched.
    """
    url = raw.strip().rstrip("/")
    if not url:
        return DEFAULT_BASE_URL
    if "://" not in url:
        url = f"http://{url}"
    parts = urlsplit(url)
    if parts.scheme and parts.path in ("", "/"):
        return f"{url}/v1"
    return url


@dataclass(frozen=True)
class Settings:
    """Runtime settings for storage and model access."""

    data_dir: Path
    library_dir: Path
    authors_dir: Path
    formats_dir: Path
    db_path: Path
    base_url: str
    api_key: str
    interviewer_model: str
    writer_model: str
    metadata_model: str = DEFAULT_METADATA_MODEL
    research_model: str = DEFAULT_INTERVIEWER_MODEL
    research_timeout: float = DEFAULT_RESEARCH_TIMEOUT
    research_max_chars: int = DEFAULT_RESEARCH_MAX_CHARS
    research_temperature: float | None = DEFAULT_RESEARCH_TEMPERATURE
    research_allow_local_urls: bool = False
    temperature: float | None = None
    generation_timeout: float = DEFAULT_GENERATION_TIMEOUT
    generation_retries: int = DEFAULT_GENERATION_RETRIES
    check_timeout: float = DEFAULT_CHECK_TIMEOUT
    log_level: int = logging.INFO
    unsplash_access_key: str = ""
    unsplash_timeout: float = DEFAULT_UNSPLASH_TIMEOUT
    unsplash_cache_dir: Path | None = None

    @property
    def resolved_unsplash_cache_dir(self) -> Path:
        """Directory for Unsplash search-response caching."""
        return self.unsplash_cache_dir or (self.data_dir / "cache" / "unsplash")

    @classmethod
    def from_env(cls) -> "Settings":
        # Load .env from the current working directory (or one of its parents).
        # This makes the CLI honour the .env next to the project, wherever the
        # command is launched from.
        env_file = find_dotenv(usecwd=True)
        load_dotenv(env_file if env_file else None)

        data_dir = _env_path("AEM_DATA_DIR", Path("data"))
        library_dir = _env_path("AEM_LIBRARY_DIR", data_dir / "library")
        authors_dir = _env_path("AEM_AUTHORS_DIR", data_dir / "authors")
        formats_dir = _env_path("AEM_FORMATS_DIR", data_dir / "formats")
        db_path = _env_path("AEM_DB_PATH", data_dir / "aem.db")

        generation_timeout = _env_float("AEM_GENERATION_TIMEOUT")
        if generation_timeout is not None and generation_timeout <= 0:
            raise ValueError(
                "AEM_GENERATION_TIMEOUT must be greater than zero"
            )

        generation_retries = _env_int("AEM_GENERATION_RETRIES")
        if generation_retries is not None and generation_retries < 0:
            raise ValueError(
                "AEM_GENERATION_RETRIES must be zero or greater"
            )

        check_timeout = _env_float("AEM_CHECK_TIMEOUT")
        if check_timeout is not None and check_timeout <= 0:
            raise ValueError("AEM_CHECK_TIMEOUT must be greater than zero")

        research_timeout = _env_float("AEM_RESEARCH_TIMEOUT")
        if research_timeout is not None and research_timeout <= 0:
            raise ValueError(
                "AEM_RESEARCH_TIMEOUT must be greater than zero"
            )

        research_max_chars = _env_int("AEM_RESEARCH_MAX_CHARS")
        if research_max_chars is not None and research_max_chars <= 0:
            raise ValueError(
                "AEM_RESEARCH_MAX_CHARS must be greater than zero"
            )

        research_temperature = _env_float("AEM_RESEARCH_TEMPERATURE")
        if research_temperature is not None and research_temperature < 0:
            raise ValueError(
                "AEM_RESEARCH_TEMPERATURE must be zero or greater"
            )

        unsplash_timeout = _env_float("AEM_UNSPLASH_TIMEOUT")
        if unsplash_timeout is not None and unsplash_timeout <= 0:
            raise ValueError(
                "AEM_UNSPLASH_TIMEOUT must be greater than zero"
            )

        unsplash_cache_raw = os.getenv("AEM_UNSPLASH_CACHE_DIR", "").strip()
        unsplash_cache_dir = (
            Path(unsplash_cache_raw).expanduser().resolve()
            if unsplash_cache_raw
            else None
        )

        interviewer_model = (
            os.getenv("AEM_INTERVIEWER_MODEL", DEFAULT_INTERVIEWER_MODEL).strip()
            or DEFAULT_INTERVIEWER_MODEL
        )
        research_model = (
            os.getenv("AEM_RESEARCH_MODEL", interviewer_model).strip()
            or interviewer_model
        )

        return cls(
            data_dir=data_dir,
            library_dir=library_dir,
            authors_dir=authors_dir,
            formats_dir=formats_dir,
            db_path=db_path,
            base_url=normalize_base_url(
                os.getenv("AEM_BASE_URL", DEFAULT_BASE_URL)
            ),
            api_key=os.getenv("AEM_API_KEY", DEFAULT_API_KEY).strip()
            or DEFAULT_API_KEY,
            interviewer_model=interviewer_model,
            writer_model=os.getenv("AEM_WRITER_MODEL", DEFAULT_WRITER_MODEL).strip()
            or DEFAULT_WRITER_MODEL,
            metadata_model=os.getenv(
                "AEM_METADATA_MODEL", DEFAULT_METADATA_MODEL
            ).strip()
            or DEFAULT_METADATA_MODEL,
            research_model=research_model,
            research_timeout=(
                DEFAULT_RESEARCH_TIMEOUT
                if research_timeout is None
                else research_timeout
            ),
            research_max_chars=(
                DEFAULT_RESEARCH_MAX_CHARS
                if research_max_chars is None
                else research_max_chars
            ),
            research_temperature=(
                DEFAULT_RESEARCH_TEMPERATURE
                if research_temperature is None
                else research_temperature
            ),
            research_allow_local_urls=_env_bool(
                "AEM_RESEARCH_ALLOW_LOCAL_URLS"
            ),
            temperature=_env_float("AEM_TEMPERATURE"),
            generation_timeout=(
                generation_timeout or DEFAULT_GENERATION_TIMEOUT
            ),
            generation_retries=(
                DEFAULT_GENERATION_RETRIES
                if generation_retries is None
                else generation_retries
            ),
            check_timeout=check_timeout or DEFAULT_CHECK_TIMEOUT,
            log_level=_env_log_level(),
            unsplash_access_key=os.getenv(
                "AEM_UNSPLASH_ACCESS_KEY", ""
            ).strip(),
            unsplash_timeout=(
                DEFAULT_UNSPLASH_TIMEOUT
                if unsplash_timeout is None
                else unsplash_timeout
            ),
            unsplash_cache_dir=unsplash_cache_dir,
        )

    def ensure_layout(self) -> None:
        """Create the runtime directories (never deletes anything)."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.library_dir.mkdir(parents=True, exist_ok=True)
        self.authors_dir.mkdir(parents=True, exist_ok=True)
        self.formats_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
