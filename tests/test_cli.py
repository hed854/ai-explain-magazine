from __future__ import annotations

import contextlib
import io
import unittest

from aem.cli import _split_list, build_parser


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

    def test_split_list(self) -> None:
        self.assertEqual(
            _split_list("alpha, beta; alpha\ngamma"),
            ["alpha", "beta", "gamma"],
        )
        self.assertEqual(_split_list("   "), [])


if __name__ == "__main__":
    unittest.main()
