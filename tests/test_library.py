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


if __name__ == "__main__":
    unittest.main()
