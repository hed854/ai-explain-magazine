from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from aem.db import Database, utc_now
from aem.models import ArticlePlanUpdate, ArticleSource


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary.name)
        self.db = Database(self.root / "aem.db")

    def tearDown(self) -> None:
        self.db.close()
        self._temporary.cleanup()

    def _magazine(self):
        directory = self.root / "library" / "ai-explain-magazine"
        directory.mkdir(parents=True)
        return self.db.create_magazine(
            "AI Explain Magazine", "ai-explain-magazine", directory
        )

    def _issue(self, magazine):
        directory = magazine.directory / "001"
        directory.mkdir(parents=True)
        return self.db.create_issue(
            magazine.id,
            1,
            directory,
            [
                ArticleSource(keywords=("transformers", "attention")),
                ArticleSource(urls=("https://example.com/rag",)),
            ],
        )

    def test_migration_is_applied_once(self) -> None:
        self.assertEqual(self.db.schema_version, 1)
        self.db.close()
        self.db = Database(self.root / "aem.db")
        self.assertEqual(self.db.schema_version, 1)

    def test_magazine_roundtrip_and_case_insensitive_lookup(self) -> None:
        magazine = self._magazine()
        self.assertEqual(self.db.find_magazine("ai explain magazine"), magazine)
        self.assertIsNone(self.db.find_magazine("other"))
        self.assertTrue(self.db.slug_exists("ai-explain-magazine"))
        self.assertFalse(self.db.slug_exists("other"))
        self.assertEqual(self.db.list_magazines(), [magazine])

    def test_issue_articles_and_plan(self) -> None:
        magazine = self._magazine()
        issue = self._issue(magazine)
        self.assertEqual(self.db.next_issue_number(magazine.id), 2)

        articles = self.db.list_articles(issue.id)
        self.assertEqual(len(articles), 2)
        self.assertEqual(articles[0].input_keywords, ("transformers", "attention"))
        self.assertEqual(articles[0].input_urls, ())
        self.assertEqual(articles[1].input_urls, ("https://example.com/rag",))
        self.assertIsNone(articles[0].author_name)

        self.db.save_plan(
            issue.id,
            "Issue title",
            [
                ArticlePlanUpdate(
                    position=1,
                    topic="Attention is all you need",
                    keywords=("transformers", "attention", "LLM"),
                    author_name="it-teacher",
                    format_name="deep-dive",
                    prompt="PROMPT 1",
                ),
                ArticlePlanUpdate(
                    position=2,
                    topic="Retrieval augmented generation",
                    keywords=("rag",),
                    author_name="golden-retriever",
                    format_name="terminology",
                    prompt="PROMPT 2",
                ),
            ],
        )
        issue = self.db.get_issue(issue.id)
        assert issue is not None
        self.assertEqual(issue.title, "Issue title")
        articles = self.db.list_articles(issue.id)
        self.assertEqual(articles[0].prompt, "PROMPT 1")
        self.assertEqual(articles[0].author_name, "it-teacher")
        self.assertEqual(articles[0].format_name, "deep-dive")
        self.assertEqual(articles[1].keywords, ("rag",))

    def test_status_transitions(self) -> None:
        magazine = self._magazine()
        issue = self._issue(magazine)

        self.db.set_issue_status(issue.id, "generating")
        issue = self.db.get_issue(issue.id)
        assert issue is not None
        self.assertEqual(issue.status, "generating")
        self.assertIsNone(issue.generated_at)

        self.db.set_issue_status(issue.id, "generated")
        issue = self.db.get_issue(issue.id)
        assert issue is not None
        self.assertEqual(issue.status, "generated")
        self.assertIsNotNone(issue.generated_at)

        timestamp = utc_now()
        self.db.set_issue_status(issue.id, "generated", generated_at=timestamp)
        issue = self.db.get_issue(issue.id)
        assert issue is not None
        self.assertEqual(issue.generated_at, timestamp)

    def test_delete_magazine_cascades_to_issues_and_articles(self) -> None:
        magazine = self._magazine()
        issue = self._issue(magazine)

        self.assertEqual(self.db.count_issues(magazine.id), 1)
        self.db.delete_magazine(magazine.id)

        self.assertIsNone(self.db.get_magazine(magazine.id))
        self.assertIsNone(self.db.get_issue(issue.id))
        self.assertEqual(self.db.list_articles(issue.id), [])

    def test_article_requires_a_source(self) -> None:
        with self.assertRaises(ValueError):
            ArticleSource()


if __name__ == "__main__":
    unittest.main()
