from __future__ import annotations

import json
import logging
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from aem.config import Settings
from aem.self_check import (
    CheckStatus,
    check_html_templates,
    check_lm_studio,
    check_research_fetch,
    check_unsplash,
    run_self_check,
)


class SelfCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)
        (self.root / "authors").mkdir()
        (self.root / "authors" / "it-teacher.md").write_text(
            "technical voice", encoding="utf-8"
        )
        (self.root / "formats").mkdir()
        (self.root / "formats" / "deep-dive.md").write_text(
            "long form", encoding="utf-8"
        )

    def _server(self, payload: object, status: int = 200):
        body = (
            payload
            if isinstance(payload, bytes)
            else json.dumps(payload).encode("utf-8")
        )

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - http.server API
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, fmt: str, *args: object) -> None:
                return None

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}/v1"

    def _settings(self, base_url: str) -> Settings:
        data = self.root / "data"
        return Settings(
            data_dir=data,
            library_dir=data / "library",
            authors_dir=self.root / "authors",
            formats_dir=self.root / "formats",
            db_path=data / "aem.db",
            base_url=base_url,
            api_key="test-key",
            interviewer_model="ibm/granite",
            writer_model="google/gemma",
            metadata_model="ibm/granite-4-h-tiny",
            research_model="ibm/granite",
            temperature=0.0,
            check_timeout=2.0,
            log_level=logging.INFO,
        )

    def test_all_models_available(self) -> None:
        base_url = self._server(
            {
                "data": [
                    {"id": "ibm/granite"},
                    {"id": "google/gemma"},
                    {"id": "ibm/granite-4-h-tiny"},
                ]
            }
        )
        results = check_lm_studio(self._settings(base_url))

        self.assertEqual(len(results), 6)
        self.assertTrue(
            all(result.status is CheckStatus.OK for result in results)
        )
        self.assertEqual(
            [result.name for result in results],
            [
                "LM Studio endpoint",
                "Available models",
                "Interviewer model",
                "Writer model",
                "Metadata model",
                "Research model",
            ],
        )

    def test_missing_model_is_a_warning(self) -> None:
        base_url = self._server({"data": [{"id": "ibm/granite"}]})
        results = check_lm_studio(self._settings(base_url))
        by_name = {result.name: result for result in results}

        self.assertIs(by_name["Interviewer model"].status, CheckStatus.OK)
        self.assertIs(by_name["Writer model"].status, CheckStatus.WARNING)
        self.assertIs(by_name["Metadata model"].status, CheckStatus.WARNING)
        self.assertIn("google/gemma", by_name["Writer model"].detail)

    def test_api_error_payload_is_an_error(self) -> None:
        base_url = self._server(
            {"error": "Unexpected endpoint or method. (GET /models)"}
        )
        results = check_lm_studio(self._settings(base_url))

        self.assertEqual(len(results), 1)
        self.assertIs(results[0].status, CheckStatus.ERROR)
        self.assertIn("Unexpected endpoint", results[0].detail)
        self.assertIn("/v1", results[0].detail)

    def test_unauthorized_is_an_error(self) -> None:
        base_url = self._server({"error": "unauthorized"}, status=401)
        results = check_lm_studio(self._settings(base_url))

        self.assertEqual(len(results), 1)
        self.assertIs(results[0].status, CheckStatus.ERROR)
        self.assertIn("AEM_API_KEY", results[0].detail)

    def test_unreachable_endpoint_is_an_error(self) -> None:
        settings = self._settings("http://127.0.0.1:1/v1")
        with patch(
            "aem.self_check.urllib.request.urlopen",
            side_effect=URLError("connection refused"),
        ):
            results = check_lm_studio(settings)

        self.assertEqual(len(results), 1)
        self.assertIs(results[0].status, CheckStatus.ERROR)
        self.assertIn("Cannot reach", results[0].detail)
        self.assertIn("AEM_BASE_URL", results[0].detail)

    def test_invalid_json_is_a_warning(self) -> None:
        base_url = self._server(b"not json")
        results = check_lm_studio(self._settings(base_url))

        self.assertEqual(len(results), 2)
        self.assertIs(results[0].status, CheckStatus.OK)
        self.assertIs(results[1].status, CheckStatus.WARNING)
        self.assertIn("did not return valid JSON", results[1].detail)

    def test_full_report_passes_with_catalogs_and_database(self) -> None:
        base_url = self._server(
            {"data": [{"id": "ibm/granite"}, {"id": "google/gemma"}]}
        )
        report = run_self_check(self._settings(base_url))

        self.assertTrue(report.ok)
        self.assertEqual(report.errors, ())
        names = [result.name for result in report.results]
        self.assertIn("Author prompts", names)
        self.assertIn("Format prompts", names)
        self.assertIn("Database", names)

    def test_html_templates_are_present(self) -> None:
        result = check_html_templates()
        self.assertIs(result.status, CheckStatus.OK)
        self.assertIn("issue.css", result.detail)
        self.assertIn("mermaid.min.js", result.detail)

    def test_research_fetch_dependency_is_available(self) -> None:
        result = check_research_fetch()
        self.assertIs(result.status, CheckStatus.OK)
        self.assertIn("web-fetch", result.detail)

    def test_unsplash_without_key_is_a_warning(self) -> None:
        settings = self._settings("http://127.0.0.1:1/v1")
        results = check_unsplash(settings)
        self.assertEqual(len(results), 1)
        self.assertIs(results[0].status, CheckStatus.WARNING)
        self.assertIn("AEM_UNSPLASH_ACCESS_KEY", results[0].detail)

    def test_unsplash_unreachable_is_a_warning(self) -> None:
        settings = self._settings("http://127.0.0.1:1/v1")
        settings = Settings(
            **{
                **settings.__dict__,
                "unsplash_access_key": "test-key",
            }
        )
        with patch(
            "aem.self_check.urllib.request.urlopen",
            side_effect=URLError("connection refused"),
        ):
            results = check_unsplash(settings)
        self.assertEqual(len(results), 1)
        self.assertIs(results[0].status, CheckStatus.WARNING)
        self.assertIn("Cannot reach Unsplash", results[0].detail)


if __name__ == "__main__":
    unittest.main()
