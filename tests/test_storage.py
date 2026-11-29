from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from aem.storage import (
    ensure_within,
    remove_tree,
    slugify,
    unique_slug,
    write_text_atomic,
)


class StorageTests(unittest.TestCase):
    def test_slugify(self) -> None:
        self.assertEqual(slugify("AI Explain Magazine"), "ai-explain-magazine")
        self.assertEqual(slugify("  Café & Co.  "), "cafe-co")
        self.assertEqual(slugify("!!!"), "magazine")

    def test_unique_slug(self) -> None:
        taken = {"ai-explain-magazine", "ai-explain-magazine-2"}
        self.assertEqual(
            unique_slug("ai-explain-magazine", taken.__contains__),
            "ai-explain-magazine-3",
        )
        self.assertEqual(unique_slug("new", taken.__contains__), "new")

    def test_remove_tree_is_restricted_to_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "library"
            root.mkdir()
            inside = root / "magazine"
            inside.mkdir()
            outside = Path(temporary) / "outside"
            outside.mkdir()

            remove_tree(inside, root)
            self.assertFalse(inside.exists())

            with self.assertRaises(ValueError):
                remove_tree(outside, root)
            self.assertTrue(outside.exists())

            with self.assertRaises(ValueError):
                ensure_within(root, root)
            with self.assertRaises(ValueError):
                remove_tree(root.parent, root)

    def test_write_text_atomic(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "nested" / "file.md"
            write_text_atomic(path, "hello\n")
            self.assertEqual(path.read_text(encoding="utf-8"), "hello\n")
            self.assertFalse((path.parent / "file.md.tmp").exists())


if __name__ == "__main__":
    unittest.main()
