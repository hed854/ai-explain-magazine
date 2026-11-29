from __future__ import annotations

import unittest

from aem.config import DEFAULT_BASE_URL, normalize_base_url


class ConfigTests(unittest.TestCase):
    def test_base_url_without_path_gets_v1(self) -> None:
        self.assertEqual(
            normalize_base_url("http://localhost:1234"),
            "http://localhost:1234/v1",
        )
        self.assertEqual(
            normalize_base_url("http://localhost:1234/"),
            "http://localhost:1234/v1",
        )

    def test_existing_path_is_preserved(self) -> None:
        self.assertEqual(
            normalize_base_url("http://localhost:1234/v1"),
            "http://localhost:1234/v1",
        )
        self.assertEqual(
            normalize_base_url("http://localhost:1234/api/v1/"),
            "http://localhost:1234/api/v1",
        )

    def test_missing_scheme_gets_http(self) -> None:
        self.assertEqual(
            normalize_base_url("localhost:1234"),
            "http://localhost:1234/v1",
        )

    def test_empty_url_falls_back_to_default(self) -> None:
        self.assertEqual(normalize_base_url("   "), DEFAULT_BASE_URL)


if __name__ == "__main__":
    unittest.main()
