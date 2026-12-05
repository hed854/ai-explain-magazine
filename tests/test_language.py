from __future__ import annotations

import unittest

from aem.language import (
    DEFAULT_LANGUAGE,
    article_language_directive,
    language_name,
    localize,
    metadata_language_directive,
    normalize_language,
)


class LanguageTests(unittest.TestCase):
    def test_default_is_english(self) -> None:
        self.assertEqual(DEFAULT_LANGUAGE, "en")
        self.assertEqual(normalize_language(None), "en")
        self.assertEqual(normalize_language(""), "en")

    def test_aliases_are_normalized(self) -> None:
        for value in ("en", "English", "ENG"):
            self.assertEqual(normalize_language(value), "en")
        for value in ("fr", "French", "français", "Francais"):
            self.assertEqual(normalize_language(value), "fr")

    def test_unknown_language_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            normalize_language("de")

    def test_display_names_and_localization(self) -> None:
        self.assertEqual(language_name("fr"), "French")
        self.assertEqual(localize("en", "By", "Par"), "By")
        self.assertEqual(localize("fr", "By", "Par"), "Par")

    def test_prompt_directives(self) -> None:
        self.assertIn("English", article_language_directive("en"))
        self.assertIn("French", article_language_directive("fr"))
        self.assertIn("English", metadata_language_directive("en"))
        self.assertIn("French", metadata_language_directive("fr"))


if __name__ == "__main__":
    unittest.main()
