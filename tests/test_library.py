from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from aem.library import load_authors, load_formats, load_prompt_files


class LibraryTests(unittest.TestCase):
    def test_loads_non_empty_text_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "it-teacher.md").write_text(
                "technical voice\n", encoding="utf-8"
            )
            (directory / "golden-retriever.txt").write_text(
                "friendly voice\n", encoding="utf-8"
            )
            (directory / "empty.md").write_text("   \n", encoding="utf-8")
            (directory / "image.png").write_bytes(b"\x89PNG")
            (directory / "nested").mkdir()

            prompts = load_prompt_files(directory)
            self.assertEqual(
                prompts,
                {
                    "golden-retriever": "friendly voice",
                    "it-teacher": "technical voice",
                },
            )

            authors = load_authors(directory)
            self.assertEqual(authors["it-teacher"].name, "it-teacher")
            self.assertEqual(
                authors["it-teacher"].prompt, "technical voice"
            )

    def test_missing_directory_is_empty(self) -> None:
        self.assertEqual(load_formats(Path("does-not-exist")), {})

    def test_language_override_wins_and_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "it-teacher.md").write_text(
                "english technical voice", encoding="utf-8"
            )
            (directory / "detective.md").write_text(
                "english detective voice", encoding="utf-8"
            )
            (directory / "deep-dive.md").write_text(
                "english long form", encoding="utf-8"
            )
            (directory / "fr").mkdir()
            (directory / "fr" / "it-teacher.md").write_text(
                "voix technique française", encoding="utf-8"
            )
            (directory / "fr" / "deep-dive.md").write_text(
                "format long français", encoding="utf-8"
            )

            formats = load_formats(directory, language="fr")
            self.assertEqual(
                formats["deep-dive"].prompt, "format long français"
            )

            authors = load_authors(directory, language="fr")
            self.assertEqual(
                authors["it-teacher"].prompt, "voix technique française"
            )
            self.assertEqual(
                authors["detective"].prompt, "english detective voice"
            )

            english = load_authors(directory, language="en")
            self.assertEqual(
                english["it-teacher"].prompt, "english technical voice"
            )
            self.assertNotIn("voix technique", english["it-teacher"].prompt)


if __name__ == "__main__":
    unittest.main()
