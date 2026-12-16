from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from aem.models import ArticleSource
from aem.sources import (
    SourceSheetError,
    build_source_template,
    edit_file_in_editor,
    editor_command,
    parse_sources_sheet,
)


class ParseSourcesSheetTests(unittest.TestCase):
    def test_parses_block_and_inline_lists(self) -> None:
        sources = parse_sources_sheet(
            """
articles:
  - keywords:
      - local-first
      - ai
    urls:
      - https://example.com/a,b?x=1#fragment
  - keywords: [privacy, "no", 2026-12-16]
    urls: []
  - urls:
      - https://example.org/report
"""
        )
        self.assertEqual(
            sources,
            [
                ArticleSource(
                    keywords=("local-first", "ai"),
                    urls=("https://example.com/a,b?x=1#fragment",),
                ),
                ArticleSource(
                    keywords=("privacy", "no", "2026-12-16"),
                ),
                ArticleSource(urls=("https://example.org/report",)),
            ],
        )

    def test_trims_and_dedupes_preserving_order(self) -> None:
        sources = parse_sources_sheet(
            """
articles:
  - keywords:
      - "  alpha  "
      - beta
      - alpha
      - ""
    urls:
      - " https://example.com/a "
      - https://example.com/a
"""
        )
        self.assertEqual(
            sources[0],
            ArticleSource(
                keywords=("alpha", "beta"),
                urls=("https://example.com/a",),
            ),
        )

    def test_template_contains_requested_article_blocks(self) -> None:
        template = build_source_template(3)
        self.assertEqual(template.count("keywords: []"), 3)
        self.assertEqual(template.count("urls: []"), 3)
        self.assertIn("articles:\n", template)

    def test_untouched_template_fails_on_first_blank_article(self) -> None:
        with self.assertRaisesRegex(
            SourceSheetError,
            r"Article 1 needs at least one keyword or URL",
        ):
            parse_sources_sheet(build_source_template(2))

    def test_rejects_invalid_sheets(self) -> None:
        cases = {
            "empty": "",
            "not a mapping": "- alpha\n- beta\n",
            "unknown top-level field": "topic: ai\narticles: []\n",
            "missing articles": "{}\n",
            "articles not a list": "articles: nope\n",
            "no articles": "articles: []\n",
            "article not a mapping": "articles:\n  - nope\n",
            "unknown article field": (
                "articles:\n  - keywords: [ai]\n    title: Hello\n"
            ),
            "keywords not a list": (
                "articles:\n  - keywords: ai\n"
            ),
            "urls not a list": (
                "articles:\n  - urls: https://example.com\n"
            ),
            "nested list item": (
                "articles:\n  - keywords:\n      - [ai]\n"
            ),
            "blank article": (
                "articles:\n  - keywords: []\n    urls: []\n"
            ),
        }
        expected = {
            "empty": "empty",
            "not a mapping": "must be a mapping",
            "unknown top-level field": "Unknown top-level field",
            "missing articles": "Missing required field 'articles'",
            "articles not a list": "'articles' must be a list",
            "no articles": "At least one article",
            "article not a mapping": "Article 1 must be a mapping",
            "unknown article field": "Article 1: unknown field",
            "keywords not a list": "Article 1: 'keywords' must be a YAML list",
            "urls not a list": "Article 1: 'urls' must be a YAML list",
            "nested list item": "Article 1: 'keywords' item 1 must be a string",
            "blank article": "Article 1 needs at least one keyword or URL",
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                with self.assertRaisesRegex(SourceSheetError, expected[name]):
                    parse_sources_sheet(text)

    def test_yaml_syntax_error_reports_line(self) -> None:
        with self.assertRaisesRegex(
            SourceSheetError,
            r"Invalid YAML at line 3",
        ):
            parse_sources_sheet("articles:\n  - keywords: [unclosed\n")


class EditorCommandTests(unittest.TestCase):
    def test_prefers_visual_over_editor(self) -> None:
        with patch.dict(
            os.environ,
            {"VISUAL": "code --wait", "EDITOR": "nano"},
            clear=True,
        ):
            self.assertEqual(editor_command(), ["code", "--wait"])

    def test_falls_back_to_editor(self) -> None:
        with patch.dict(os.environ, {"EDITOR": "code --wait"}, clear=True):
            self.assertEqual(editor_command(), ["code", "--wait"])

    def test_platform_fallback_without_environment(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            expected = ["notepad"] if os.name == "nt" else ["vi"]
            self.assertEqual(editor_command(), expected)

    def test_edit_file_in_editor_passes_path(self) -> None:
        path = Path("sources.yaml")
        with patch.dict(
            os.environ, {"VISUAL": "code --wait"}, clear=True
        ):
            with patch("aem.sources.subprocess.run") as run:
                edit_file_in_editor(path)
        run.assert_called_once_with(
            ["code", "--wait", "sources.yaml"], check=False
        )

    def test_edit_file_reports_missing_editor(self) -> None:
        with patch.dict(
            os.environ, {"VISUAL": "missing-editor"}, clear=True
        ):
            with patch(
                "aem.sources.subprocess.run",
                side_effect=FileNotFoundError("not found"),
            ):
                with self.assertRaisesRegex(
                    SourceSheetError, "Could not start editor"
                ):
                    edit_file_in_editor(Path("sources.yaml"))


if __name__ == "__main__":
    unittest.main()
