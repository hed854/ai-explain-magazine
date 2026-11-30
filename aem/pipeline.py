"""Linear generation pipeline: mapper -> writers -> reducer."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Callable, Protocol

from .db import Database, utc_now
from .models import (
    Article,
    ArticlePlanUpdate,
    ArticlePromptPreview,
    ArticleSourceView,
    AssemblyRequest,
    Author,
    DryRunResult,
    Format,
    GeneratedArticle,
    GenerationResult,
    Issue,
    Magazine,
    PlanRequest,
)
from .prompts import build_article_prompt, format_sources
from .schemas import MagazinePlan, PlannedArticle
from .storage import write_text_atomic

ProgressCallback = Callable[[str], None]
INTERVIEW_FORMAT_NAME = "interview"


def _noop(_: str) -> None:
    return None


def _format_duration(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.2f}s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{int(minutes)}m {seconds:.2f}s"
    hours, minutes = divmod(minutes, 60)
    return f"{int(hours)}h {int(minutes)}m {seconds:.2f}s"


class PipelineError(RuntimeError):
    """Raised when the generation pipeline cannot produce a valid issue."""


class MapperResult(Protocol):
    output: MagazinePlan


class MapperAgent(Protocol):
    """Minimal PydanticAI Agent-compatible mapper interface."""

    async def run(self, request: PlanRequest) -> MapperResult: ...


class WriterAgent(Protocol):
    async def write(self, prompt: str) -> str: ...


class InterviewerAgent(Protocol):
    async def write(self, prompt: str) -> str: ...


class AgentResult(Protocol):
    output: str


class ReducerAgent(Protocol):
    """Minimal PydanticAI Agent-compatible reducer interface."""

    async def run(self, request: AssemblyRequest) -> AgentResult: ...


@dataclass(frozen=True)
class _PlanEntry:
    article: Article
    planned: PlannedArticle
    author: Author
    article_format: Format
    prompt: str


class MagazinePipeline:
    """Runs the mapper and writers sequentially, then concatenates articles."""

    def __init__(
        self,
        db: Database,
        authors: dict[str, Author],
        formats: dict[str, Format],
        mapper: MapperAgent,
        writer: WriterAgent,
        interviewer: InterviewerAgent,
        reducer: ReducerAgent,
        logger: logging.Logger | None = None,
    ):
        self._db = db
        self._authors = authors
        self._formats = formats
        self._mapper = mapper
        self._writer = writer
        self._interviewer = interviewer
        self._reducer = reducer
        self._logger = logger or logging.getLogger(__name__)

    # -- public API --------------------------------------------------------

    async def generate(
        self,
        magazine: Magazine,
        issue: Issue,
        progress: ProgressCallback = _noop,
    ) -> GenerationResult:
        """Run the full pipeline and write the final Markdown file."""
        articles, request = self._prepare(magazine, issue)
        self._db.set_issue_status(issue.id, "generating")
        generation_started = time.perf_counter()
        self._logger.info(
            "Starting generation of %s issue #%d (%d article(s))",
            magazine.name,
            issue.number,
            len(articles),
        )

        try:
            progress("Mapper agent: planning topics, authors and formats...")
            self._logger.info("Mapper agent: planning %d article(s)", len(articles))
            mapper_started = time.perf_counter()
            plan, entries = await self._plan(request, articles)
            self._logger.info(
                "Mapper finished in %s",
                _format_duration(time.perf_counter() - mapper_started),
            )
            self._logger.info(
                "Mapper plan: issue title %r; %s",
                plan.title,
                ", ".join(
                    f"{entry.article.position}={entry.planned.topic!r} "
                    f"({entry.author.name}/{entry.article_format.name})"
                    for entry in entries
                ),
            )

            updates = [
                ArticlePlanUpdate(
                    position=entry.article.position,
                    topic=entry.planned.topic,
                    keywords=tuple(entry.planned.keywords),
                    author_name=entry.author.name,
                    format_name=entry.article_format.name,
                    prompt=entry.prompt,
                )
                for entry in entries
            ]
            self._db.save_plan(issue.id, plan.title, updates)
            self._logger.info("Article prompts saved to the database")

            generated: list[GeneratedArticle] = []
            total = len(entries)
            for index, entry in enumerate(entries, start=1):
                is_interview = (
                    entry.article_format.name.strip().casefold()
                    == INTERVIEW_FORMAT_NAME
                )
                agent = (
                    self._interviewer if is_interview else self._writer
                )
                agent_label = "Interviewer" if is_interview else "Writer"
                progress(
                    f"{agent_label} {index}/{total}: {entry.author.name} "
                    f"x {entry.article_format.name} - {entry.planned.topic}"
                )
                self._logger.info(
                    "%s %d/%d started (author=%s, format=%s, topic=%r)",
                    agent_label,
                    index,
                    total,
                    entry.author.name,
                    entry.article_format.name,
                    entry.planned.topic,
                )
                step_started = time.perf_counter()
                markdown = await agent.write(entry.prompt)
                self._logger.info(
                    "%s %d/%d finished in %s (%d characters)",
                    agent_label,
                    index,
                    total,
                    _format_duration(time.perf_counter() - step_started),
                    len(markdown),
                )
                generated.append(
                    GeneratedArticle(
                        position=entry.article.position,
                        topic=entry.planned.topic,
                        author_name=entry.author.name,
                        format_name=entry.article_format.name,
                        markdown=markdown,
                    )
                )

            progress("Reducer: concatenating the articles...")
            self._logger.info(
                "Reducer: concatenating %d article(s) (no LLM)",
                len(generated),
            )
            reducer_started = time.perf_counter()
            reducer_result = await self._reducer.run(
                AssemblyRequest(
                    magazine_name=magazine.name,
                    magazine_prompt=request.magazine_prompt,
                    issue_number=issue.number,
                    issue_title=plan.title,
                    articles=tuple(generated),
                )
            )
            assembled = reducer_result.output
            if not assembled.strip():
                raise PipelineError("The reducer returned an empty magazine.")
            self._logger.debug("Assembled magazine:\n%s", assembled)
            self._logger.info(
                "Reducer finished in %s (%d characters)",
                _format_duration(time.perf_counter() - reducer_started),
                len(assembled),
            )

            final_markdown = assembled.rstrip() + "\n"
            markdown_path = issue.markdown_path
            write_text_atomic(markdown_path, final_markdown)
            self._db.set_issue_status(
                issue.id, "generated", generated_at=utc_now()
            )
            self._logger.info("Magazine written to %s", markdown_path)
            self._logger.info(
                "Generation finished in %s",
                _format_duration(time.perf_counter() - generation_started),
            )
            progress("Done.")

            updated_issue = self._db.get_issue(issue.id) or issue
            return GenerationResult(
                issue=updated_issue,
                title=plan.title,
                markdown=final_markdown,
                markdown_path=markdown_path,
            )
        except BaseException as exc:
            self._db.set_issue_status(issue.id, "failed")
            elapsed = _format_duration(
                time.perf_counter() - generation_started
            )
            if isinstance(exc, Exception):
                self._logger.exception("Generation failed after %s", elapsed)
            else:
                self._logger.warning(
                    "Generation interrupted after %s", elapsed
                )
            raise

    async def dry_run(
        self,
        magazine: Magazine,
        issue: Issue,
        progress: ProgressCallback = _noop,
    ) -> DryRunResult:
        """Run the mapper and return the consolidated prompts, writing nothing."""
        articles, request = self._prepare(magazine, issue)
        progress("Mapper agent: planning topics, authors and formats (dry run)...")
        self._logger.info("Dry run: mapper agent planning %d article(s)", len(articles))
        dry_started = time.perf_counter()
        plan, entries = await self._plan(request, articles)
        self._logger.info(
            "Dry run: mapper finished in %s",
            _format_duration(time.perf_counter() - dry_started),
        )
        self._logger.info("Dry run: issue title would be %r", plan.title)
        return DryRunResult(
            title=plan.title,
            prompts=tuple(
                ArticlePromptPreview(
                    position=entry.article.position,
                    topic=entry.planned.topic,
                    author_name=entry.author.name,
                    format_name=entry.article_format.name,
                    prompt=entry.prompt,
                )
                for entry in entries
            ),
        )

    # -- internals ---------------------------------------------------------

    def _prepare(
        self, magazine: Magazine, issue: Issue
    ) -> tuple[list[Article], PlanRequest]:
        articles = self._db.list_articles(issue.id)
        if not articles:
            raise PipelineError(
                f"Issue #{issue.number} has no articles; delete and recreate it."
            )

        magazine_prompt = magazine.read_prompt()
        request = PlanRequest(
            magazine_name=magazine.name,
            magazine_prompt=magazine_prompt,
            issue_number=issue.number,
            articles=tuple(
                ArticleSourceView(
                    position=article.position,
                    keywords=article.input_keywords,
                    urls=article.input_urls,
                )
                for article in articles
            ),
            authors=tuple(
                sorted(self._authors.values(), key=lambda author: author.name)
            ),
            formats=tuple(
                sorted(self._formats.values(), key=lambda item: item.name)
            ),
        )
        return articles, request

    async def _plan(
        self,
        request: PlanRequest,
        articles: list[Article],
    ) -> tuple[MagazinePlan, list[_PlanEntry]]:
        plan = (await self._mapper.run(request)).output

        by_position: dict[int, PlannedArticle] = {}
        for planned in plan.articles:
            if planned.index in by_position:
                raise PipelineError(
                    f"Mapper returned article index {planned.index} twice."
                )
            by_position[planned.index] = planned

        expected = {article.position for article in articles}
        if set(by_position) != expected:
            raise PipelineError(
                "Mapper returned plans for indexes "
                f"{sorted(by_position)} instead of {sorted(expected)}."
            )

        entries: list[_PlanEntry] = []
        for article in articles:
            planned = by_position[article.position]
            author = self._authors.get(planned.author)
            article_format = self._formats.get(planned.format)
            if author is None:
                raise PipelineError(
                    f"Mapper chose unknown author {planned.author!r}."
                )
            if article_format is None:
                raise PipelineError(
                    f"Mapper chose unknown format {planned.format!r}."
                )

            keywords = tuple(
                keyword.strip()
                for keyword in planned.keywords
                if keyword.strip()
            ) or article.input_keywords
            if not keywords:
                raise PipelineError(
                    f"Mapper produced no keywords for article {article.position}."
                )

            prompt = build_article_prompt(
                topic=planned.topic,
                keywords=keywords,
                sources=format_sources(article.input_urls, article.input_keywords),
                author_prompt=author.prompt,
                format_prompt=article_format.prompt,
                magazine_prompt=request.magazine_prompt,
            )
            entries.append(
                _PlanEntry(
                    article=article,
                    planned=planned.model_copy(update={"keywords": list(keywords)}),
                    author=author,
                    article_format=article_format,
                    prompt=prompt,
                )
            )
        return plan, entries
