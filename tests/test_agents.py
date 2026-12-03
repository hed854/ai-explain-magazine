from __future__ import annotations

import random
import tempfile
import unittest
from pathlib import Path

from aem.agents import (
    MapperError,
    MapperNotAgent,
    MetadataAgent,
    NotAgent,
    _model_settings,
    concatenate_articles,
)
from aem.config import Settings
from aem.db import Database
from aem.models import (
    ArticleMetadata,
    ArticleSourceView,
    ArticleTask,
    AssemblyRequest,
    Author,
    Format,
    GeneratedArticle,
    MetadataRequest,
    PlanRequest,
)


def _settings(**overrides) -> Settings:
    values = dict(
        data_dir=Path("data"),
        library_dir=Path("library"),
        authors_dir=Path("authors"),
        formats_dir=Path("formats"),
        db_path=Path("aem.db"),
        base_url="http://localhost:1234/v1",
        api_key="lm-studio",
        interviewer_model="interviewer",
        writer_model="writer",
    )
    values.update(overrides)
    return Settings(**values)


class ModelSettingsTests(unittest.TestCase):
    def test_generation_timeout_and_retries_are_forwarded(self) -> None:
        settings = _settings(
            temperature=0.4,
            generation_timeout=3600.0,
            generation_retries=0,
        )

        self.assertEqual(
            _model_settings(settings),
            {"temperature": 0.4, "timeout": 3600.0, "max_retries": 0},
        )

    def test_temperature_is_omitted_when_unset(self) -> None:
        settings = _settings()

        self.assertEqual(
            _model_settings(settings),
            {"timeout": 1800.0, "max_retries": 0},
        )


class NotAgentTests(unittest.IsolatedAsyncioTestCase):
    async def test_reducer_only_concatenates_articles(self) -> None:
        request = AssemblyRequest(
            magazine_name="Test Magazine",
            magazine_prompt="editorial line",
            issue_number=7,
            issue_title="The Issue",
            articles=(
                GeneratedArticle(
                    position=1,
                    topic="First",
                    author_name="it-teacher",
                    format_name="deep-dive",
                    markdown="## First\n\nBody one.\n",
                ),
                GeneratedArticle(
                    position=2,
                    topic="Second",
                    author_name="golden-retriever",
                    format_name="terminology",
                    markdown="## Second\n\nBody two.",
                ),
            ),
        )

        result = await NotAgent(concatenate_articles).run(request)

        self.assertEqual(
            result.output,
            "# Test Magazine - Issue #7\n\n"
            "## First\n\nBody one.\n\n## Second\n\nBody two.\n",
        )
        self.assertIn("Test Magazine", result.output)
        self.assertNotIn("The Issue", result.output)

    async def test_empty_article_list(self) -> None:
        request = AssemblyRequest(
            magazine_name="Test Magazine",
            magazine_prompt="",
            issue_number=1,
            issue_title="Empty",
            articles=(),
        )
        result = await NotAgent(concatenate_articles).run(request)
        self.assertEqual(result.output, "# Test Magazine - Issue #1\n")


class MetadataAgentTests(unittest.IsolatedAsyncioTestCase):
    def _task(
        self,
        author_name: str = "it-teacher",
        topic: str = "Topic",
    ) -> ArticleTask:
        return ArticleTask(
            position=1,
            topic=topic,
            keywords=("alpha",),
            author_name=author_name,
            format_name="terminology",
            prompt="Write an article.",
            author_prompt="A very technical writer who loves code.",
        )

    def _request(
        self,
        draft: str = "## Topic\n\nThe opening paragraph explains the idea.\n\nMore body text.",
        author_name: str = "it-teacher",
        topic: str = "Topic",
    ) -> MetadataRequest:
        return MetadataRequest(
            task=self._task(author_name=author_name, topic=topic),
            draft=draft,
            research="Some notes.",
        )

    async def test_deterministic_agent_extracts_title_lead_and_fallbacks(
        self,
    ) -> None:
        result = await MetadataAgent().run(self._request())

        metadata = result.output
        self.assertEqual(metadata.title, "Topic")
        self.assertEqual(
            metadata.lead, "The opening paragraph explains the idea."
        )
        self.assertRegex(
            metadata.author_display_name, r"^[A-Z][a-z'’-]+ [A-Z][a-z'’-]+$"
        )
        self.assertIn(metadata.author_display_name, metadata.author_blurb)
        self.assertNotIn("it-teacher", metadata.author_blurb.casefold())
        self.assertNotIn("it-teacher", metadata.author_display_name.casefold())
        self.assertEqual(metadata.subtitle, "A closer look at Topic")
        self.assertNotEqual(metadata, ArticleMetadata())

    async def test_same_author_gets_the_same_stable_byline(self) -> None:
        agent = MetadataAgent()

        first = await agent.run(self._request())
        second = await agent.run(
            MetadataRequest(
                task=self._task(topic="Other topic"),
                draft="## Other topic\n\nAnother opening paragraph.",
                research="",
            )
        )

        self.assertEqual(
            first.output.author_display_name,
            second.output.author_display_name,
        )
        self.assertEqual(
            first.output.author_blurb, second.output.author_blurb
        )

    async def test_bylines_are_unique_across_authors(self) -> None:
        agent = MetadataAgent()

        first = await agent.run(
            self._request(author_name="it-teacher", topic="First")
        )
        second = await agent.run(
            self._request(
                author_name="golden-retriever", topic="Second"
            )
        )

        self.assertNotEqual(
            first.output.author_display_name,
            second.output.author_display_name,
        )

    async def test_profiles_are_persisted_and_reloaded(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            db = Database(Path(temporary) / "aem.db")
            try:
                agent = MetadataAgent(db=db)
                first = await agent.run(self._request())

                stored = db.get_author_profile("it-teacher")
                self.assertIsNotNone(stored)
                self.assertEqual(
                    stored.display_name,
                    first.output.author_display_name,
                )
                self.assertEqual(
                    stored.blurb, first.output.author_blurb
                )

                reloaded = MetadataAgent(db=db)
                second = await reloaded.run(
                    MetadataRequest(
                        task=self._task(topic="Later topic"),
                        draft="## Later topic\n\nOpening.",
                        research="",
                    )
                )
                self.assertEqual(
                    second.output.author_display_name,
                    first.output.author_display_name,
                )
            finally:
                db.close()

    async def test_name_is_metadata(self) -> None:
        self.assertEqual(MetadataAgent().name, "metadata")


class ReducerBylineTests(unittest.IsolatedAsyncioTestCase):
    def _request(self, *articles: GeneratedArticle) -> AssemblyRequest:
        return AssemblyRequest(
            magazine_name="Test Magazine",
            magazine_prompt="editorial line",
            issue_number=7,
            issue_title="The Issue",
            articles=articles,
        )

    async def test_byline_and_blurb_are_rendered_without_duplicating_lead(
        self,
    ) -> None:
        metadata = ArticleMetadata(
            title="First",
            subtitle="An unused subtitle for later",
            lead="Body one.",
            author_display_name="Martin Keller",
            author_blurb=(
                "Martin Keller is a veteran technology writer."
            ),
        )
        article = GeneratedArticle(
            position=1,
            topic="First",
            author_name="it-teacher",
            format_name="deep-dive",
            markdown="## First\n\nBody one.\n\nMore text.",
            metadata=metadata,
        )

        result = await NotAgent(concatenate_articles).run(
            self._request(article)
        )

        self.assertEqual(
            result.output,
            "# Test Magazine - Issue #7\n\n"
            "## First\n\n"
            "*By Martin Keller*\n\n"
            "Martin Keller is a veteran technology writer.\n\n"
            "Body one.\n\n"
            "More text.\n",
        )
        self.assertEqual(result.output.count("Body one."), 1)

    async def test_subtitle_is_never_rendered(self) -> None:
        metadata = ArticleMetadata(
            title="First",
            subtitle="An unused subtitle for later",
            lead="Body one.",
            author_display_name="Martin Keller",
            author_blurb="Martin Keller is a veteran technology writer.",
        )
        article = GeneratedArticle(
            position=1,
            topic="First",
            author_name="it-teacher",
            format_name="deep-dive",
            markdown="## First\n\nBody one.",
            metadata=metadata,
        )

        result = await NotAgent(concatenate_articles).run(
            self._request(article)
        )

        self.assertNotIn("An unused subtitle", result.output)

    async def test_articles_without_metadata_are_unchanged(self) -> None:
        article = GeneratedArticle(
            position=1,
            topic="First",
            author_name="it-teacher",
            format_name="deep-dive",
            markdown="## First\n\nBody one.\n",
        )

        result = await NotAgent(concatenate_articles).run(
            self._request(article)
        )

        self.assertEqual(
            result.output,
            "# Test Magazine - Issue #7\n\n## First\n\nBody one.\n",
        )


class MapperNotAgentTests(unittest.IsolatedAsyncioTestCase):
    def _request(self, articles, formats):
        return PlanRequest(
            magazine_name="Test Magazine",
            magazine_prompt="",
            issue_number=1,
            articles=tuple(articles),
            authors=(Author("only-author", "voice"),),
            formats=tuple(formats),
        )

    async def test_formats_are_unique_and_authors_can_repeat(self) -> None:
        request = self._request(
            [
                ArticleSourceView(1, ("alpha", "beta"), ()),
                ArticleSourceView(2, (), ("https://example.com/path",)),
                ArticleSourceView(3, ("gamma",), ()),
            ],
            [
                Format("one", "format one"),
                Format("two", "format two"),
                Format("three", "format three"),
            ],
        )

        result = await MapperNotAgent(random.Random(0)).run(request)
        plan = result.output

        self.assertEqual([article.index for article in plan.articles], [1, 2, 3])
        formats = [article.format for article in plan.articles]
        self.assertEqual(len(formats), len(set(formats)))
        self.assertEqual(set(formats), {"one", "two", "three"})
        self.assertEqual(
            {article.author for article in plan.articles}, {"only-author"}
        )
        self.assertEqual(plan.articles[0].topic, "alpha")
        self.assertEqual(
            plan.articles[0].keywords, ["alpha", "beta"]
        )
        self.assertEqual(plan.articles[1].topic, "example.com")
        self.assertEqual(plan.articles[1].keywords, ["example.com"])

    async def test_too_many_articles_for_available_formats(self) -> None:
        request = self._request(
            [
                ArticleSourceView(1, ("a",), ()),
                ArticleSourceView(2, ("b",), ()),
                ArticleSourceView(3, ("c",), ()),
            ],
            [
                Format("one", "format one"),
                Format("two", "format two"),
            ],
        )

        with self.assertRaises(MapperError) as raised:
            await MapperNotAgent(random.Random(0)).run(request)

        self.assertIn("3 articles", str(raised.exception))
        self.assertIn("only 2 format prompt(s)", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
