"""Agents for the mapper, writer, metadata and reducer stages.

All pipeline steps share one minimal contract::

    await agent.run(request) -> AgentResult[Output]

Deterministic steps use :class:`NotAgent`; LLM-backed steps use
:class:`PydanticAgent` or one of its thin subclasses.
"""

from __future__ import annotations

import logging
import os
import random
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Awaitable, Callable, Generic, Protocol, TypeVar
from urllib.parse import urlsplit

from pydantic_ai import Agent as PydanticAIAgent
from pydantic_ai import NativeOutput, RunContext
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import ModelSettings

from .config import Settings
from .db import Database, utc_now
from .interview import InterviewValidationError, validate_interview
from .language import (
    DEFAULT_LANGUAGE,
    language_name,
    localize,
    metadata_language_directive,
    normalize_language,
)
from .metadata import (
    AuthorContext,
    SubtitleContext,
    extract_lead,
    extract_title,
    clean_author_blurb,
    fallback_blurb,
    fallback_display_name,
    fallback_sex,
    fallback_subtitle,
    portrait_path,
    prompt_hash,
    strip_html_tags,
    strip_html_tags_outside_code,
    validate_article_metadata,
    validate_author_profile,
)
from .models import (
    ArticleMetadata,
    ArticleTask,
    AssemblyRequest,
    AuthorProfile,
    GeneratedArticle,
    MetadataRequest,
    PlanRequest,
    ResearchResult,
    ResearchSourceSummary,
    WriteRequest,
)
from .prompts import (
    INTERVIEWER_INSTRUCTIONS,
    PROFILE_INSTRUCTIONS,
    RESEARCH_INSTRUCTIONS,
    SEX_INSTRUCTIONS,
    SUBTITLE_INSTRUCTIONS,
    WRITER_INSTRUCTIONS,
    build_research_prompt,
)
from .research import FetchFn, build_fetcher, truncate_source
from .schemas import (
    ArticleMetadataOut,
    AuthorProfileOut,
    MagazinePlan,
    PlannedArticle,
    SexOut,
)

logger = logging.getLogger(__name__)

InputT = TypeVar("InputT")
OutputT = TypeVar("OutputT")


@dataclass(frozen=True)
class AgentResult(Generic[OutputT]):
    """Minimal stand-in for PydanticAI's ``AgentRunResult``."""

    output: OutputT


class Agent(Protocol[InputT, OutputT]):
    """Common interface implemented by every pipeline agent."""

    name: str

    async def run(self, request: InputT) -> AgentResult[OutputT]: ...


class NotAgent(Generic[InputT, OutputT]):
    """Deterministic agent backed by a pure, synchronous function."""

    def __init__(
        self,
        function: Callable[[InputT], OutputT],
        *,
        name: str | None = None,
    ):
        self._function = function
        self.name = name or getattr(function, "__name__", "not-agent")

    async def run(self, request: InputT) -> AgentResult[OutputT]:
        return AgentResult(output=self._function(request))


def _build_model(settings: Settings, model_name: str) -> OpenAIChatModel:
    """Create an OpenAI-compatible model pointing at LM Studio (or similar)."""
    provider = OpenAIProvider(
        base_url=settings.base_url.rstrip("/"),
        api_key=settings.api_key or "lm-studio",
    )
    return OpenAIChatModel(model_name, provider=provider)


def _model_settings(settings: Settings) -> ModelSettings | None:
    """Build the per-request model settings.

    ``timeout`` is the per-attempt HTTP deadline: the OpenAI SDK default is
    600s, and it silently retries twice, capping a slow local generation at
    30 minutes before failing with ``ModelTimeoutError``. ``max_retries``
    defaults to 0 so a timed-out generation is not restarted from scratch.
    """
    values: ModelSettings = {}
    if settings.temperature is not None:
        values["temperature"] = settings.temperature
    if settings.generation_timeout:
        values["timeout"] = settings.generation_timeout
    values["max_retries"] = settings.generation_retries
    return values or None


def _clean_markdown(text: str) -> str:
    """Strip a single outer code fence that some local models like to add."""
    cleaned = text.strip()
    lines = cleaned.splitlines()
    if len(lines) >= 3 and lines[0].strip() in {"```", "```markdown", "```md"}:
        if lines[-1].strip() == "```":
            cleaned = "\n".join(lines[1:-1]).strip()
    return strip_html_tags_outside_code(cleaned)


def _identity(value: OutputT) -> OutputT:
    return value


def _write_prompt(request: WriteRequest) -> str:
    """Build the writer prompt, appending research notes when available."""
    prompt = request.task.prompt.rstrip()
    language = normalize_language(request.language)
    if language != DEFAULT_LANGUAGE:
        prompt = (
            f"{prompt}\n\n"
            f"Reminder: write the entire article in "
            f"{language_name(language)}.\n"
        )
    research = request.research.strip()
    if not research:
        return prompt
    return f"{prompt.rstrip()}\n\n{research}\n"


class PydanticAgent(Generic[InputT, OutputT]):
    """Adapt a PydanticAI agent to the shared pipeline contract."""

    def __init__(
        self,
        *,
        settings: Settings,
        name: str,
        model_name: str,
        instructions: str,
        to_prompt: Callable[[InputT], str],
        output_type: Any = str,
        postprocess: Callable[[OutputT], OutputT] = _identity,
        empty_error: str | None = None,
    ):
        self.name = name
        self._display_name = name.capitalize()
        self._to_prompt = to_prompt
        self._postprocess = postprocess
        self._empty_error = empty_error
        self._agent: PydanticAIAgent[None, OutputT] = PydanticAIAgent(
            model=_build_model(settings, model_name),
            output_type=output_type,
            instructions=instructions,
            retries=2,
            model_settings=_model_settings(settings),
            name=name,
        )

    async def run(self, request: InputT) -> AgentResult[OutputT]:
        prompt = self._to_prompt(request)
        logger.info("%s prompt:\n%s", self._display_name, prompt)
        result = await self._agent.run(prompt)
        logger.debug("%s output:\n%s", self._display_name, result.output)
        output = self._postprocess(result.output)
        if (
            self._empty_error
            and isinstance(output, str)
            and not output.strip()
        ):
            raise RuntimeError(self._empty_error)
        return AgentResult(output=output)


SummarizeFn = Callable[
    [ArticleTask, str, str, str],
    Awaitable[str],
]


class ResearchAgent:
    """Fetch each URL deterministically and summarize it once.

    The model is only asked to summarize one source at a time. Source
    selection, ordering, truncation and Markdown composition stay in Python
    (see :mod:`aem.research`). Fetch and summarize failures are recorded per
    source and never abort the article.
    """

    name = "research"

    def __init__(
        self,
        fetch: FetchFn,
        summarize: SummarizeFn,
        *,
        max_chars: int = 12_000,
    ):
        self._fetch = fetch
        self._summarize = summarize
        self._max_chars = max_chars

    async def run(self, task: ArticleTask) -> AgentResult[ResearchResult]:
        if not task.urls:
            logger.info(
                "Research skipped for article %d: no URL sources",
                task.position,
            )
            return AgentResult(ResearchResult())

        sources: list[ResearchSourceSummary] = []
        total = len(task.urls)
        for index, url in enumerate(task.urls, start=1):
            logger.info(
                "Research %d/%d for article %d: %s",
                index,
                total,
                task.position,
                url,
            )
            try:
                page = await self._fetch(url)
            except Exception as exc:
                logger.warning(
                    "Research fetch failed for %s (article %d): %s",
                    url,
                    task.position,
                    exc,
                )
                sources.append(
                    ResearchSourceSummary(
                        url=url,
                        error=f"Could not fetch the source: {exc}",
                    )
                )
                continue

            content = truncate_source(page.content, self._max_chars)
            if not content:
                logger.warning(
                    "Research source %s (article %d) produced no readable text",
                    url,
                    task.position,
                )
                sources.append(
                    ResearchSourceSummary(
                        url=url,
                        title=page.title,
                        error="No readable text was extracted from the source.",
                    )
                )
                continue

            logger.debug(
                "Research source %s (article %d): %d characters after truncation",
                url,
                task.position,
                len(content),
            )
            try:
                summary = (
                    await self._summarize(
                        task,
                        page.url or url,
                        page.title,
                        content,
                    )
                ).strip()
            except Exception as exc:
                logger.warning(
                    "Research summary failed for %s (article %d): %s",
                    url,
                    task.position,
                    exc,
                )
                sources.append(
                    ResearchSourceSummary(
                        url=url,
                        title=page.title,
                        error=f"Could not summarize the source: {exc}",
                    )
                )
                continue

            if not summary:
                logger.warning(
                    "Research summary was empty for %s (article %d)",
                    url,
                    task.position,
                )
                sources.append(
                    ResearchSourceSummary(
                        url=url,
                        title=page.title,
                        error="The summarizer returned an empty summary.",
                    )
                )
                continue

            logger.debug("Research summary for %s:\n%s", url, summary)
            sources.append(
                ResearchSourceSummary(
                    url=url,
                    title=page.title,
                    summary=summary,
                )
            )

        return AgentResult(ResearchResult(sources=tuple(sources)))


class MapperError(RuntimeError):
    """Raised when the deterministic mapper cannot assign the articles."""


class MapperNotAgent(NotAgent[PlanRequest, MagazinePlan]):
    """Deterministic mapper with random author/format assignment.

    Formats are sampled without replacement. Authors are sampled with
    replacement. Topic and keywords come from the user's source keywords (or
    URL hosts when no keyword was supplied).
    """

    def __init__(self, rng: random.Random | None = None):
        self._rng = rng or random.Random()
        super().__init__(self._plan, name="mapper")

    def _plan(self, request: PlanRequest) -> MagazinePlan:
        if not request.authors:
            raise MapperError("No author prompts available.")
        if not request.formats:
            raise MapperError("No format prompts available.")
        if len(request.articles) > len(request.formats):
            names = ", ".join(item.name for item in request.formats)
            raise MapperError(
                f"Issue #{request.issue_number} has "
                f"{len(request.articles)} articles but only "
                f"{len(request.formats)} format prompt(s) available "
                f"({names}). Add format prompt files or reduce the number "
                "of articles."
            )

        formats = self._rng.sample(
            list(request.formats), k=len(request.articles)
        )
        authors = list(request.authors)
        planned: list[PlannedArticle] = []
        for source, article_format in zip(request.articles, formats):
            keywords = source.keywords or tuple(
                urlsplit(url).netloc or url for url in source.urls
            )
            if not keywords:
                keywords = (f"article {source.position}",)
            planned.append(
                PlannedArticle(
                    index=source.position,
                    topic=keywords[0],
                    keywords=list(keywords),
                    author=self._rng.choice(authors).name,
                    format=article_format.name,
                )
            )

        return MagazinePlan(
            title=localize(
                request.language,
                f"{request.magazine_name} - Issue #{request.issue_number}",
                f"{request.magazine_name} - Numéro {request.issue_number}",
            ),
            articles=planned,
        )


class PydanticWriter(PydanticAgent[WriteRequest, str]):
    """Writer agent: turns one consolidated article prompt into Markdown."""

    def __init__(self, settings: Settings):
        super().__init__(
            settings=settings,
            name="writer",
            model_name=settings.writer_model,
            instructions=WRITER_INSTRUCTIONS,
            to_prompt=_write_prompt,
            postprocess=_clean_markdown,
            empty_error="The writer agent returned an empty article.",
        )


INTERVIEW_OUTPUT_ATTEMPTS = 2


class PydanticInterviewer(PydanticAgent[WriteRequest, str]):
    """Interviewer agent: writes articles using the interview format.

    The output is structurally validated before it enters the issue. An
    invalid interview is retried once with the same prompt; if both attempts
    are invalid, the article fails instead of publishing malformed content.
    """

    def __init__(self, settings: Settings):
        super().__init__(
            settings=settings,
            name="interviewer",
            model_name=settings.interviewer_model,
            instructions=INTERVIEWER_INSTRUCTIONS,
            to_prompt=_write_prompt,
            postprocess=_clean_markdown,
        )

    async def run(self, request: WriteRequest) -> AgentResult[str]:
        errors: list[str] = []
        for attempt in range(1, INTERVIEW_OUTPUT_ATTEMPTS + 1):
            result = await super().run(request)
            try:
                validate_interview(
                    result.output, language=request.language
                )
            except InterviewValidationError as exc:
                errors.append(str(exc))
                logger.warning(
                    "Interviewer output rejected on attempt %d/%d: %s",
                    attempt,
                    INTERVIEW_OUTPUT_ATTEMPTS,
                    exc,
                )
                continue
            if attempt > 1:
                logger.info(
                    "Interviewer output accepted on attempt %d/%d",
                    attempt,
                    INTERVIEW_OUTPUT_ATTEMPTS,
                )
            return result

        raise InterviewValidationError(
            "Interview output failed validation after "
            f"{INTERVIEW_OUTPUT_ATTEMPTS} attempts: "
            + " | ".join(errors)
        )


class PydanticResearchAgent(ResearchAgent):
    """Granite-backed research agent: one model call per URL source."""

    def __init__(
        self,
        settings: Settings,
        *,
        fetcher: FetchFn | None = None,
    ):
        model_name = settings.research_model or settings.interviewer_model
        research_settings: ModelSettings = dict(
            _model_settings(settings) or {}
        )
        if settings.research_temperature is not None:
            research_settings["temperature"] = settings.research_temperature
        agent: PydanticAIAgent[None, str] = PydanticAIAgent(
            model=_build_model(settings, model_name),
            output_type=str,
            instructions=RESEARCH_INSTRUCTIONS,
            retries=2,
            model_settings=research_settings,
            name="research",
        )

        async def summarize(
            task: ArticleTask,
            url: str,
            title: str,
            content: str,
        ) -> str:
            prompt = build_research_prompt(
                topic=task.topic,
                keywords=task.keywords,
                url=url,
                title=title,
                content=content,
            )
            logger.info(
                "Research prompt for %s (%d characters)",
                url,
                len(prompt),
            )
            logger.debug("Research prompt for %s:\n%s", url, prompt)
            result = await agent.run(prompt)
            logger.debug("Research output for %s:\n%s", url, result.output)
            return _clean_markdown(result.output)

        super().__init__(
            fetch=fetcher or build_fetcher(settings),
            summarize=summarize,
            max_chars=settings.research_max_chars,
        )


_PROFILE_PROMPT_TEMPLATE = """\
Columnist persona (internal key, not a byline): {author_key}
Magazine language: {language}
Persona description:
{author_prompt}

Invent the stable byline name for this columnist.
"""

_ARTICLE_METADATA_PROMPT_TEMPLATE = """\
Article title: {title}
Article topic: {topic}
Author byline: {display_name}
Magazine language: {language}
Author persona:
{author_prompt}

{language_directive}
"""


class MetadataAgent:
    """Generates per-article metadata after the article has been written.

    - ``title`` and ``lead`` are extracted deterministically from the
      finished draft. The lead is a copy of the opening paragraph; the
      article keeps it.
    - The author byline is a fake, stable display name generated once per
      author voice. Profiles are cached in memory and, when a database is
      provided, persisted so the name stays stable across issues.
    - The subtitle and author bio are generated per article, validated,
      and stored. The bio is article-specific, not fixed per author.
    - The subtitle is deliberately never rendered yet (future table of
      contents); the bio is rendered by the reducer.

    When ``settings`` is given, the byline, subtitle and bio come from the
    metadata model (``AEM_METADATA_MODEL``, Granite by default) using
    LM Studio's native JSON-schema structured output with PydanticAI
    output validators instead of function tools. Without settings,
    deterministic fallbacks are used,
    which keeps the agent usable in tests and offline.
    """

    name = "metadata"

    def __init__(
        self,
        settings: Settings | None = None,
        db: Database | None = None,
    ):
        self._db = db
        self._authors_dir = (
            settings.authors_dir if settings is not None else Path("data/authors")
        )
        self._model_name = (
            settings.metadata_model if settings is not None else "fallback"
        )
        self._profiles: dict[str, AuthorProfile] = {}
        self._taken_names: set[str] = set()
        self._taken_subtitles: list[str] = []
        if db is not None:
            for profile in db.list_author_profiles():
                self._profiles[profile.author_key] = profile
                self._taken_names.add(profile.display_name.casefold())
        self._profile_agent = None
        self._sex_agent = None
        self._article_metadata_agent = None
        if settings is None:
            return
        model = _build_model(settings, settings.metadata_model)
        model_settings = _model_settings(settings)
        self._profile_agent = PydanticAIAgent(
            model=model,
            output_type=NativeOutput(AuthorProfileOut),
            deps_type=AuthorContext,
            instructions=PROFILE_INSTRUCTIONS,
            retries=2,
            model_settings=model_settings,
            name="metadata-profile",
        )

        @self._profile_agent.output_validator
        async def _check_profile(
            ctx: RunContext[AuthorContext], data: AuthorProfileOut
        ) -> AuthorProfileOut:
            return validate_author_profile(ctx.deps, data)

        self._sex_agent = PydanticAIAgent(
            model=model,
            output_type=NativeOutput(SexOut),
            instructions=SEX_INSTRUCTIONS,
            retries=2,
            model_settings=model_settings,
            name="metadata-sex",
        )

        self._article_metadata_agent = PydanticAIAgent(
            model=model,
            output_type=NativeOutput(ArticleMetadataOut),
            deps_type=SubtitleContext,
            instructions=SUBTITLE_INSTRUCTIONS,
            retries=2,
            model_settings=model_settings,
            name="metadata-article",
        )

        @self._article_metadata_agent.output_validator
        async def _check_article_metadata(
            ctx: RunContext[SubtitleContext], data: ArticleMetadataOut
        ) -> ArticleMetadataOut:
            return validate_article_metadata(ctx.deps, data)

    async def run(
        self, request: MetadataRequest
    ) -> AgentResult[ArticleMetadata]:
        draft = request.draft
        title = extract_title(draft)
        lead = extract_lead(draft)
        profile = await self._author_profile(request.task)
        article_metadata = await self._article_metadata(
            request.task,
            title,
            profile.display_name,
            language=request.language,
        )
        return AgentResult(
            output=ArticleMetadata(
                title=title,
                subtitle=article_metadata.subtitle,
                lead=lead,
                author_display_name=profile.display_name,
                author_blurb=article_metadata.blurb,
                author_portrait=profile.portrait,
            )
        )

    # -- internals ---------------------------------------------------------

    async def _author_profile(self, task: ArticleTask) -> AuthorProfile:
        """Return the stable byline for this author voice, creating it once."""
        author_key = task.author_name
        cached = self._profiles.get(author_key)
        if cached is not None:
            return await self._ensure_portrait(cached, task.author_prompt)

        stored = (
            self._db.get_author_profile(author_key) if self._db else None
        )
        if stored is not None:
            if stored.prompt_hash != prompt_hash(task.author_prompt):
                if normalize_language(task.language) == DEFAULT_LANGUAGE:
                    logger.warning(
                        "Author prompt for %r changed since its byline was "
                        "generated; keeping the stored profile for stability.",
                        author_key,
                    )
                else:
                    logger.info(
                        "Author prompt for %r differs because of the %s "
                        "language override; keeping the stored byline.",
                        author_key,
                        language_name(task.language),
                    )
            profile = await self._ensure_portrait(stored, task.author_prompt)
            self._profiles[author_key] = profile
            self._taken_names.add(profile.display_name.casefold())
            return profile

        display_name = ""
        if self._profile_agent is not None:
            prompt = _PROFILE_PROMPT_TEMPLATE.format(
                author_key=author_key,
                language=language_name(task.language),
                author_prompt=task.author_prompt.strip()
                or "No persona description available.",
            )
            try:
                logger.info("Metadata profile prompt:\n%s", prompt)
                result = await self._profile_agent.run(
                    prompt,
                    deps=AuthorContext(
                        author_key=author_key,
                        author_prompt=task.author_prompt,
                        taken_names=tuple(sorted(self._taken_names)),
                    ),
                )
                display_name = result.output.display_name.strip()
            except Exception as exc:  # enrichment must not fail an issue
                logger.warning(
                    "Metadata agent could not generate a byline for %r "
                    "(%s); using the deterministic fallback.",
                    author_key,
                    exc,
                )
        if (
            not display_name
            or display_name.casefold() in self._taken_names
        ):
            sex = fallback_sex(author_key, task.author_prompt)
            display_name = fallback_display_name(
                author_key, frozenset(self._taken_names), sex
            )
        else:
            sex = await self._infer_sex(display_name, task.author_prompt)
        portrait = str(portrait_path(self._authors_dir, author_key, sex))

        profile = AuthorProfile(
            author_key=author_key,
            display_name=display_name,
            blurb="",
            prompt_hash=prompt_hash(task.author_prompt),
            model=self._model_name,
            created_at=utc_now(),
            sex=sex,
            portrait=portrait,
        )
        self._profiles[author_key] = profile
        self._taken_names.add(display_name.casefold())
        if self._db is not None:
            try:
                self._db.upsert_author_profile(profile)
            except Exception as exc:  # enrichment must not fail an issue
                logger.warning(
                    "Could not persist the byline for %r (%s).",
                    author_key,
                    exc,
                )
        logger.info(
            "Author byline for %r: %s (%s, %s)",
            author_key,
            display_name,
            sex,
            portrait,
        )
        return profile

    async def _ensure_portrait(
        self, profile: AuthorProfile, persona: str = ""
    ) -> AuthorProfile:
        """Backfill sex/portrait for profiles created before portraits."""
        if (
            profile.portrait
            and profile.sex in {"male", "female"}
        ):
            return profile
        sex = (
            profile.sex
            if profile.sex in {"male", "female"}
            else await self._infer_sex(profile.display_name, persona)
        )
        portrait = str(
            portrait_path(self._authors_dir, profile.author_key, sex)
        )
        updated = replace(profile, sex=sex, portrait=portrait)
        self._profiles[profile.author_key] = updated
        if self._db is not None:
            try:
                self._db.upsert_author_profile(updated)
            except Exception as exc:  # enrichment must not fail an issue
                logger.warning(
                    "Could not persist the portrait for %r (%s).",
                    profile.author_key,
                    exc,
                )
        logger.info(
            "Author portrait for %r: %s (%s)",
            profile.author_key,
            portrait,
            sex,
        )
        return updated

    async def _infer_sex(self, display_name: str, persona: str = "") -> str:
        """Infer the sex implied by a byline name, with a deterministic fallback."""
        if self._sex_agent is not None:
            try:
                result = await self._sex_agent.run(
                    f"Byline name: {display_name}\n"
                    "What sex does this name imply?"
                )
                sex = result.output.sex.strip().casefold()
                if sex in {"male", "female"}:
                    logger.info(
                        "Author sex for %r: %s", display_name, sex
                    )
                    return sex
            except Exception as exc:  # enrichment must not fail an issue
                logger.warning(
                    "Metadata agent could not infer sex for %r (%s); "
                    "using the deterministic fallback.",
                    display_name,
                    exc,
                )
        sex = fallback_sex(display_name, persona)
        logger.info(
            "Author sex for %r: %s (fallback)", display_name, sex
        )
        return sex

    async def _article_metadata(
        self,
        task: ArticleTask,
        title: str,
        display_name: str,
        *,
        language: str = DEFAULT_LANGUAGE,
    ) -> ArticleMetadataOut:
        """Generate (or fall back to) the per-article subtitle and bio."""
        language = normalize_language(language)
        subtitle = ""
        blurb = ""
        if self._article_metadata_agent is not None:
            prompt = _ARTICLE_METADATA_PROMPT_TEMPLATE.format(
                title=title or "(untitled)",
                topic=task.topic,
                display_name=display_name,
                language=language_name(language),
                author_prompt=task.author_prompt.strip()
                or "No persona description available.",
                language_directive=metadata_language_directive(language),
            )
            try:
                logger.info("Metadata article prompt:\n%s", prompt)
                result = await self._article_metadata_agent.run(
                    prompt,
                    deps=SubtitleContext(
                        title=title,
                        topic=task.topic,
                        taken_subtitles=tuple(self._taken_subtitles),
                        display_name=display_name,
                        author_prompt=task.author_prompt,
                    ),
                )
                subtitle = result.output.subtitle.strip()
                blurb = result.output.blurb.strip()
            except Exception as exc:  # enrichment must not fail an issue
                logger.warning(
                    "Metadata agent could not generate metadata for "
                    "article %d (%s); using the fallback.",
                    task.position,
                    exc,
                )
        if not subtitle:
            subtitle = fallback_subtitle(task.topic, language=language)
        if not blurb:
            blurb = fallback_blurb(
                task.author_name,
                task.author_prompt,
                display_name,
                task.topic,
                language=language,
            )
        self._taken_subtitles.append(subtitle)
        return ArticleMetadataOut(subtitle=subtitle, blurb=blurb)


_INTERVIEW_CODE_FENCE = re.compile(r"(```.*?```)", re.DOTALL)
_JOURNALIST_LABEL = re.compile(
    r"(?im)^([ \t]*)(?:#{1,6}[ \t]+)?"
    r"(?:\*\*(?:Journalist|Journaliste)\s*:\*\*"
    r"|\*\*(?:Journalist|Journaliste)\*\*\s*:?"
    r"|(?:Journalist|Journaliste)\s*:?)"
    r"[ \t]*"
)


def _replace_journalist_label(markdown: str, display_name: str) -> str:
    """Replace the interview placeholder with the generated author byline."""
    def replacement(match: re.Match[str]) -> str:
        return f"{match.group(1)}**{display_name}:** "

    parts = _INTERVIEW_CODE_FENCE.split(markdown)
    return "".join(
        part
        if part.startswith("```")
        else _JOURNALIST_LABEL.sub(replacement, part)
        for part in parts
    )


def _portrait_link(portrait: str, issue_directory: Path | None) -> str:
    """Build an issue-relative link for a stored portrait path."""
    if not portrait:
        return ""
    path = Path(portrait)
    if not path.is_absolute():
        path = Path.cwd() / path
    if issue_directory is not None:
        try:
            relative = os.path.relpath(
                path, start=Path(issue_directory).resolve()
            )
            return relative.replace(os.sep, "/")
        except ValueError:
            pass
    return str(portrait).replace(os.sep, "/")


def _with_byline(
    article: GeneratedArticle,
    issue_directory: Path | None = None,
    language: str = DEFAULT_LANGUAGE,
) -> str:
    """Insert the portrait, byline and blurb after the article title.

    The article body is never modified: the lead paragraph is extracted
    into metadata for future use, but it is not rendered here because the
    article already contains it. The subtitle is also not rendered yet.
    """
    meta = article.metadata
    if meta is None:
        return article.markdown
    display_name = strip_html_tags(meta.author_display_name)
    blurb = clean_author_blurb(meta.author_blurb, display_name)
    if not display_name or not blurb:
        return article.markdown
    body = article.markdown.strip()
    if article.format_name.strip().casefold() == "interview":
        body = _replace_journalist_label(body, display_name)
    lines = body.splitlines()
    title_index: int | None = None
    for index, line in enumerate(lines):
        if line.strip().startswith("#"):
            title_index = index
            break

    header_parts: list[str] = []
    portrait_link = _portrait_link(meta.author_portrait, issue_directory)
    if portrait_link:
        header_parts.append(
            f"![{localize(language, 'Portrait of', 'Portrait de')} "
            f"{display_name}](<{portrait_link}>)"
        )
    header_parts.append(
        f"*{localize(language, 'By', 'Par')} {display_name}*"
    )
    header_parts.append(blurb)
    header = "\n\n".join(header_parts)

    if title_index is None:
        return f"{header}\n\n{body}"
    before = "\n".join(lines[: title_index + 1])
    after = "\n".join(lines[title_index + 1 :]).strip()
    return f"{before}\n\n{header}\n\n{after}".rstrip()


_FENCE_MARKER = re.compile(r"(`{3,})")
_CLOSING_FENCE_LINE = re.compile(r"^([ \t]*)(`{3,})(.*)$")


def _normalize_code_fences(markdown: str) -> str:
    """Put fenced code blocks on standalone lines.

    Local models sometimes glue a fence to the end of a paragraph or to the
    heading that follows it (``text```mermaid`` and ``````### Next``). Markdown
    then treats the fence as inline text. Split those markers onto their own
    lines so the code block is parsed and rendered correctly.
    """
    lines = markdown.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    result: list[str] = []
    in_fence = False
    opening_length = 3

    for line in lines:
        if in_fence:
            closing = _CLOSING_FENCE_LINE.match(line)
            if closing and len(closing.group(2)) >= opening_length:
                indent, marker, trailing = closing.groups()
                result.append(indent + marker)
                in_fence = False
                trailing = trailing.strip()
                if trailing:
                    result.append("")
                    result.append(trailing)
            else:
                result.append(line)
            continue

        opening = _FENCE_MARKER.search(line)
        if opening is None:
            result.append(line)
            continue

        marker = opening.group(1)
        before = line[: opening.start()].rstrip()
        after = line[opening.end() :]
        same_line_closing = _FENCE_MARKER.search(after)
        if same_line_closing and len(same_line_closing.group(1)) >= len(marker):
            code = after[: same_line_closing.start()].strip()
            trailing = after[same_line_closing.end() :].strip()
            if before:
                result.append(before)
                result.append("")
            result.append(marker)
            if code:
                result.append(code)
            result.append(same_line_closing.group(1))
            if trailing:
                result.append("")
                result.append(trailing)
            continue

        if not before:
            # The fence already starts the line (possibly indented).
            result.append(line.rstrip())
        else:
            result.append(before)
            result.append("")
            result.append(marker + after.rstrip())
        in_fence = True
        opening_length = len(marker)

    return "\n".join(result)


def concatenate_articles(request: AssemblyRequest) -> str:
    """Reducer: add the issue H1, then concatenate the article Markdown."""
    language = normalize_language(request.language)
    header = (
        f"# {request.magazine_name} - "
        + localize(
            language,
            f"Issue #{request.issue_number}",
            f"Numéro {request.issue_number}",
        )
    )
    articles = [
        _with_byline(article, request.issue_directory, language).strip()
        for article in request.articles
    ]
    if not articles:
        return header + "\n"
    assembled = "\n\n".join([header, *articles]).rstrip() + "\n"
    return _normalize_code_fences(assembled)
