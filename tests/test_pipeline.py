from __future__ import annotations

import io
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from aem.agents import MetadataAgent
from aem.db import Database
from aem.models import (
    ArticleMetadata,
    ArticleSource,
    ArticleTask,
    AssemblyRequest,
    Author,
    Format,
    MetadataRequest,
    PlanRequest,
    ResearchResult,
    ResearchSourceSummary,
    WriteRequest,
)
from aem.pipeline import (
    ArticleRoute,
    MagazinePipeline,
    MetadataStep,
    PipelineError,
    PipelineSteps,
    ResearchStep,
    WriteStep,
)
from aem.schemas import MagazinePlan, PlannedArticle


def default_plan(request: PlanRequest) -> MagazinePlan:
    return MagazinePlan(
        title="Test issue",
        articles=[
            PlannedArticle(
                index=article.position,
                topic=f"Topic {article.position}",
                keywords=["alpha", "beta"],
                author="it-teacher",
                format="terminology",
            )
            for article in request.articles
        ],
    )


class RecordingMapper:
    name = "mapper"

    def __init__(self, plan_factory=default_plan, order=None):
        self.plan_factory = plan_factory
        self.order = order if order is not None else []
        self.requests: list[PlanRequest] = []

    async def run(self, request: PlanRequest) -> SimpleNamespace:
        self.order.append("mapper")
        self.requests.append(request)
        return SimpleNamespace(output=self.plan_factory(request))


class RecordingWriter:
    name = "writer"

    def __init__(self, order=None, error: Exception | None = None):
        self.order = order if order is not None else []
        self.prompts: list[str] = []
        self.requests: list[WriteRequest] = []
        self.error = error

    async def run(self, request: WriteRequest) -> SimpleNamespace:
        self.order.append("writer")
        self.requests.append(request)
        self.prompts.append(request.task.prompt)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            output=f"## Article {len(self.prompts)}\n\nBody {len(self.prompts)}."
        )


class RecordingInterviewer(RecordingWriter):
    name = "interviewer"

    async def run(self, request: WriteRequest) -> SimpleNamespace:
        self.order.append("interviewer")
        self.requests.append(request)
        self.prompts.append(request.task.prompt)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            output=(
                f"## Interview {len(self.prompts)}\n\n"
                f"**Q:** Question?\n\n**A:** Answer {len(self.prompts)}."
            )
        )


class RecordingResearch:
    name = "research"

    def __init__(self, order=None, notes: str = "Research notes."):
        self.order = order if order is not None else []
        self.notes = notes
        self.requests: list[ArticleTask] = []

    async def run(self, request: ArticleTask) -> SimpleNamespace:
        self.order.append("research")
        self.requests.append(request)
        return SimpleNamespace(
            output=ResearchResult(
                sources=(
                    ResearchSourceSummary(
                        url=request.urls[0] if request.urls else "",
                        title="Test source",
                        summary=self.notes,
                    ),
                )
            )
        )


class RecordingMetadata:
    name = "metadata"

    def __init__(self, order=None):
        self.order = order if order is not None else []
        self.requests: list[MetadataRequest] = []

    async def run(self, request: MetadataRequest) -> SimpleNamespace:
        self.order.append("metadata")
        self.requests.append(request)
        return SimpleNamespace(output=ArticleMetadata())


class RecordingReducer:
    name = "reducer"

    def __init__(self, order=None):
        self.order = order if order is not None else []
        self.requests: list[AssemblyRequest] = []

    async def run(self, request: AssemblyRequest) -> SimpleNamespace:
        self.order.append("reducer")
        self.requests.append(request)
        parts = ["# Test Magazine"]
        for article in request.articles:
            parts.append(f"## {article.topic}\n\n{article.markdown}")
        return SimpleNamespace(output="\n\n".join(parts))


class PipelineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary.name)
        self.library = self.root / "library"
        self.library.mkdir()
        self.db = Database(self.root / "aem.db")

        magazine_dir = self.library / "test-magazine"
        magazine_dir.mkdir()
        (magazine_dir / "magazine.md").write_text(
            "tech magazine", encoding="utf-8"
        )
        self.magazine = self.db.create_magazine(
            "Test Magazine", "test-magazine", magazine_dir
        )
        issue_dir = magazine_dir / "001"
        issue_dir.mkdir()
        self.issue = self.db.create_issue(
            self.magazine.id,
            1,
            issue_dir,
            [
                ArticleSource(keywords=("transformers", "attention")),
                ArticleSource(urls=("https://example.com/rag",)),
            ],
        )
        self.authors = {
            "it-teacher": Author("it-teacher", "very technical."),
            "golden-retriever": Author(
                "golden-retriever", "very friendly."
            ),
        }
        self.formats = {
            "terminology": Format("terminology", "explain 10 terms."),
            "deep-dive": Format("deep-dive", "long-form piece."),
            "interview": Format("interview", "Q&A interview."),
        }
        self.logger = logging.getLogger(f"tests.pipeline.{id(self)}")
        self.logger.addHandler(logging.NullHandler())
        self.logger.propagate = False

    def tearDown(self) -> None:
        self.db.close()
        self._temporary.cleanup()

    def pipeline(
        self,
        mapper,
        writer,
        reducer,
        interviewer=None,
        metadata=None,
        research=None,
    ) -> MagazinePipeline:
        article_steps = []
        if research is not None:
            article_steps.append(ResearchStep(research))
        article_steps.append(
            WriteStep(
                routes=(
                    ArticleRoute(
                        interviewer or RecordingInterviewer(),
                        frozenset({"interview"}),
                    ),
                    ArticleRoute(writer),
                )
            )
        )
        article_steps.append(MetadataStep(metadata or MetadataAgent()))
        return MagazinePipeline(
            self.db,
            self.authors,
            self.formats,
            PipelineSteps(
                mapper=mapper,
                article_steps=tuple(article_steps),
                reducer=reducer,
            ),
            logger=self.logger,
        )

    async def test_generate_is_linear_and_writes_final_markdown(self) -> None:
        order: list[str] = []
        mapper = RecordingMapper(order=order)
        writer = RecordingWriter(order=order)
        metadata = RecordingMetadata(order=order)
        reducer = RecordingReducer(order=order)

        result = await self.pipeline(
            mapper, writer, reducer, metadata=metadata
        ).generate(self.magazine, self.issue)

        self.assertEqual(
            order,
            [
                "mapper",
                "writer",
                "metadata",
                "writer",
                "metadata",
                "reducer",
            ],
        )
        self.assertEqual(result.title, "Test issue")
        self.assertTrue(result.markdown_path.exists())
        self.assertTrue(
            result.markdown_path.read_text(encoding="utf-8").startswith(
                "# Test Magazine"
            )
        )
        self.assertTrue(
            result.markdown_path.read_text(encoding="utf-8").endswith("\n")
        )

        issue = self.db.get_issue(self.issue.id)
        assert issue is not None
        self.assertEqual(issue.status, "generated")
        self.assertIsNotNone(issue.generated_at)
        self.assertEqual(issue.title, "Test issue")

        articles = self.db.list_articles(self.issue.id)
        self.assertEqual(articles[0].topic, "Topic 1")
        self.assertEqual(articles[0].author_name, "it-teacher")
        self.assertEqual(articles[0].format_name, "terminology")
        self.assertIn(
            "Write an article about Topic 1 (alpha, beta).", articles[0].prompt
        )
        self.assertIn("tech magazine", articles[0].prompt)
        self.assertEqual(articles[1].topic, "Topic 2")

        self.assertEqual(len(writer.prompts), 2)
        self.assertIn("very technical.", writer.prompts[0])
        self.assertIn("transformers, attention", writer.prompts[0])
        self.assertIn("https://example.com/rag", writer.prompts[1])
        self.assertEqual(len(metadata.requests), 2)
        self.assertEqual(metadata.requests[0].task.position, 1)
        self.assertIn("## Article 1", metadata.requests[0].draft)
        self.assertEqual(len(reducer.requests), 1)
        self.assertEqual(
            [article.position for article in reducer.requests[0].articles],
            [1, 2],
        )

    async def test_french_magazine_language_reaches_all_steps(self) -> None:
        magazine_dir = self.library / "magazine-fr"
        magazine_dir.mkdir()
        (magazine_dir / "magazine.md").write_text(
            "magazine français", encoding="utf-8"
        )
        magazine = self.db.create_magazine(
            "Magazine FR", "magazine-fr", magazine_dir, language="fr"
        )
        issue_dir = magazine_dir / "001"
        issue_dir.mkdir()
        issue = self.db.create_issue(
            magazine.id,
            1,
            issue_dir,
            [ArticleSource(keywords=("sujet",))],
        )
        mapper = RecordingMapper()
        writer = RecordingWriter()
        metadata = RecordingMetadata()
        reducer = RecordingReducer()

        await self.pipeline(
            mapper, writer, reducer, metadata=metadata
        ).generate(magazine, issue)

        self.assertEqual(mapper.requests[0].language, "fr")
        self.assertEqual(writer.requests[0].language, "fr")
        self.assertEqual(metadata.requests[0].language, "fr")
        self.assertEqual(reducer.requests[0].language, "fr")
        self.assertIn(
            "Write the finished article in French", writer.prompts[0]
        )
        self.assertIn("magazine français", writer.prompts[0])

    @staticmethod
    def _plan_for(format_name: str):
        def plan(request: PlanRequest) -> MagazinePlan:
            return MagazinePlan(
                title="Test issue",
                articles=[
                    PlannedArticle(
                        index=article.position,
                        topic=f"Topic {article.position}",
                        keywords=["alpha"],
                        author="it-teacher",
                        format=format_name,
                    )
                    for article in request.articles
                ],
            )

        return plan

    async def test_disabled_format_is_not_passed_to_mapper(self) -> None:
        self.db.disable_format("terminology")
        mapper = RecordingMapper(
            plan_factory=self._plan_for("deep-dive")
        )

        await self.pipeline(
            mapper, RecordingWriter(), RecordingReducer()
        ).dry_run(self.magazine, self.issue)

        formats = {item.name for item in mapper.requests[0].formats}
        self.assertEqual(formats, {"deep-dive", "interview"})

    async def test_all_formats_disabled_fails_before_mapper(self) -> None:
        for name in self.formats:
            self.db.disable_format(name)
        mapper = RecordingMapper(
            plan_factory=self._plan_for("deep-dive")
        )

        with self.assertRaises(PipelineError) as raised:
            await self.pipeline(
                mapper, RecordingWriter(), RecordingReducer()
            ).dry_run(self.magazine, self.issue)

        self.assertIn(
            "All article formats are disabled", str(raised.exception)
        )
        self.assertEqual(mapper.requests, [])

    async def test_insufficient_enabled_formats_fails_before_mapper(
        self,
    ) -> None:
        self.db.disable_format("terminology")
        self.db.disable_format("interview")
        mapper = RecordingMapper(
            plan_factory=self._plan_for("deep-dive")
        )

        with self.assertRaises(PipelineError) as raised:
            await self.pipeline(
                mapper, RecordingWriter(), RecordingReducer()
            ).dry_run(self.magazine, self.issue)

        self.assertIn(
            "only 1 enabled format", str(raised.exception)
        )
        self.assertEqual(mapper.requests, [])

    async def test_custom_mapper_cannot_choose_disabled_format(
        self,
    ) -> None:
        self.db.disable_format("terminology")
        mapper = RecordingMapper(
            plan_factory=self._plan_for("terminology")
        )

        with self.assertRaises(PipelineError) as raised:
            await self.pipeline(
                mapper, RecordingWriter(), RecordingReducer()
            ).dry_run(self.magazine, self.issue)

        self.assertIn(
            "disabled or unknown format", str(raised.exception)
        )

    async def test_generate_logs_step_durations(self) -> None:
        stream = io.StringIO()
        logger = logging.getLogger(f"tests.timing.{id(self)}")
        logger.handlers.clear()
        logger.propagate = False
        logger.setLevel(logging.INFO)
        logger.addHandler(logging.StreamHandler(stream))

        pipeline = MagazinePipeline(
            self.db,
            self.authors,
            self.formats,
            PipelineSteps(
                mapper=RecordingMapper(),
                article_steps=(
                    WriteStep(
                        routes=(
                            ArticleRoute(
                                RecordingInterviewer(),
                                frozenset({"interview"}),
                            ),
                            ArticleRoute(RecordingWriter()),
                        )
                    ),
                    MetadataStep(MetadataAgent()),
                ),
                reducer=RecordingReducer(),
            ),
            logger=logger,
        )
        await pipeline.generate(self.magazine, self.issue)

        output = stream.getvalue()
        self.assertIn("Mapper finished in", output)
        self.assertIn("Writer 1/2 finished in", output)
        self.assertIn("Writer 2/2 finished in", output)
        self.assertIn("Metadata 1/2 finished in", output)
        self.assertIn("Reducer finished in", output)
        self.assertIn("Generation finished in", output)

    async def test_interview_format_uses_interviewer_agent(self) -> None:
        def mixed_plan(request: PlanRequest) -> MagazinePlan:
            return MagazinePlan(
                title="Mixed",
                articles=[
                    PlannedArticle(
                        index=1,
                        topic="Interview topic",
                        keywords=["alpha"],
                        author="it-teacher",
                        format="interview",
                    ),
                    PlannedArticle(
                        index=2,
                        topic="Written topic",
                        keywords=["beta"],
                        author="golden-retriever",
                        format="terminology",
                    ),
                ],
            )

        order: list[str] = []
        interviewer = RecordingInterviewer(order=order)
        writer = RecordingWriter(order=order)
        metadata = RecordingMetadata(order=order)
        result = await self.pipeline(
            RecordingMapper(plan_factory=mixed_plan, order=order),
            writer,
            RecordingReducer(order=order),
            interviewer=interviewer,
            metadata=metadata,
        ).generate(self.magazine, self.issue)

        self.assertEqual(
            order,
            [
                "mapper",
                "interviewer",
                "metadata",
                "writer",
                "metadata",
                "reducer",
            ],
        )
        self.assertEqual(len(interviewer.prompts), 1)
        self.assertEqual(len(writer.prompts), 1)
        self.assertIn("Interview topic", interviewer.prompts[0])
        self.assertIn("Written topic", writer.prompts[0])
        self.assertIn("**Q:**", result.markdown)

    async def test_research_step_runs_before_writer_and_feeds_it(self) -> None:
        order: list[str] = []
        research = RecordingResearch(order=order, notes="Curated notes.")
        writer = RecordingWriter(order=order)
        metadata = RecordingMetadata(order=order)

        await self.pipeline(
            RecordingMapper(order=order),
            writer,
            RecordingReducer(order=order),
            metadata=metadata,
            research=research,
        ).generate(self.magazine, self.issue)

        self.assertEqual(
            order,
            [
                "mapper",
                "writer",
                "metadata",
                "research",
                "writer",
                "metadata",
                "reducer",
            ],
        )
        self.assertEqual(len(research.requests), 1)
        self.assertEqual(research.requests[0].position, 2)
        self.assertEqual(
            research.requests[0].urls, ("https://example.com/rag",)
        )
        self.assertEqual(writer.requests[0].research, "")
        self.assertIn("Curated notes.", writer.requests[1].research)
        self.assertIn("Research notes - Article 02", writer.requests[1].research)

        research_path = self.issue.directory / "research-02.md"
        self.assertTrue(research_path.exists())
        research_markdown = research_path.read_text(encoding="utf-8")
        self.assertIn("Curated notes.", research_markdown)
        self.assertIn("https://example.com/rag", research_markdown)
        self.assertFalse(
            (self.issue.directory / "research-01.md").exists()
        )

    async def test_research_failure_does_not_fail_the_issue(self) -> None:
        class FailingResearch:
            name = "research"

            async def run(self, request: ArticleTask) -> SimpleNamespace:
                raise RuntimeError("research unavailable")

        order: list[str] = []
        writer = RecordingWriter(order=order)
        metadata = RecordingMetadata(order=order)

        result = await self.pipeline(
            RecordingMapper(order=order),
            writer,
            RecordingReducer(order=order),
            metadata=metadata,
            research=FailingResearch(),
        ).generate(self.magazine, self.issue)

        self.assertEqual(writer.requests[1].research, "")
        self.assertTrue(result.markdown_path.exists())
        self.assertFalse(
            (self.issue.directory / "research-02.md").exists()
        )

    async def test_research_errors_are_written_but_not_sent_to_writer(
        self,
    ) -> None:
        class ErrorResearch:
            name = "research"

            async def run(self, request: ArticleTask) -> SimpleNamespace:
                return SimpleNamespace(
                    output=ResearchResult(
                        sources=(
                            ResearchSourceSummary(
                                url=request.urls[0],
                                error="Timeout",
                            ),
                        )
                    )
                )

        order: list[str] = []
        writer = RecordingWriter(order=order)
        metadata = RecordingMetadata(order=order)

        await self.pipeline(
            RecordingMapper(order=order),
            writer,
            RecordingReducer(order=order),
            metadata=metadata,
            research=ErrorResearch(),
        ).generate(self.magazine, self.issue)

        research_path = self.issue.directory / "research-02.md"
        self.assertTrue(research_path.exists())
        markdown = research_path.read_text(encoding="utf-8")
        self.assertIn("Timeout", markdown)
        self.assertIn("fetch or summary failed", markdown)
        self.assertEqual(writer.requests[1].research, "")

    async def test_metadata_output_is_carried_to_the_reducer(self) -> None:
        reducer = RecordingReducer()

        await self.pipeline(
            RecordingMapper(), RecordingWriter(), reducer
        ).generate(self.magazine, self.issue)

        metadata = reducer.requests[0].articles[1].metadata
        self.assertIsNotNone(metadata)
        self.assertEqual(metadata.title, "Article 2")
        self.assertEqual(metadata.lead, "Body 2.")
        self.assertTrue(metadata.author_display_name)
        self.assertIn(metadata.author_display_name, metadata.author_blurb)
        self.assertRegex(
            metadata.author_portrait, r"it-teacher-0[12]\.png$"
        )
        self.assertNotIn("An unused", metadata.subtitle)

    async def test_writers_run_in_article_order_even_if_mapper_reorders(
        self,
    ) -> None:
        def reversed_plan(request: PlanRequest) -> MagazinePlan:
            plan = default_plan(request)
            plan.articles.reverse()
            return plan

        writer = RecordingWriter()
        result = await self.pipeline(
            RecordingMapper(plan_factory=reversed_plan),
            writer,
            RecordingReducer(),
        ).generate(self.magazine, self.issue)

        self.assertIn("Write an article about Topic 1", writer.prompts[0])
        self.assertIn("Write an article about Topic 2", writer.prompts[1])
        self.assertEqual(result.title, "Test issue")

    async def test_dry_run_writes_nothing(self) -> None:
        writer = RecordingWriter()
        reducer = RecordingReducer()

        result = await self.pipeline(
            RecordingMapper(), writer, reducer
        ).dry_run(self.magazine, self.issue)

        self.assertEqual(result.title, "Test issue")
        self.assertEqual(len(result.prompts), 2)
        self.assertIn("Write an article about Topic 1", result.prompts[0].prompt)
        self.assertIn("tech magazine", result.prompts[0].prompt)
        self.assertIn(
            "Write the finished article in English.",
            result.prompts[0].prompt,
        )
        self.assertEqual(writer.prompts, [])
        self.assertEqual(reducer.requests, [])

        issue = self.db.get_issue(self.issue.id)
        assert issue is not None
        self.assertEqual(issue.status, "draft")
        self.assertIsNone(issue.title)
        self.assertFalse(issue.markdown_path.exists())
        for article in self.db.list_articles(self.issue.id):
            self.assertEqual(article.prompt, "")
            self.assertIsNone(article.author_name)

    async def test_writer_failure_marks_issue_failed(self) -> None:
        writer = RecordingWriter(error=RuntimeError("model exploded"))
        with self.assertRaises(RuntimeError):
            await self.pipeline(
                RecordingMapper(), writer, RecordingReducer()
            ).generate(self.magazine, self.issue)

        issue = self.db.get_issue(self.issue.id)
        assert issue is not None
        self.assertEqual(issue.status, "failed")
        self.assertFalse(issue.markdown_path.exists())
        articles = self.db.list_articles(self.issue.id)
        self.assertTrue(articles[0].prompt)
        self.assertEqual(articles[0].author_name, "it-teacher")

    async def test_invalid_mapper_index_marks_issue_failed(self) -> None:
        def broken_plan(request: PlanRequest) -> MagazinePlan:
            return MagazinePlan(
                title="Broken",
                articles=[
                    PlannedArticle(
                        index=1,
                        topic="Only one",
                        keywords=["alpha"],
                        author="it-teacher",
                        format="terminology",
                    )
                ],
            )

        with self.assertRaises(PipelineError):
            await self.pipeline(
                RecordingMapper(plan_factory=broken_plan),
                RecordingWriter(),
                RecordingReducer(),
            ).generate(self.magazine, self.issue)

        issue = self.db.get_issue(self.issue.id)
        assert issue is not None
        self.assertEqual(issue.status, "failed")


if __name__ == "__main__":
    unittest.main()
