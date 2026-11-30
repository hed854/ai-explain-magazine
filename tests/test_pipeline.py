from __future__ import annotations

import io
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from aem.db import Database
from aem.models import (
    ArticleSource,
    AssemblyRequest,
    Author,
    Format,
    PlanRequest,
)
from aem.pipeline import MagazinePipeline, PipelineError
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
    def __init__(self, plan_factory=default_plan, order=None):
        self.plan_factory = plan_factory
        self.order = order if order is not None else []
        self.requests: list[PlanRequest] = []

    async def run(self, request: PlanRequest) -> SimpleNamespace:
        self.order.append("mapper")
        self.requests.append(request)
        return SimpleNamespace(output=self.plan_factory(request))


class RecordingWriter:
    def __init__(self, order=None, error: Exception | None = None):
        self.order = order if order is not None else []
        self.prompts: list[str] = []
        self.error = error

    async def write(self, prompt: str) -> str:
        self.order.append("writer")
        self.prompts.append(prompt)
        if self.error is not None:
            raise self.error
        return f"## Article {len(self.prompts)}\n\nBody {len(self.prompts)}."


class RecordingInterviewer(RecordingWriter):
    async def write(self, prompt: str) -> str:
        self.order.append("interviewer")
        self.prompts.append(prompt)
        if self.error is not None:
            raise self.error
        return (
            f"## Interview {len(self.prompts)}\n\n"
            f"**Q:** Question?\n\n**A:** Answer {len(self.prompts)}."
        )


class RecordingReducer:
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
        self, mapper, writer, reducer, interviewer=None
    ) -> MagazinePipeline:
        return MagazinePipeline(
            self.db,
            self.authors,
            self.formats,
            mapper,
            writer,
            interviewer or RecordingInterviewer(),
            reducer,
            logger=self.logger,
        )

    async def test_generate_is_linear_and_writes_final_markdown(self) -> None:
        order: list[str] = []
        mapper = RecordingMapper(order=order)
        writer = RecordingWriter(order=order)
        reducer = RecordingReducer(order=order)

        result = await self.pipeline(mapper, writer, reducer).generate(
            self.magazine, self.issue
        )

        self.assertEqual(order, ["mapper", "writer", "writer", "reducer"])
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
        self.assertEqual(len(reducer.requests), 1)
        self.assertEqual(
            [article.position for article in reducer.requests[0].articles],
            [1, 2],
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
            RecordingMapper(),
            RecordingWriter(),
            RecordingInterviewer(),
            RecordingReducer(),
            logger=logger,
        )
        await pipeline.generate(self.magazine, self.issue)

        output = stream.getvalue()
        self.assertIn("Mapper finished in", output)
        self.assertIn("Writer 1/2 finished in", output)
        self.assertIn("Writer 2/2 finished in", output)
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
        result = await self.pipeline(
            RecordingMapper(plan_factory=mixed_plan, order=order),
            writer,
            RecordingReducer(order=order),
            interviewer=interviewer,
        ).generate(self.magazine, self.issue)

        self.assertEqual(
            order, ["mapper", "interviewer", "writer", "reducer"]
        )
        self.assertEqual(len(interviewer.prompts), 1)
        self.assertEqual(len(writer.prompts), 1)
        self.assertIn("Interview topic", interviewer.prompts[0])
        self.assertIn("Written topic", writer.prompts[0])
        self.assertIn("**Q:**", result.markdown)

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
        self.assertTrue(result.prompts[0].prompt.endswith("tech magazine\n"))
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
