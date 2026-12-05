from __future__ import annotations

import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from aem.db import Database, utc_now
from aem.models import (
    ArticleMetadata,
    ArticlePlanUpdate,
    ArticleSource,
    AuthorProfile,
)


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
        self.assertEqual(self.db.schema_version, 5)
        self.db.close()
        self.db = Database(self.root / "aem.db")
        self.assertEqual(self.db.schema_version, 5)

    def test_magazine_roundtrip_and_case_insensitive_lookup(self) -> None:
        magazine = self._magazine()
        self.assertEqual(self.db.find_magazine("ai explain magazine"), magazine)
        self.assertIsNone(self.db.find_magazine("other"))
        self.assertTrue(self.db.slug_exists("ai-explain-magazine"))
        self.assertFalse(self.db.slug_exists("other"))
        self.assertEqual(self.db.list_magazines(), [magazine])

    def test_magazine_language_defaults_and_roundtrips(self) -> None:
        magazine = self._magazine()
        self.assertEqual(magazine.language, "en")

        fr_directory = self.root / "library" / "magazine-fr"
        fr_directory.mkdir(parents=True)
        french = self.db.create_magazine(
            "Magazine FR", "magazine-fr", fr_directory, language="fr"
        )
        self.assertEqual(french.language, "fr")
        self.assertEqual(
            self.db.get_magazine(french.id).language, "fr"
        )
        self.assertEqual(
            self.db.find_magazine("Magazine FR").language_name, "French"
        )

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

    def _profile(self, author_key: str = "it-teacher") -> AuthorProfile:
        return AuthorProfile(
            author_key=author_key,
            display_name="Martin Keller",
            blurb="Martin Keller writes about technology.",
            prompt_hash="hash",
            model="ibm/granite-4-h-tiny",
            created_at=utc_now(),
            sex="male",
            portrait="data/authors/it-teacher-01.png",
        )

    def test_author_profile_roundtrip_and_upsert(self) -> None:
        profile = self._profile()
        self.assertIsNone(self.db.get_author_profile("it-teacher"))
        self.db.upsert_author_profile(profile)

        self.assertEqual(self.db.get_author_profile("it-teacher"), profile)
        self.assertEqual(self.db.list_author_profiles(), [profile])

        updated = replace(profile, blurb="Martin Keller rewrote his bio.")
        self.db.upsert_author_profile(updated)
        self.assertEqual(self.db.get_author_profile("it-teacher"), updated)
        self.assertEqual(len(self.db.list_author_profiles()), 1)

    def test_author_profile_display_names_are_unique(self) -> None:
        self.db.upsert_author_profile(self._profile("it-teacher"))
        clash = self._profile("detective")

        with self.assertRaises(sqlite3.IntegrityError):
            self.db.upsert_author_profile(clash)

    def test_article_metadata_roundtrip_and_upsert(self) -> None:
        magazine = self._magazine()
        issue = self._issue(magazine)
        article_id = self.db.list_articles(issue.id)[0].id
        metadata = ArticleMetadata(
            title="Attention is all you need",
            subtitle="Inside the transformer boom",
            lead="The opening paragraph explains the idea.",
            author_display_name="Martin Keller",
            author_blurb="Martin Keller writes about technology.",
            author_portrait="data/authors/it-teacher-01.png",
        )

        self.assertIsNone(self.db.get_article_metadata(article_id))
        self.db.save_article_metadata(article_id, metadata)
        self.assertEqual(self.db.get_article_metadata(article_id), metadata)

        updated = replace(metadata, subtitle="A different deck")
        self.db.save_article_metadata(article_id, updated)
        self.assertEqual(self.db.get_article_metadata(article_id), updated)

    def test_disabled_formats_roundtrip_and_are_case_insensitive(self) -> None:
        self.assertFalse(self.db.is_format_disabled("terminology"))
        self.db.disable_format("terminology")
        self.assertTrue(self.db.is_format_disabled("TERMINOLOGY"))
        self.assertEqual(self.db.disabled_format_names(), {"terminology"})
        self.assertIn("terminology", self.db.list_disabled_formats())

        self.db.disable_format("terminology")
        self.assertEqual(len(self.db.list_disabled_formats()), 1)

        self.db.enable_format("TERMINOLOGY")
        self.assertFalse(self.db.is_format_disabled("terminology"))
        self.assertEqual(self.db.disabled_format_names(), set())
        self.assertEqual(self.db.list_disabled_formats(), {})

        self.db.enable_format("terminology")

    def test_article_metadata_cascades_but_profiles_survive(self) -> None:
        magazine = self._magazine()
        issue = self._issue(magazine)
        article_id = self.db.list_articles(issue.id)[0].id
        self.db.save_article_metadata(
            article_id,
            ArticleMetadata(title="T", lead="L"),
        )
        self.db.upsert_author_profile(self._profile())

        self.db.delete_issue(issue.id)

        self.assertIsNone(self.db.get_article_metadata(article_id))
        self.assertEqual(
            self.db.get_author_profile("it-teacher"), self._profile()
        )

        self.db.delete_magazine(magazine.id)
        self.assertEqual(
            self.db.get_author_profile("it-teacher"), self._profile()
        )


if __name__ == "__main__":
    unittest.main()
