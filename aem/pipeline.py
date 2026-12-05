"""Linear generation pipeline: mapper -> per-article steps -> reducer."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Protocol, Sequence

from .agents import Agent
from .db import Database, utc_now
from .language import normalize_language
from .models import (
    Article,
    ArticleMetadata,
    ArticlePlanUpdate,
    ArticlePromptPreview,
    ArticleSourceView,
    ArticleTask,
    AssemblyRequest,
    Author,
    DryRunResult,
    Format,
    GeneratedArticle,
    GenerationResult,
    Issue,
    Magazine,
    MetadataRequest,
    PlanRequest,
    ResearchResult,
    WriteRequest,
)
from .prompts import build_article_prompt, format_sources
from .research import render_research_markdown
from .schemas import MagazinePlan, PlannedArticle
from .storage import write_text_atomic

logger = logging.getLogger(__name__)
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


@dataclass(frozen=True)
class ArticleRoute:
    """Map article formats to a writer/interviewer agent.

    ``formats=None`` marks the fallback route used when no named format
    matches. Exactly one fallback route is required.
    """

    agent: Agent[WriteRequest, str]
    formats: frozenset[str] | None = None

    @property
    def normalized_formats(self) -> frozenset[str] | None:
        if self.formats is None:
            return None
        return frozenset(name.strip().casefold() for name in self.formats)


def _validate_routes(routes: Sequence[ArticleRoute]) -> None:
    if not routes:
        raise ValueError("At least one article route is required.")

    fallbacks = [route for route in routes if route.formats is None]
    if len(fallbacks) != 1:
        raise ValueError(
            "Article routes must contain exactly one fallback route "
            "(formats=None)."
        )

    seen: dict[str, ArticleRoute] = {}
    for route in routes:
        normalized = route.normalized_formats
        if normalized is None:
            continue
        if not normalized:
            raise ValueError("An article route needs at least one format.")
        for name in normalized:
            if name in seen:
                raise ValueError(
                    f"Format {name!r} is claimed by more than one article "
                    "route."
                )
            seen[name] = route


def select_article_agent(
    format_name: str,
    routes: Sequence[ArticleRoute],
) -> Agent[WriteRequest, str]:
    """Pick the first format-specific route, otherwise the fallback."""
    normalized = format_name.strip().casefold()
    fallback: ArticleRoute | None = None
    for route in routes:
        if route.formats is None:
            fallback = route
            continue
        if normalized in (route.normalized_formats or frozenset()):
            return route.agent
    if fallback is None:
        raise PipelineError(
            f"No article route matched format {format_name!r} and no "
            "fallback route is configured."
        )
    return fallback.agent


@dataclass(frozen=True)
class ArticleContext:
    """State threaded through the per-article step chain."""

    task: ArticleTask
    research: str = ""
    draft: str = ""
    metadata: ArticleMetadata | None = None
    issue_directory: Path | None = None


class ArticleStep(Protocol):
    """One step in the per-article chain."""

    name: str

    def describe(self, context: ArticleContext) -> str: ...

    async def run(self, context: ArticleContext) -> ArticleContext: ...


@dataclass(frozen=True)
class ResearchStep:
    """Fetch and summarize URL sources before the writer."""

    agent: Agent[ArticleTask, ResearchResult]
    name: str = "research"

    def describe(self, context: ArticleContext) -> str:
        return self.agent.name.capitalize()

    async def run(self, context: ArticleContext) -> ArticleContext:
        if not context.task.urls:
            logger.info(
                "Research skipped for article %d: no URL sources",
                context.task.position,
            )
            return context

        try:
            result = (await self.agent.run(context.task)).output
        except Exception as exc:  # research must never fail an issue
            logger.warning(
                "Research failed for article %d: %s",
                context.task.position,
                exc,
            )
            return context

        if not result.sources:
            return context

        markdown = render_research_markdown(context.task, result.sources)
        if context.issue_directory is not None:
            research_path = (
                context.issue_directory
                / f"research-{context.task.position:02d}.md"
            )
            try:
                write_text_atomic(research_path, markdown)
                logger.info("Research notes written to %s", research_path)
            except OSError as exc:
                logger.warning(
                    "Could not write research notes to %s: %s",
                    research_path,
                    exc,
                )

        writer_notes = (
            render_research_markdown(
                context.task,
                result.sources,
                include_errors=False,
            )
            if any(source.summary for source in result.sources)
            else ""
        )
        return replace(context, research=writer_notes)


@dataclass(frozen=True)
class WriteStep:
    """Write the article using the route matching its format."""

    routes: tuple[ArticleRoute, ...]
    name: str = "write"

    def __post_init__(self) -> None:
        _validate_routes(self.routes)

    def _select(self, context: ArticleContext) -> Agent[WriteRequest, str]:
        return select_article_agent(context.task.format_name, self.routes)

    def describe(self, context: ArticleContext) -> str:
        return self._select(context).name.capitalize()

    async def run(self, context: ArticleContext) -> ArticleContext:
        agent = self._select(context)
        request = WriteRequest(
            task=context.task,
            research=context.research,
            language=context.task.language,
        )
        draft = (await agent.run(request)).output
        return replace(context, draft=draft)


@dataclass(frozen=True)
class MetadataStep:
    """Run a metadata agent after the article has been written."""

    agent: Agent[MetadataRequest, ArticleMetadata]
    name: str = "metadata"

    def describe(self, context: ArticleContext) -> str:
        return self.agent.name.capitalize()

    async def run(self, context: ArticleContext) -> ArticleContext:
        request = MetadataRequest(
            task=context.task,
            draft=context.draft,
            research=context.research,
            language=context.task.language,
        )
        metadata = (await self.agent.run(request)).output
        return replace(context, metadata=metadata)


@dataclass(frozen=True)
class PipelineSteps:
    """Python-level composition of the generation pipeline."""

    mapper: Agent[PlanRequest, MagazinePlan]
    article_steps: tuple[ArticleStep, ...]
    reducer: Agent[AssemblyRequest, str]

    def __post_init__(self) -> None:
        if not self.article_steps:
            raise ValueError("The article step chain cannot be empty.")


@dataclass(frozen=True)
class _PlanEntry:
    article: Article
    planned: PlannedArticle
    author: Author
    article_format: Format
    task: ArticleTask


class MagazinePipeline:
    """Runs the mapper, then each article's step chain, then the reducer."""

    def __init__(
        self,
        db: Database,
        authors: dict[str, Author],
        formats: dict[str, Format],
        steps: PipelineSteps,
        logger: logging.Logger | None = None,
    ):
        self._db = db
        self._authors = authors
        self._formats = formats
        self._steps = steps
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
                    prompt=entry.task.prompt,
                )
                for entry in entries
            ]
            self._db.save_plan(issue.id, plan.title, updates)
            self._logger.info("Article prompts saved to the database")

            generated: list[GeneratedArticle] = []
            total = len(entries)
            for index, entry in enumerate(entries, start=1):
                context = ArticleContext(
                    task=entry.task,
                    issue_directory=issue.directory,
                )
                for step in self._steps.article_steps:
                    label = step.describe(context)
                    progress(
                        f"{label} {index}/{total}: {entry.author.name} "
                        f"x {entry.article_format.name} - "
                        f"{entry.planned.topic}"
                    )
                    self._logger.info(
                        "%s %d/%d started (author=%s, format=%s, topic=%r)",
                        label,
                        index,
                        total,
                        entry.author.name,
                        entry.article_format.name,
                        entry.planned.topic,
                    )
                    step_started = time.perf_counter()
                    context = await step.run(context)
                    self._logger.info(
                        "%s %d/%d finished in %s",
                        label,
                        index,
                        total,
                        _format_duration(
                            time.perf_counter() - step_started
                        ),
                    )

                if not context.draft.strip():
                    raise PipelineError(
                        "The article step chain produced no draft for "
                        f"article {entry.article.position}."
                    )
                if context.metadata is not None:
                    self._db.save_article_metadata(
                        entry.article.id, context.metadata
                    )
                generated.append(
                    GeneratedArticle(
                        position=entry.article.position,
                        topic=entry.planned.topic,
                        author_name=entry.author.name,
                        format_name=entry.article_format.name,
                        markdown=context.draft,
                        metadata=context.metadata,
                    )
                )

            progress("Reducer: assembling the magazine...")
            self._logger.info(
                "Reducer: assembling %d article(s)",
                len(generated),
            )
            reducer_started = time.perf_counter()
            reducer_result = await self._steps.reducer.run(
                AssemblyRequest(
                    magazine_name=magazine.name,
                    magazine_prompt=request.magazine_prompt,
                    issue_number=issue.number,
                    issue_title=plan.title,
                    articles=tuple(generated),
                    issue_directory=issue.directory,
                    language=request.language,
                )
            )
            assembled = reducer_result.output
            if not assembled.strip():
                raise PipelineError("The reducer returned an empty magazine.")
            self._logger.debug("Assembled magazine:\n%s", assembled)
            self._logger.info(
                "%s finished in %s (%d characters)",
                self._steps.reducer.name.capitalize(),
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
                    position=entry.task.position,
                    topic=entry.task.topic,
                    author_name=entry.task.author_name,
                    format_name=entry.task.format_name,
                    prompt=entry.task.prompt,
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

        disabled = {
            name.casefold() for name in self._db.disabled_format_names()
        }
        enabled_formats = tuple(
            sorted(
                (
                    item
                    for item in self._formats.values()
                    if item.name.casefold() not in disabled
                ),
                key=lambda item: item.name,
            )
        )
        if not enabled_formats:
            raise PipelineError(
                "All article formats are disabled. Enable one with: "
                "python -m aem enable format"
            )
        if len(articles) > len(enabled_formats):
            names = ", ".join(item.name for item in enabled_formats)
            raise PipelineError(
                f"Issue #{issue.number} has {len(articles)} articles but only "
                f"{len(enabled_formats)} enabled format(s) available "
                f"({names}). Enable another format with "
                "`python -m aem enable format` or reduce the number of "
                "articles."
            )

        magazine_prompt = magazine.read_prompt()
        language = normalize_language(magazine.language)
        self._logger.info(
            "Magazine language: %s", magazine.language_name
        )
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
            formats=enabled_formats,
            language=language,
        )
        return articles, request

    async def _plan(
        self,
        request: PlanRequest,
        articles: list[Article],
    ) -> tuple[MagazinePlan, list[_PlanEntry]]:
        plan = (await self._steps.mapper.run(request)).output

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

        available_formats = {
            item.name.casefold(): item for item in request.formats
        }
        entries: list[_PlanEntry] = []
        for article in articles:
            planned = by_position[article.position]
            author = self._authors.get(planned.author)
            article_format = available_formats.get(
                planned.format.casefold()
            )
            if author is None:
                raise PipelineError(
                    f"Mapper chose unknown author {planned.author!r}."
                )
            if article_format is None:
                raise PipelineError(
                    f"Mapper chose disabled or unknown format "
                    f"{planned.format!r}."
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
                language=request.language,
            )
            task = ArticleTask(
                position=article.position,
                topic=planned.topic,
                keywords=keywords,
                author_name=author.name,
                format_name=article_format.name,
                prompt=prompt,
                urls=article.input_urls,
                author_prompt=author.prompt,
                language=request.language,
            )
            entries.append(
                _PlanEntry(
                    article=article,
                    planned=planned.model_copy(update={"keywords": list(keywords)}),
                    author=author,
                    article_format=article_format,
                    task=task,
                )
            )
        return plan, entries
