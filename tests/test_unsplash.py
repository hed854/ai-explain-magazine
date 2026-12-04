from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError

from aem.unsplash import (
    UnsplashClient,
    build_query,
    with_utm,
)


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200):
        self._body = io.BytesIO(body)
        self._status = status

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> bool:
        return False

    def read(self) -> bytes:
        return self._body.read()

    def getcode(self) -> int:
        return self._status


class FakeOpener:
    def __init__(self, payload: object, error: Exception | None = None):
        self.payload = payload
        self.error = error
        self.requests: list[object] = []

    def __call__(self, request: object, timeout: float = 0):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return FakeResponse(json.dumps(self.payload).encode("utf-8"))


def photo_payload(photo_id: str = "abc123") -> dict[str, object]:
    return {
        "results": [
            {
                "id": photo_id,
                "width": 4000,
                "height": 3000,
                "color": "#336699",
                "description": "A test photograph",
                "alt_description": "A test scene",
                "urls": {
                    "raw": "https://images.unsplash.com/photo-1?ixid=xyz",
                    "full": "https://images.unsplash.com/photo-1",
                },
                "links": {
                    "html": "https://unsplash.com/photos/abc123",
                    "download_location": (
                        "https://api.unsplash.com/photos/abc123/download"
                    ),
                },
                "user": {
                    "name": "Ada Lens",
                    "username": "adalens",
                    "links": {"html": "https://unsplash.com/@adalens"},
                },
            }
        ]
    }


class QueryTests(unittest.TestCase):
    def test_build_query_filters_stopwords_and_limits_terms(self) -> None:
        query = build_query(
            "The Blackwell Epoch: Architecting AI Sovereignty",
            "nvidia blackwell",
            max_terms=4,
        )
        self.assertEqual(query, "Blackwell Epoch Architecting AI")

    def test_with_utm_preserves_existing_query(self) -> None:
        url = with_utm("https://unsplash.com/@ada?foo=bar")
        self.assertIn("foo=bar", url)
        self.assertIn("utm_source=aem_magazine", url)
        self.assertIn("utm_medium=referral", url)


class UnsplashClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)

    def test_search_uses_client_id_and_returns_photo(self) -> None:
        opener = FakeOpener(photo_payload())
        client = UnsplashClient(
            "test-key", cache_dir=self.root / "cache", opener=opener
        )
        photos = client.search("nvidia blackwell")
        self.assertEqual(len(photos), 1)
        photo = photos[0]
        self.assertEqual(photo.id, "abc123")
        self.assertEqual(photo.photographer, "Ada Lens")
        self.assertEqual(photo.color, "#336699")
        self.assertIn("ixid=xyz", photo.raw_url)
        self.assertIn("w=1600", photo.sized_url(1600))
        self.assertIn("1600w", photo.srcset((800, 1600)))

        request = opener.requests[0]
        self.assertEqual(
            request.get_header("Authorization"), "Client-ID test-key"
        )
        self.assertIn("query=nvidia+blackwell", request.full_url)

    def test_search_is_cached_per_query(self) -> None:
        opener = FakeOpener(photo_payload())
        client = UnsplashClient(
            "test-key", cache_dir=self.root / "cache", opener=opener
        )
        client.search("nvidia blackwell")
        client.search("nvidia blackwell")
        self.assertEqual(len(opener.requests), 1)
        self.assertTrue(
            any((self.root / "cache" / "search").iterdir())
        )

    def test_missing_key_never_calls_the_network(self) -> None:
        opener = FakeOpener(photo_payload())
        client = UnsplashClient("", opener=opener)
        self.assertEqual(client.search("anything"), [])
        self.assertEqual(opener.requests, [])

    def test_http_error_returns_no_photo(self) -> None:
        error = HTTPError(
            "https://api.unsplash.com",
            401,
            "Unauthorized",
            {},
            io.BytesIO(b""),
        )
        client = UnsplashClient(
            "bad-key", opener=FakeOpener({}, error=error)
        )
        self.assertEqual(client.search("anything"), [])

    def test_pick_is_stable_and_avoids_used_ids(self) -> None:
        two_photos = photo_payload()
        second = photo_payload("def456")["results"][0]
        two_photos["results"].append(second)  # type: ignore[index]
        client = UnsplashClient(
            "test-key", opener=FakeOpener(two_photos)
        )
        first = client.pick("nvidia blackwell", seed=1)
        repeat = client.pick("nvidia blackwell", seed=1)
        self.assertIsNotNone(first)
        self.assertEqual(first.id, repeat.id)

        other = client.pick(
            "nvidia blackwell", used_ids={first.id}, seed=1
        )
        self.assertIsNotNone(other)
        self.assertNotEqual(other.id, first.id)

    def test_pick_falls_back_when_all_photos_are_used(self) -> None:
        client = UnsplashClient("test-key", opener=FakeOpener(photo_payload()))
        photo = client.pick("nvidia", used_ids={"abc123"}, seed=1)
        self.assertIsNotNone(photo)
        self.assertEqual(photo.id, "abc123")

    def test_trigger_download_calls_the_download_endpoint(self) -> None:
        opener = FakeOpener(photo_payload())
        client = UnsplashClient("test-key", opener=opener)
        photo = client.search("nvidia")[0]
        opener.requests.clear()
        self.assertTrue(client.trigger_download(photo))
        self.assertEqual(len(opener.requests), 1)
        self.assertEqual(
            opener.requests[0].full_url,
            "https://api.unsplash.com/photos/abc123/download",
        )

    def test_invalid_payload_is_ignored(self) -> None:
        client = UnsplashClient(
            "test-key", opener=FakeOpener({"results": "nope"})
        )
        self.assertEqual(client.search("nvidia"), [])


if __name__ == "__main__":
    unittest.main()
