"""Small Unsplash client used by the HTML magazine publisher.

Only the public photo search API is used. Unsplash requires applications to
hotlink the image URLs returned by the API (and to trigger the photo's
download endpoint when an image is selected), so this module never downloads
or stores image bytes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from .config import UNSPLASH_UTM_SOURCE

logger = logging.getLogger(__name__)

SEARCH_URL = "https://api.unsplash.com/search/photos"
DEFAULT_CACHE_TTL = 24 * 60 * 60
MAX_QUERY_LENGTH = 120
MAX_RESULTS = 15

_Opener = Callable[..., Any]

_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "but", "by", "for",
        "from", "has", "have", "how", "in", "into", "is", "it", "its",
        "of", "on", "or", "our", "that", "the", "their", "this", "to",
        "was", "were", "what", "when", "where", "which", "who", "why",
        "will", "with", "you", "your", "article", "magazine", "issue",
    }
)
_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’+-]*")


def with_utm(url: str, source: str = UNSPLASH_UTM_SOURCE) -> str:
    """Add the UTM parameters Unsplash requires to a link."""
    if not url:
        return ""
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["utm_source"] = source
    query["utm_medium"] = "referral"
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
    )


def build_query(*parts: str, max_terms: int = 6) -> str:
    """Turn titles, topics and keywords into a short search query."""
    seen: set[str] = set()
    terms: list[str] = []
    for part in parts:
        for token in _TOKEN_PATTERN.findall(str(part or "")):
            lowered = token.casefold()
            if len(token) < 2 or lowered in _STOPWORDS or lowered in seen:
                continue
            seen.add(lowered)
            terms.append(token)
            if len(terms) >= max_terms:
                return " ".join(terms)
    return " ".join(terms)


@dataclass(frozen=True)
class UnsplashPhoto:
    """One photo returned by ``/search/photos``."""

    id: str
    width: int
    height: int
    color: str
    description: str
    alt_description: str
    raw_url: str
    page_url: str
    download_location: str
    photographer: str
    photographer_username: str
    photographer_url: str

    @property
    def alt(self) -> str:
        return (
            self.alt_description
            or self.description
            or f"Photograph by {self.photographer}"
        )

    @property
    def photographer_link(self) -> str:
        return with_utm(self.photographer_url)

    @property
    def unsplash_link(self) -> str:
        return with_utm("https://unsplash.com/")

    def sized_url(self, width: int, quality: int = 80) -> str:
        """Return a hotlink URL with Unsplash's supported sizing params."""
        if not self.raw_url:
            return ""
        separator = "&" if "?" in self.raw_url else "?"
        return (
            f"{self.raw_url}{separator}w={int(width)}"
            f"&q={int(quality)}&auto=format&fit=crop"
        )

    def srcset(self, widths: Iterable[int], quality: int = 80) -> str:
        return ", ".join(
            f"{self.sized_url(width, quality)} {int(width)}w"
            for width in widths
        )


class UnsplashClient:
    """Search Unsplash without ever storing a photo on disk."""

    def __init__(
        self,
        access_key: str,
        cache_dir: Path | None = None,
        timeout: float = 10.0,
        utm_source: str = UNSPLASH_UTM_SOURCE,
        opener: _Opener | None = None,
        cache_ttl: float = DEFAULT_CACHE_TTL,
    ):
        self._access_key = (access_key or "").strip()
        self._cache_dir = cache_dir
        self._timeout = max(0.1, float(timeout))
        self._utm_source = utm_source
        self._opener = opener or urlopen
        self._cache_ttl = max(0.0, float(cache_ttl))

    @property
    def enabled(self) -> bool:
        return bool(self._access_key)

    @property
    def utm_source(self) -> str:
        return self._utm_source

    def search(
        self,
        query: str,
        *,
        orientation: str = "landscape",
        per_page: int = MAX_RESULTS,
        content_filter: str = "high",
    ) -> list[UnsplashPhoto]:
        if not self.enabled:
            logger.info(
                "Unsplash is not configured; the HTML edition will use "
                "local images or placeholders."
            )
            return []

        cleaned = " ".join(query.split()).strip()[:MAX_QUERY_LENGTH]
        if not cleaned:
            return []

        payload = self._read_cache(cleaned, orientation, per_page)
        if payload is None:
            params = {
                "query": cleaned,
                "per_page": str(per_page),
                "orientation": orientation,
                "content_filter": content_filter,
            }
            url = f"{SEARCH_URL}?{urlencode(params)}"
            payload = self._request_json(url, context=f"search {cleaned!r}")
            if payload is None:
                return []
            self._write_cache(cleaned, orientation, per_page, payload)

        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, list):
            logger.warning("Unsplash returned an unexpected search payload.")
            return []

        photos: list[UnsplashPhoto] = []
        for item in results:
            photo = self._photo_from_payload(item)
            if photo is not None:
                photos.append(photo)
        if not photos:
            logger.warning("Unsplash returned no photo for %r.", cleaned)
        return photos

    def pick(
        self,
        query: str,
        *,
        used_ids: Iterable[str] = (),
        seed: int = 0,
    ) -> UnsplashPhoto | None:
        """Choose a stable photo among the first results, avoiding duplicates."""
        photos = self.search(query)
        if not photos:
            return None
        used = {str(value) for value in used_ids}
        candidates = [photo for photo in photos if photo.id not in used]
        if not candidates:
            candidates = photos
        pool = candidates[: min(len(candidates), 10)]
        digest = hashlib.sha256(f"{query}|{seed}".encode("utf-8")).digest()
        return pool[digest[0] % len(pool)]

    def trigger_download(self, photo: UnsplashPhoto) -> bool:
        """Tell Unsplash that the photo was selected for publication."""
        if not self.enabled or not photo.download_location:
            return False
        request = Request(
            photo.download_location,
            headers=self._headers(accept="application/json"),
            method="GET",
        )
        try:
            with self._opener(request, timeout=self._timeout) as response:
                response.read()
        except HTTPError as exc:
            logger.warning(
                "Unsplash download tracking failed for photo %s (HTTP %s).",
                photo.id,
                exc.code,
            )
            return False
        except (URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            logger.warning(
                "Unsplash download tracking failed for photo %s (%s).",
                photo.id,
                reason,
            )
            return False
        logger.info("Unsplash download tracked for photo %s", photo.id)
        return True

    # -- internals ---------------------------------------------------------

    def _headers(self, accept: str) -> dict[str, str]:
        return {
            "Authorization": f"Client-ID {self._access_key}",
            "Accept": accept,
            "Accept-Version": "v1",
            "User-Agent": "aem-prototype-1",
        }

    def _request_json(self, url: str, context: str) -> dict[str, Any] | None:
        request = Request(
            url, headers=self._headers("application/json"), method="GET"
        )
        try:
            with self._opener(request, timeout=self._timeout) as response:
                raw_body = response.read()
        except HTTPError as exc:
            detail = f"HTTP {exc.code}"
            if exc.code in (401, 403):
                detail += " - check AEM_UNSPLASH_ACCESS_KEY"
            elif exc.code == 429:
                detail += " - Unsplash rate limit reached"
            logger.warning("Unsplash %s failed (%s).", context, detail)
            return None
        except (URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            logger.warning("Unsplash %s failed (%s).", context, reason)
            return None

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            logger.warning("Unsplash %s returned invalid JSON.", context)
            return None
        if not isinstance(payload, dict):
            logger.warning("Unsplash %s returned an unexpected payload.", context)
            return None
        return payload

    def _photo_from_payload(self, item: object) -> UnsplashPhoto | None:
        if not isinstance(item, dict):
            return None
        urls = item.get("urls")
        links = item.get("links")
        user = item.get("user")
        if not isinstance(urls, dict) or not isinstance(links, dict):
            return None
        if not isinstance(user, dict):
            user = {}
        user_links = user.get("links")
        if not isinstance(user_links, dict):
            user_links = {}

        photo_id = str(item.get("id") or "").strip()
        raw_url = str(urls.get("raw") or urls.get("full") or "").strip()
        if not photo_id or not raw_url:
            return None

        photographer = (
            str(user.get("name") or "").strip()
            or str(user.get("username") or "").strip()
            or "Unsplash contributor"
        )
        return UnsplashPhoto(
            id=photo_id,
            width=int(item.get("width") or 0),
            height=int(item.get("height") or 0),
            color=str(item.get("color") or "#e6ecfb"),
            description=str(item.get("description") or "").strip(),
            alt_description=str(item.get("alt_description") or "").strip(),
            raw_url=raw_url,
            page_url=str(links.get("html") or "").strip(),
            download_location=str(
                links.get("download_location") or ""
            ).strip(),
            photographer=photographer,
            photographer_username=str(user.get("username") or "").strip(),
            photographer_url=str(user_links.get("html") or "").strip(),
        )

    def _cache_path(
        self, query: str, orientation: str, per_page: int
    ) -> Path | None:
        if self._cache_dir is None:
            return None
        digest = hashlib.sha256(
            f"{query}|{orientation}|{per_page}".encode("utf-8")
        ).hexdigest()[:24]
        return self._cache_dir / "search" / f"{digest}.json"

    def _read_cache(
        self, query: str, orientation: str, per_page: int
    ) -> dict[str, Any] | None:
        path = self._cache_path(query, orientation, per_page)
        if path is None or not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            fetched_at = float(data["fetched_at"])
            payload = data["payload"]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        if time.time() - fetched_at > self._cache_ttl:
            return None
        return payload if isinstance(payload, dict) else None

    def _write_cache(
        self,
        query: str,
        orientation: str,
        per_page: int,
        payload: dict[str, Any],
    ) -> None:
        path = self._cache_path(query, orientation, per_page)
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(path.name + ".tmp")
            temporary.write_text(
                json.dumps(
                    {"fetched_at": time.time(), "payload": payload},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            temporary.replace(path)
        except OSError as exc:
            logger.warning("Could not cache Unsplash search results: %s", exc)
