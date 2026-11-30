from __future__ import annotations

import logging
import os
import unittest
from unittest.mock import patch

from aem.config import (
    DEFAULT_BASE_URL,
    Settings,
    _env_int,
    _env_log_level,
    normalize_base_url,
)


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

    def test_log_level_from_env(self) -> None:
        with patch.dict(os.environ, {"AEM_LOG_LEVEL": "debug"}):
            self.assertEqual(_env_log_level(), logging.DEBUG)
        with patch.dict(os.environ, {"AEM_LOG_LEVEL": "WARNING"}):
            self.assertEqual(_env_log_level(), logging.WARNING)

    def test_invalid_log_level(self) -> None:
        with patch.dict(os.environ, {"AEM_LOG_LEVEL": "LOUD"}):
            with self.assertRaises(ValueError):
                _env_log_level()

    def test_generation_settings_from_env(self) -> None:
        with patch.dict(
            os.environ,
            {
                "AEM_GENERATION_TIMEOUT": "3600",
                "AEM_GENERATION_RETRIES": "1",
            },
        ):
            settings = Settings.from_env()
        self.assertEqual(settings.generation_timeout, 3600.0)
        self.assertEqual(settings.generation_retries, 1)

    def test_generation_timeout_must_be_positive(self) -> None:
        with patch.dict(os.environ, {"AEM_GENERATION_TIMEOUT": "0"}):
            with self.assertRaises(ValueError):
                Settings.from_env()

    def test_generation_retries_must_not_be_negative(self) -> None:
        with patch.dict(os.environ, {"AEM_GENERATION_RETRIES": "-1"}):
            with self.assertRaises(ValueError):
                Settings.from_env()

    def test_env_int_rejects_non_numeric_values(self) -> None:
        with patch.dict(os.environ, {"AEM_GENERATION_RETRIES": "lots"}):
            with self.assertRaises(ValueError):
                _env_int("AEM_GENERATION_RETRIES")


if __name__ == "__main__":
    unittest.main()
