"""Self-check helpers: configuration, LM Studio, catalogs, research and database."""

from __future__ import annotations

import json
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from enum import Enum
from typing import Iterable

from dotenv import find_dotenv

from .config import Settings
from .db import Database
from .html_magazine import TEMPLATE_DIR
from .library import load_authors, load_formats


class CheckStatus(str, Enum):
    OK = "ok"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: CheckStatus
    detail: str


@dataclass(frozen=True)
class SelfCheckReport:
    results: tuple[CheckResult, ...]

    @property
    def errors(self) -> tuple[CheckResult, ...]:
        return tuple(
            result
            for result in self.results
            if result.status is CheckStatus.ERROR
        )

    @property
    def warnings(self) -> tuple[CheckResult, ...]:
        return tuple(
            result
            for result in self.results
            if result.status is CheckStatus.WARNING
        )

    @property
    def ok(self) -> bool:
        return not self.errors


def check_configuration() -> CheckResult:
    """Report where the .env configuration comes from."""
    env_file = find_dotenv(usecwd=True)
    if env_file:
        return CheckResult(
            "Configuration",
            CheckStatus.OK,
            f"Loaded .env from {env_file}",
        )
    return CheckResult(
        "Configuration",
        CheckStatus.WARNING,
        "No .env file found; using environment variables and defaults",
    )


def check_storage(settings: Settings) -> CheckResult:
    """Make sure the data directory can be created and written to."""
    try:
        settings.ensure_layout()
        with tempfile.NamedTemporaryFile(
            prefix=".aem-check-", dir=settings.data_dir
        ):
            pass
    except OSError as exc:
        return CheckResult(
            "Storage",
            CheckStatus.ERROR,
            f"Cannot write to {settings.data_dir}: {exc}",
        )
    return CheckResult(
        "Storage",
        CheckStatus.OK,
        f"Data directory is writable: {settings.data_dir}",
    )


def check_catalogs(settings: Settings) -> list[CheckResult]:
    authors = load_authors(settings.authors_dir)
    formats = load_formats(settings.formats_dir)
    return [
        CheckResult(
            "Author prompts",
            CheckStatus.OK if authors else CheckStatus.ERROR,
            (
                f"{len(authors)} author prompt(s) found in {settings.authors_dir}"
                if authors
                else f"No non-empty author prompt file found in {settings.authors_dir}"
            ),
        ),
        CheckResult(
            "Format prompts",
            CheckStatus.OK if formats else CheckStatus.ERROR,
            (
                f"{len(formats)} format prompt(s) found in {settings.formats_dir}"
                if formats
                else f"No non-empty format prompt file found in {settings.formats_dir}"
            ),
        ),
    ]


def check_database(settings: Settings) -> CheckResult:
    try:
        with Database(settings.db_path) as db:
            version = db.schema_version
            magazine_count = len(db.list_magazines())
    except Exception as exc:  # sqlite errors are not all sqlite3.Error
        return CheckResult(
            "Database",
            CheckStatus.ERROR,
            f"Cannot open {settings.db_path}: {exc}",
        )
    return CheckResult(
        "Database",
        CheckStatus.OK,
        f"{settings.db_path} (schema v{version}, {magazine_count} magazine(s))",
    )


def check_html_templates() -> CheckResult:
    """Verify the templates required by the HTML publisher are present."""
    missing = [
        name
        for name in ("issue.css", "issue.js", "mermaid.min.js")
        if not (TEMPLATE_DIR / name).is_file()
    ]
    if missing:
        return CheckResult(
            "HTML templates",
            CheckStatus.ERROR,
            "Missing HTML template file(s): " + ", ".join(missing),
        )
    return CheckResult(
        "HTML templates",
        CheckStatus.OK,
        f"issue.css, issue.js and mermaid.min.js found in {TEMPLATE_DIR}",
    )


def check_research_fetch() -> CheckResult:
    """Verify the optional PydanticAI web-fetch dependency is installed."""
    try:
        from pydantic_ai.common_tools.web_fetch import WebFetchLocalTool  # noqa: F401
    except ImportError as exc:
        return CheckResult(
            "Research fetch",
            CheckStatus.WARNING,
            "PydanticAI web-fetch extra is not installed; URL research "
            'will fail. Install it with: pip install "pydantic-ai[web-fetch]"',
        )
    return CheckResult(
        "Research fetch",
        CheckStatus.OK,
        "PydanticAI local web-fetch helper is available",
    )


def check_unsplash(
    settings: Settings, timeout: float | None = None
) -> list[CheckResult]:
    """Check the optional Unsplash integration without failing an issue."""
    if not settings.unsplash_access_key:
        return [
            CheckResult(
                "Unsplash",
                CheckStatus.WARNING,
                "AEM_UNSPLASH_ACCESS_KEY is not set; the HTML edition will "
                "use local images or designed placeholders.",
            )
        ]

    effective_timeout = max(
        0.1,
        float(settings.check_timeout if timeout is None else timeout),
    )
    url = (
        "https://api.unsplash.com/search/photos"
        "?query=magazine&per_page=1&orientation=landscape"
    )
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Client-ID {settings.unsplash_access_key}",
            "Accept": "application/json",
            "Accept-Version": "v1",
            "User-Agent": "aem-prototype-1",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(
            request, timeout=effective_timeout
        ) as response:
            status_code = response.getcode()
            response.read()
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            detail = (
                f"Unsplash rejected the Access Key (HTTP {exc.code}); "
                "check AEM_UNSPLASH_ACCESS_KEY."
            )
        elif exc.code == 429:
            detail = (
                "Unsplash rate limit reached (HTTP 429); the HTML edition "
                "will fall back to local images or placeholders."
            )
        else:
            detail = f"Unsplash responded with HTTP {exc.code}."
        return [CheckResult("Unsplash", CheckStatus.WARNING, detail)]
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return [
            CheckResult(
                "Unsplash",
                CheckStatus.WARNING,
                f"Cannot reach Unsplash ({reason}); the HTML edition will "
                "use local images or designed placeholders.",
            )
        ]
    return [
        CheckResult(
            "Unsplash",
            CheckStatus.OK,
            f"Unsplash API responded (HTTP {status_code}). Demo apps are "
            "limited to 50 requests/hour.",
        )
    ]



def _extract_model_ids(payload: object) -> list[str]:
    if not isinstance(payload, dict):
        return []
    raw_models = payload.get("data")
    if not isinstance(raw_models, list):
        raw_models = payload.get("models")
    if not isinstance(raw_models, list):
        return []

    model_ids: list[str] = []
    for item in raw_models:
        if isinstance(item, dict):
            value = item.get("id") or item.get("name")
        elif isinstance(item, str):
            value = item
        else:
            continue
        if value:
            model_ids.append(str(value))
    return model_ids


def _configured_models(
    settings: Settings,
) -> Iterable[tuple[str, str]]:
    return (
        ("Interviewer model", settings.interviewer_model),
        ("Writer model", settings.writer_model),
        ("Metadata model", settings.metadata_model),
        ("Research model", settings.research_model),
    )


def check_lm_studio(
    settings: Settings, timeout: float | None = None
) -> list[CheckResult]:
    """Check the OpenAI-compatible endpoint configured in .env.

    Returns one result for the endpoint and one per configured model. A
    missing model is a warning because LM Studio may load it on demand.
    """
    base_url = settings.base_url.rstrip("/")
    url = f"{base_url}/models"
    effective_timeout = max(
        0.1, float(settings.check_timeout if timeout is None else timeout)
    )
    headers = {
        "Accept": "application/json",
        "User-Agent": "aem-prototype-1",
    }
    if settings.api_key:
        headers["Authorization"] = f"Bearer {settings.api_key}"
    request = urllib.request.Request(url, headers=headers, method="GET")

    try:
        with urllib.request.urlopen(
            request, timeout=effective_timeout
        ) as response:
            status_code = response.getcode()
            raw_body = response.read()
    except urllib.error.HTTPError as exc:
        detail = f"HTTP {exc.code} from {url}"
        if exc.code in (401, 403):
            detail += " - check AEM_API_KEY in .env"
        elif exc.code == 404:
            detail += (
                " - check AEM_BASE_URL in .env "
                "(it should end with /v1)"
            )
        return [CheckResult("LM Studio endpoint", CheckStatus.ERROR, detail)]
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return [
            CheckResult(
                "LM Studio endpoint",
                CheckStatus.ERROR,
                f"Cannot reach {url} ({reason}). Start LM Studio, enable "
                "the local server, and check AEM_BASE_URL in .env.",
            )
        ]

    results = [
        CheckResult(
            "LM Studio endpoint",
            CheckStatus.OK,
            f"{url} responded (HTTP {status_code})",
        )
    ]

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        results.append(
            CheckResult(
                "Available models",
                CheckStatus.WARNING,
                "The endpoint answered but did not return valid JSON; "
                "model IDs cannot be verified.",
            )
        )
        return results

    if isinstance(payload, dict) and payload.get("error"):
        error = payload["error"]
        if isinstance(error, dict):
            error = error.get("message") or error
        results[0] = CheckResult(
            "LM Studio endpoint",
            CheckStatus.ERROR,
            f"{url} returned an API error: {error}. Check AEM_BASE_URL in "
            ".env (it usually ends with /v1).",
        )
        return results

    model_ids = _extract_model_ids(payload)
    if not model_ids:
        results.append(
            CheckResult(
                "Available models",
                CheckStatus.WARNING,
                "The endpoint did not list any models; model IDs cannot be "
                "verified. LM Studio may still load a model on demand.",
            )
        )
        return results

    results.append(
        CheckResult(
            "Available models",
            CheckStatus.OK,
            f"{len(model_ids)} model(s) listed: {', '.join(model_ids[:8])}"
            + ("..." if len(model_ids) > 8 else ""),
        )
    )
    available = {model.lower() for model in model_ids}
    for role, model in _configured_models(settings):
        if model.lower() in available:
            results.append(
                CheckResult(role, CheckStatus.OK, f"{model} is available")
            )
        else:
            results.append(
                CheckResult(
                    role,
                    CheckStatus.WARNING,
                    f"{model} is not listed by LM Studio. Available model(s): "
                    + ", ".join(model_ids[:8])
                    + ("..." if len(model_ids) > 8 else ""),
                )
            )
    return results


def run_self_check(
    settings: Settings, timeout: float | None = None
) -> SelfCheckReport:
    """Run every check and return a report without raising."""
    results: list[CheckResult] = [
        check_configuration(),
        check_storage(settings),
    ]
    results.extend(check_lm_studio(settings, timeout=timeout))
    results.extend(check_catalogs(settings))
    results.append(check_html_templates())
    results.append(check_research_fetch())
    results.extend(check_unsplash(settings, timeout=timeout))
    results.append(check_database(settings))
    return SelfCheckReport(tuple(results))
