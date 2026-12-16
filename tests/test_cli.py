from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rich.console import Console

from aem.cli import (
    CliError,
    _collect_sources_with_editor,
    build_parser,
    cmd_new_issue,
)
from aem.db import Database
from aem.models import ArticleSource


class CliTests(unittest.TestCase):
    def test_parser_wires_dry_run(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["generate", "issue", "--dry-run"])
        self.assertTrue(args.dry_run)
        self.assertEqual(args.handler.__name__, "cmd_generate_issue")

        args = parser.parse_args(["generate", "issue"])
        self.assertFalse(args.dry_run)
        self.assertFalse(args.skip_check)

        args = parser.parse_args(["generate", "issue", "--skip-check"])
        self.assertTrue(args.skip_check)

    def test_parser_self_check(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["self-check", "--timeout", "2.5"])
        self.assertEqual(args.handler.__name__, "cmd_self_check")
        self.assertEqual(args.timeout, 2.5)

    def test_parser_wires_format_enable_disable(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            ["disable", "format", "--name", "terminology"]
        )
        self.assertEqual(args.handler.__name__, "cmd_disable_format")
        self.assertEqual(args.name, "terminology")

        args = parser.parse_args(["enable", "format"])
        self.assertEqual(args.handler.__name__, "cmd_enable_format")
        self.assertIsNone(args.name)

    def test_parser_wires_magazine_and_catalog_language(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["new", "magazine", "--language", "fr"])
        self.assertEqual(args.handler.__name__, "cmd_new_magazine")
        self.assertEqual(args.language, "fr")

        args = parser.parse_args(["new", "magazine"])
        self.assertIsNone(args.language)

        args = parser.parse_args(["list", "authors", "--language", "fr"])
        self.assertEqual(args.handler.__name__, "cmd_list_authors")
        self.assertEqual(args.language, "fr")

        args = parser.parse_args(["list", "formats", "--language", "fr"])
        self.assertEqual(args.handler.__name__, "cmd_list_formats")
        self.assertEqual(args.language, "fr")

    def test_parser_requires_objects(self) -> None:
        parser = build_parser()
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                parser.parse_args(["new"])

    def test_parser_wires_generate_html(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["generate", "html"])
        self.assertEqual(args.handler.__name__, "cmd_generate_html")
        self.assertFalse(args.no_images)
        self.assertFalse(args.refresh_images)
        self.assertIsNone(args.cover_query)
        self.assertFalse(args.open)

        args = parser.parse_args(
            [
                "generate",
                "html",
                "--no-images",
                "--refresh-images",
                "--cover-query",
                "quantum computing",
                "--open",
            ]
        )
        self.assertTrue(args.no_images)
        self.assertTrue(args.refresh_images)
        self.assertEqual(args.cover_query, "quantum computing")
        self.assertTrue(args.open)

VALID_SHEET = """\
articles:
  - keywords: [local-first, ai]
    urls:
      - https://example.com/a
  - keywords:
      - privacy
    urls: []
"""


def _console(buffer: io.StringIO) -> Console:
    return Console(file=buffer, force_terminal=False, width=200)


class CollectSourcesWithEditorTests(unittest.TestCase):
    def test_confirm_creates_sources_and_sheet_controls_count(self) -> None:
        buffer = io.StringIO()

        def fake_editor(path: Path) -> None:
            path.write_text(VALID_SHEET, encoding="utf-8")

        with patch(
            "aem.cli.edit_file_in_editor", side_effect=fake_editor
        ) as edit, patch("aem.cli.Prompt.ask", return_value="yes") as ask:
            sources = _collect_sources_with_editor(_console(buffer), 1)

        self.assertEqual(edit.call_count, 1)
        ask.assert_called_once()
        self.assertEqual(
            sources,
            [
                ArticleSource(
                    keywords=("local-first", "ai"),
                    urls=("https://example.com/a",),
                ),
                ArticleSource(keywords=("privacy",)),
            ],
        )
        output = buffer.getvalue()
        self.assertIn("Issue sources", output)
        self.assertIn("https://example.com/a", output)

    def test_edit_reopens_editor_and_returns_new_content(self) -> None:
        buffer = io.StringIO()
        sheets = iter(
            [
                "articles:\n  - keywords: [first]\n",
                "articles:\n  - keywords: [second]\n",
            ]
        )

        def fake_editor(path: Path) -> None:
            path.write_text(next(sheets), encoding="utf-8")

        with patch(
            "aem.cli.edit_file_in_editor", side_effect=fake_editor
        ) as edit, patch(
            "aem.cli.Prompt.ask", side_effect=["edit", "yes"]
        ):
            sources = _collect_sources_with_editor(_console(buffer), 1)

        self.assertEqual(edit.call_count, 2)
        self.assertEqual(
            sources, [ArticleSource(keywords=("second",))]
        )

    def test_invalid_sheet_can_be_reopened_then_confirmed(self) -> None:
        buffer = io.StringIO()
        sheets = iter(
            [
                "articles:\n  - keywords: []\n    urls: []\n",
                VALID_SHEET,
            ]
        )

        def fake_editor(path: Path) -> None:
            path.write_text(next(sheets), encoding="utf-8")

        with patch(
            "aem.cli.edit_file_in_editor", side_effect=fake_editor
        ) as edit, patch(
            "aem.cli.Prompt.ask", side_effect=["edit", "yes"]
        ):
            sources = _collect_sources_with_editor(_console(buffer), 2)

        self.assertEqual(edit.call_count, 2)
        self.assertEqual(len(sources), 2)
        self.assertIn("Sources sheet error", buffer.getvalue())
        self.assertIn(
            "needs at least one keyword or URL", buffer.getvalue()
        )

    def test_invalid_sheet_can_be_aborted(self) -> None:
        buffer = io.StringIO()

        def fake_editor(path: Path) -> None:
            path.write_text("not: valid: sheet\n", encoding="utf-8")

        with patch(
            "aem.cli.edit_file_in_editor", side_effect=fake_editor
        ) as edit, patch(
            "aem.cli.Prompt.ask", return_value="abort"
        ):
            sources = _collect_sources_with_editor(_console(buffer), 1)

        self.assertIsNone(sources)
        self.assertEqual(edit.call_count, 1)
        self.assertIn("Sources sheet error", buffer.getvalue())

    def test_no_discards_sources(self) -> None:
        buffer = io.StringIO()

        def fake_editor(path: Path) -> None:
            path.write_text(VALID_SHEET, encoding="utf-8")

        with patch(
            "aem.cli.edit_file_in_editor", side_effect=fake_editor
        ), patch("aem.cli.Prompt.ask", return_value="no"):
            sources = _collect_sources_with_editor(_console(buffer), 2)

        self.assertIsNone(sources)
        self.assertIn("Issue sources", buffer.getvalue())


class NewIssueSourcesFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary.name)
        self.db_path = self.root / "aem.db"
        magazine_dir = self.root / "library" / "test-magazine"
        magazine_dir.mkdir(parents=True)
        db = Database(self.db_path)
        self.magazine = db.create_magazine(
            "Test Magazine", "test-magazine", magazine_dir
        )
        db.close()

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def _run_new_issue(self, args: list[str]) -> str:
        parser = build_parser()
        parsed = parser.parse_args(["new", "issue", *args])
        buffer = io.StringIO()
        with patch(
            "aem.cli._open_app",
            side_effect=lambda: (None, Database(self.db_path)),
        ):
            code = cmd_new_issue(parsed, _console(buffer))
        self.assertEqual(code, 0)
        return buffer.getvalue()

    def test_sources_file_creates_issue_without_review(self) -> None:
        path = self.root / "sources.yaml"
        path.write_text(VALID_SHEET, encoding="utf-8")

        output = self._run_new_issue(
            ["--sources-file", str(path)]
        )

        self.assertIn("Issue #1 created", output)
        self.assertNotIn("Issue sources", output)
        db = Database(self.db_path)
        try:
            issues = db.list_issues(self.magazine.id)
            self.assertEqual(len(issues), 1)
            articles = db.list_articles(issues[0].id)
        finally:
            db.close()
        self.assertEqual(len(articles), 2)
        self.assertEqual(
            articles[0].input_keywords, ("local-first", "ai")
        )
        self.assertEqual(
            articles[0].input_urls, ("https://example.com/a",)
        )
        self.assertEqual(articles[1].input_keywords, ("privacy",))

    def test_sources_file_can_be_read_from_stdin(self) -> None:
        parser = build_parser()
        parsed = parser.parse_args(
            ["new", "issue", "--sources-file", "-"]
        )
        buffer = io.StringIO()
        with patch("aem.cli.sys.stdin", io.StringIO(VALID_SHEET)), patch(
            "aem.cli._open_app",
            side_effect=lambda: (None, Database(self.db_path)),
        ):
            code = cmd_new_issue(parsed, _console(buffer))
        self.assertEqual(code, 0)
        self.assertIn("Issue #1 created", buffer.getvalue())
        db = Database(self.db_path)
        try:
            self.assertEqual(
                len(db.list_issues(self.magazine.id)), 1
            )
        finally:
            db.close()

    def test_invalid_sources_file_creates_nothing(self) -> None:
        path = self.root / "sources.yaml"
        path.write_text(
            "articles:\n  - keywords: []\n    urls: []\n",
            encoding="utf-8",
        )
        parser = build_parser()
        parsed = parser.parse_args(
            ["new", "issue", "--sources-file", str(path)]
        )
        with patch(
            "aem.cli._open_app",
            side_effect=lambda: (None, Database(self.db_path)),
        ):
            with self.assertRaisesRegex(
                CliError, "Invalid sources file"
            ):
                cmd_new_issue(parsed, _console(io.StringIO()))
        db = Database(self.db_path)
        try:
            self.assertEqual(db.list_issues(self.magazine.id), [])
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
