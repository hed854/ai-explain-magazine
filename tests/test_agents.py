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
    _clean_markdown,
    _model_settings,
    _write_prompt,
    concatenate_articles,
)
from aem.config import Settings
from aem.db import Database, utc_now
from aem.models import (
    ArticleMetadata,
    ArticleSourceView,
    ArticleTask,
    AssemblyRequest,
    Author,
    AuthorProfile,
    Format,
    GeneratedArticle,
    MetadataRequest,
    PlanRequest,
    WriteRequest,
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


class WritePromptTests(unittest.TestCase):
    def _request(self, language: str = "en") -> WriteRequest:
        return WriteRequest(
            task=ArticleTask(
                position=1,
                topic="Topic",
                keywords=("alpha",),
                author_name="it-teacher",
                format_name="terminology",
                prompt="Base prompt.",
                language=language,
            ),
            language=language,
        )

    def test_french_write_prompt_adds_language_reminder(self) -> None:
        prompt = _write_prompt(self._request("fr"))
        self.assertIn("write the entire article in French", prompt)

    def test_english_write_prompt_is_unchanged(self) -> None:
        self.assertEqual(_write_prompt(self._request("en")), "Base prompt.")

    def test_research_notes_stay_after_the_language_reminder(self) -> None:
        request = WriteRequest(
            task=self._request("fr").task,
            research="Research notes.",
            language="fr",
        )
        prompt = _write_prompt(request)
        self.assertLess(
            prompt.index("write the entire article in French"),
            prompt.index("Research notes."),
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

    async def test_glued_code_fences_are_split_onto_own_lines(self) -> None:
        request = AssemblyRequest(
            magazine_name="Test Magazine",
            magazine_prompt="",
            issue_number=3,
            issue_title="Fences",
            articles=(
                GeneratedArticle(
                    position=1,
                    topic="Fences",
                    author_name="it-teacher",
                    format_name="deep-dive",
                    markdown=(
                        "## First\n\n"
                        "Text before the diagram.```mermaid\n"
                        "flowchart TD\n"
                        "    A --> B\n"
                        "```### Next Heading\n\n"
                        "Following paragraph."
                    ),
                ),
            ),
        )

        result = await NotAgent(concatenate_articles).run(request)

        self.assertEqual(
            result.output,
            "# Test Magazine - Issue #3\n\n"
            "## First\n\n"
            "Text before the diagram.\n\n"
            "```mermaid\n"
            "flowchart TD\n"
            "    A --> B\n"
            "```\n\n"
            "### Next Heading\n\n"
            "Following paragraph.\n",
        )

    async def test_single_line_glued_code_fence_is_split(self) -> None:
        request = AssemblyRequest(
            magazine_name="Test Magazine",
            magazine_prompt="",
            issue_number=3,
            issue_title="Fences",
            articles=(
                GeneratedArticle(
                    position=1,
                    topic="Fences",
                    author_name="it-teacher",
                    format_name="deep-dive",
                    markdown=(
                        "## First\n\n"
                        "blah blah``` a mermaid thing```tail text."
                    ),
                ),
            ),
        )

        result = await NotAgent(concatenate_articles).run(request)

        self.assertIn(
            "blah blah\n\n```\na mermaid thing\n```\n\ntail text.",
            result.output,
        )

    async def test_well_formed_code_fences_are_unchanged(self) -> None:
        markdown = (
            "## First\n\n"
            "Intro paragraph.\n\n"
            "```python\nprint('x')\n```\n\n"
            "Closing paragraph."
        )
        request = AssemblyRequest(
            magazine_name="Test Magazine",
            magazine_prompt="",
            issue_number=3,
            issue_title="Fences",
            articles=(
                GeneratedArticle(
                    position=1,
                    topic="Fences",
                    author_name="it-teacher",
                    format_name="deep-dive",
                    markdown=markdown,
                ),
            ),
        )

        result = await NotAgent(concatenate_articles).run(request)

        self.assertIn(markdown, result.output)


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
        language: str = "en",
    ) -> MetadataRequest:
        return MetadataRequest(
            task=self._task(author_name=author_name, topic=topic),
            draft=draft,
            research="Some notes.",
            language=language,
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
        self.assertIn("Topic", metadata.author_blurb)
        self.assertNotIn("it-teacher", metadata.author_blurb.casefold())
        self.assertNotIn("it-teacher", metadata.author_display_name.casefold())
        self.assertEqual(metadata.subtitle, "A closer look at Topic")
        self.assertRegex(
            metadata.author_portrait,
            r"it-teacher-0[12]\.png$",
        )
        self.assertNotEqual(metadata, ArticleMetadata())

    async def test_same_author_keeps_byline_but_blurb_is_article_specific(
        self,
    ) -> None:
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
        self.assertNotEqual(
            first.output.author_blurb, second.output.author_blurb
        )
        self.assertIn("Other topic", second.output.author_blurb)
        self.assertEqual(
            first.output.author_portrait, second.output.author_portrait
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
                self.assertEqual(stored.blurb, "")
                self.assertIn(stored.sex, {"male", "female"})
                self.assertRegex(
                    stored.portrait, r"it-teacher-0[12]\.png$"
                )
                self.assertEqual(
                    stored.portrait, first.output.author_portrait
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
                self.assertNotEqual(
                    second.output.author_blurb,
                    first.output.author_blurb,
                )
            finally:
                db.close()

    async def test_legacy_profile_gets_sex_and_portrait(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            db = Database(Path(temporary) / "aem.db")
            try:
                db.upsert_author_profile(
                    AuthorProfile(
                        author_key="it-teacher",
                        display_name="Martin Keller",
                        blurb="",
                        prompt_hash="legacy",
                        model="fallback",
                        created_at=utc_now(),
                    )
                )
                result = await MetadataAgent(db=db).run(self._request())
                stored = db.get_author_profile("it-teacher")
                self.assertIsNotNone(stored)
                self.assertEqual(stored.sex, "male")
                self.assertTrue(
                    stored.portrait.endswith("it-teacher-01.png")
                )
                self.assertEqual(
                    result.output.author_portrait, stored.portrait
                )
            finally:
                db.close()

    async def test_name_is_metadata(self) -> None:
        self.assertEqual(MetadataAgent().name, "metadata")

    async def test_french_fallbacks_are_localized(self) -> None:
        result = await MetadataAgent().run(
            self._request(language="fr")
        )

        metadata = result.output
        self.assertEqual(
            metadata.subtitle, "Un regard plus attentif sur Topic"
        )
        self.assertIn(metadata.author_display_name, metadata.author_blurb)
        self.assertIn("est ", metadata.author_blurb)
        self.assertIn("Cet article examine Topic", metadata.author_blurb)


class ReducerBylineTests(unittest.IsolatedAsyncioTestCase):
    def _request(
        self, *articles: GeneratedArticle, language: str = "en"
    ) -> AssemblyRequest:
        return AssemblyRequest(
            magazine_name="Test Magazine",
            magazine_prompt="editorial line",
            issue_number=7,
            issue_title="The Issue",
            articles=articles,
            language=language,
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

    async def test_portrait_uses_issue_relative_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            issue_dir = root / "data" / "library" / "mag" / "001"
            portrait = root / "data" / "authors" / "detective-01.png"
            metadata = ArticleMetadata(
                title="First",
                author_display_name="Martin Keller",
                author_blurb=(
                    "Martin Keller is a veteran technology writer."
                ),
                author_portrait=str(portrait),
            )
            article = GeneratedArticle(
                position=1,
                topic="First",
                author_name="detective",
                format_name="deep-dive",
                markdown="## First\n\nBody one.",
                metadata=metadata,
            )
            request = AssemblyRequest(
                magazine_name="Test Magazine",
                magazine_prompt="editorial line",
                issue_number=7,
                issue_title="The Issue",
                articles=(article,),
                issue_directory=issue_dir,
            )

            result = await NotAgent(concatenate_articles).run(request)

            self.assertIn(
                "![Portrait of Martin Keller]"
                "(<../../../authors/detective-01.png>)",
                result.output,
            )
            self.assertIn("*By Martin Keller*", result.output)

    async def test_interview_journalist_tag_becomes_author_byline(self) -> None:
        metadata = ArticleMetadata(
            title="Interview of a local-model researcher",
            author_display_name="Bruno Petrova",
            author_blurb=(
                "Bruno Petrova has spent more than two decades covering "
                "high-performance computing."
            ),
        )
        article = GeneratedArticle(
            position=1,
            topic="local models",
            author_name="it-teacher",
            format_name="interview",
            markdown=(
                "## Interview of a local-model researcher\n\n"
                "Dr. Maya Chen is a systems researcher who repairs old\n"
                "workstations in her spare time.\n\n"
                "**Journalist:** What is a local model?\n\n"
                "**Dr. Maya Chen:** A model that runs on your machine.\n\n"
                "## Journalist: An old-style heading\n\n"
                "```text\n"
                "**Journalist:** this is code, not a speaker\n"
                "```"
            ),
            metadata=metadata,
        )

        result = await NotAgent(concatenate_articles).run(
            self._request(article)
        )

        self.assertIn("**Bruno Petrova:**", result.output)
        self.assertNotIn("**Journalist:**", result.output.split("```")[0])
        self.assertNotIn("## Journalist:", result.output)
        self.assertIn("**Dr. Maya Chen:**", result.output)
        self.assertIn("Dr. Maya Chen is a systems researcher", result.output)
        self.assertIn(
            "**Journalist:** this is code, not a speaker", result.output
        )

    async def test_html_is_stripped_when_rendering_metadata(self) -> None:
        metadata = ArticleMetadata(
            title="First",
            author_display_name="Bruno Petrova",
            author_blurb=(
                "<p>brunopetrova</p><p>Bruno Petrova has spent more than "
                "two decades covering high-performance computing.</p>"
            ),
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

        self.assertNotIn("<p>", result.output)
        self.assertNotIn("brunopetrova", result.output.casefold())
        self.assertIn("*By Bruno Petrova*", result.output)
        self.assertIn(
            "Bruno Petrova has spent more than two decades", result.output
        )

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

    async def test_french_reducer_localizes_header_byline_and_journalist(
        self,
    ) -> None:
        metadata = ArticleMetadata(
            title="Entretien avec une chercheuse",
            author_display_name="Martin Keller",
            author_blurb="Martin Keller est un journaliste spécialisé.",
        )
        article = GeneratedArticle(
            position=1,
            topic="modèles locaux",
            author_name="it-teacher",
            format_name="interview",
            markdown=(
                "## Entretien avec une chercheuse\n\n"
                "Maya Chen est chercheuse.\n\n"
                "**Journaliste :** Qu'est-ce qu'un modèle local ?\n\n"
                "**Maya Chen :** Un modèle qui tourne chez vous.\n"
            ),
            metadata=metadata,
        )

        result = await NotAgent(concatenate_articles).run(
            self._request(article, language="fr")
        )

        self.assertTrue(result.output.startswith("# Test Magazine - Numéro 7"))
        self.assertIn("*Par Martin Keller*", result.output)
        self.assertNotIn("*By Martin Keller*", result.output)
        self.assertIn("**Martin Keller:**", result.output)
        self.assertNotIn("**Journaliste", result.output)


class MapperNotAgentTests(unittest.IsolatedAsyncioTestCase):
    def _request(self, articles, formats, language="en"):
        return PlanRequest(
            magazine_name="Test Magazine",
            magazine_prompt="",
            issue_number=1,
            articles=tuple(articles),
            authors=(Author("only-author", "voice"),),
            formats=tuple(formats),
            language=language,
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

    async def test_french_issue_title_is_localized(self) -> None:
        request = self._request(
            [ArticleSourceView(1, ("alpha",), ())],
            [Format("one", "format one")],
            language="fr",
        )

        result = await MapperNotAgent(random.Random(0)).run(request)

        self.assertEqual(result.output.title, "Test Magazine - Numéro 1")


class MarkdownCleaningTests(unittest.TestCase):
    def test_html_tags_are_removed_outside_code_fences(self) -> None:
        cleaned = _clean_markdown(
            "<p>First</p><p>Second &amp; more</p>\n\n"
            "```html\n<p>keep me</p>\n```"
        )
        self.assertNotIn("<p>First</p>", cleaned)
        self.assertIn("First\n\nSecond & more", cleaned)
        self.assertIn("<p>keep me</p>", cleaned)


if __name__ == "__main__":
    unittest.main()
