from __future__ import annotations

import logging
import os
import unittest
from unittest.mock import patch

from aem.config import (
    DEFAULT_BASE_URL,
    DEFAULT_RESEARCH_MAX_CHARS,
    DEFAULT_RESEARCH_TEMPERATURE,
    DEFAULT_RESEARCH_TIMEOUT,
    DEFAULT_UNSPLASH_TIMEOUT,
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

    def test_research_settings_from_env(self) -> None:
        with patch.dict(
            os.environ,
            {
                "AEM_RESEARCH_MODEL": "ibm/granite-research",
                "AEM_RESEARCH_TIMEOUT": "45",
                "AEM_RESEARCH_MAX_CHARS": "30000",
                "AEM_RESEARCH_TEMPERATURE": "0.2",
                "AEM_RESEARCH_ALLOW_LOCAL_URLS": "true",
            },
        ):
            settings = Settings.from_env()
        self.assertEqual(settings.research_model, "ibm/granite-research")
        self.assertEqual(settings.research_timeout, 45.0)
        self.assertEqual(settings.research_max_chars, 30000)
        self.assertEqual(settings.research_temperature, 0.2)
        self.assertTrue(settings.research_allow_local_urls)

    def test_research_defaults_to_interviewer_model(self) -> None:
        with patch.dict(
            os.environ,
            {
                "AEM_INTERVIEWER_MODEL": "ibm/granite-interviewer",
                "AEM_RESEARCH_MODEL": "",
            },
        ):
            settings = Settings.from_env()
        self.assertEqual(settings.research_model, "ibm/granite-interviewer")
        self.assertEqual(settings.research_timeout, DEFAULT_RESEARCH_TIMEOUT)
        self.assertEqual(settings.research_max_chars, DEFAULT_RESEARCH_MAX_CHARS)
        self.assertEqual(
            settings.research_temperature, DEFAULT_RESEARCH_TEMPERATURE
        )
        self.assertFalse(settings.research_allow_local_urls)

    def test_research_timeout_must_be_positive(self) -> None:
        with patch.dict(os.environ, {"AEM_RESEARCH_TIMEOUT": "0"}):
            with self.assertRaises(ValueError):
                Settings.from_env()

    def test_research_max_chars_must_be_positive(self) -> None:
        with patch.dict(os.environ, {"AEM_RESEARCH_MAX_CHARS": "0"}):
            with self.assertRaises(ValueError):
                Settings.from_env()

    def test_research_temperature_must_not_be_negative(self) -> None:
        with patch.dict(os.environ, {"AEM_RESEARCH_TEMPERATURE": "-1"}):
            with self.assertRaises(ValueError):
                Settings.from_env()

    def test_unsplash_settings_from_env(self) -> None:
        with patch.dict(
            os.environ,
            {
                "AEM_UNSPLASH_ACCESS_KEY": "  access-key  ",
                "AEM_UNSPLASH_TIMEOUT": "12.5",
                "AEM_UNSPLASH_CACHE_DIR": "cache/unsplash",
            },
        ):
            settings = Settings.from_env()
        self.assertEqual(settings.unsplash_access_key, "access-key")
        self.assertEqual(settings.unsplash_timeout, 12.5)
        self.assertTrue(
            str(settings.unsplash_cache_dir).endswith("cache\\unsplash")
            or str(settings.unsplash_cache_dir).endswith("cache/unsplash")
        )

    def test_unsplash_timeout_must_be_positive(self) -> None:
        with patch.dict(os.environ, {"AEM_UNSPLASH_TIMEOUT": "0"}):
            with self.assertRaises(ValueError):
                Settings.from_env()

    def test_unsplash_cache_dir_defaults_to_data_dir(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AEM_UNSPLASH_CACHE_DIR", None)
            settings = Settings.from_env()
        self.assertEqual(
            settings.resolved_unsplash_cache_dir,
            settings.data_dir / "cache" / "unsplash",
        )

    def test_unsplash_defaults(self) -> None:
        self.assertEqual(DEFAULT_UNSPLASH_TIMEOUT, 10.0)


if __name__ == "__main__":
    unittest.main()
