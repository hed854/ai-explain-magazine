from __future__ import annotations

import random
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
    async def test_metadata_agent_is_a_pass_through_placeholder(self) -> None:
        request = MetadataRequest(
            task=ArticleTask(
                position=1,
                topic="Topic",
                keywords=("alpha",),
                author_name="it-teacher",
                format_name="terminology",
                prompt="Write an article.",
            ),
            draft="## Topic\n\nBody.",
            research="Some notes.",
        )

        result = await MetadataAgent().run(request)

        self.assertEqual(result.output, ArticleMetadata())
        self.assertEqual(MetadataAgent().name, "metadata")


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
