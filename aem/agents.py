"""Agents for the mapper, writer, metadata and reducer stages.

All pipeline steps share one minimal contract::

    await agent.run(request) -> AgentResult[Output]

Deterministic steps use :class:`NotAgent`; LLM-backed steps use
:class:`PydanticAgent` or one of its thin subclasses.
"""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass
from typing import Any, Callable, Generic, Protocol, TypeVar
from urllib.parse import urlsplit

from pydantic_ai import Agent as PydanticAIAgent
from pydantic_ai import NativeOutput, RunContext
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import ModelSettings

from .config import Settings
from .db import Database, utc_now
from .metadata import (
    AuthorContext,
    SubtitleContext,
    extract_lead,
    extract_title,
    fallback_blurb,
    fallback_display_name,
    fallback_subtitle,
    prompt_hash,
    validate_author_profile,
    validate_subtitle,
)
from .models import (
    ArticleMetadata,
    ArticleTask,
    AssemblyRequest,
    AuthorProfile,
    GeneratedArticle,
    MetadataRequest,
    PlanRequest,
    WriteRequest,
)
from .prompts import (
    INTERVIEWER_INSTRUCTIONS,
    PROFILE_INSTRUCTIONS,
    SUBTITLE_INSTRUCTIONS,
    WRITER_INSTRUCTIONS,
)
from .schemas import ArticleMetadataOut, AuthorProfileOut, MagazinePlan, PlannedArticle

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
    return cleaned


def _identity(value: OutputT) -> OutputT:
    return value


def _write_prompt(request: WriteRequest) -> str:
    """Build the writer prompt, appending research notes when available."""
    research = request.research.strip()
    if not research:
        return request.task.prompt
    return f"{request.task.prompt.rstrip()}\n\nResearch notes:\n{research}\n"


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
            title=(
                f"{request.magazine_name} - Issue #{request.issue_number}"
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


class PydanticInterviewer(PydanticAgent[WriteRequest, str]):
    """Interviewer agent: writes articles using the interview format."""

    def __init__(self, settings: Settings):
        super().__init__(
            settings=settings,
            name="interviewer",
            model_name=settings.interviewer_model,
            instructions=INTERVIEWER_INSTRUCTIONS,
            to_prompt=_write_prompt,
            postprocess=_clean_markdown,
            empty_error="The interviewer agent returned an empty article.",
        )


_PROFILE_PROMPT_TEMPLATE = """\
Columnist persona (internal key, not a byline): {author_key}
Persona description:
{author_prompt}

Invent the byline name and write the bio.
"""

_SUBTITLE_PROMPT_TEMPLATE = """\
Article title: {title}
Article topic: {topic}

Write the subtitle for this article.
"""


class MetadataAgent:
    """Generates per-article metadata after the article has been written.

    - ``title`` and ``lead`` are extracted deterministically from the
      finished draft. The lead is a copy of the opening paragraph; the
      article keeps it.
    - The author byline (a fake, stable display name plus a short bio) is
      generated once per author voice. Profiles are cached in memory and,
      when a database is provided, persisted so the name stays stable
      across issues.
    - The subtitle is generated per article, validated, stored, and
      deliberately never rendered yet (future table of contents).

    When ``settings`` is given, the byline and subtitle come from the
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
        self._subtitle_agent = None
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

        self._subtitle_agent = PydanticAIAgent(
            model=model,
            output_type=NativeOutput(ArticleMetadataOut),
            deps_type=SubtitleContext,
            instructions=SUBTITLE_INSTRUCTIONS,
            retries=2,
            model_settings=model_settings,
            name="metadata-subtitle",
        )

        @self._subtitle_agent.output_validator
        async def _check_subtitle(
            ctx: RunContext[SubtitleContext], data: ArticleMetadataOut
        ) -> ArticleMetadataOut:
            return validate_subtitle(ctx.deps, data)

    async def run(
        self, request: MetadataRequest
    ) -> AgentResult[ArticleMetadata]:
        draft = request.draft
        title = extract_title(draft)
        lead = extract_lead(draft)
        profile = await self._author_profile(request.task)
        subtitle = await self._subtitle(request.task, title)
        return AgentResult(
            output=ArticleMetadata(
                title=title,
                subtitle=subtitle,
                lead=lead,
                author_display_name=profile.display_name,
                author_blurb=profile.blurb,
            )
        )

    # -- internals ---------------------------------------------------------

    async def _author_profile(self, task: ArticleTask) -> AuthorProfile:
        """Return the stable byline for this author voice, creating it once."""
        author_key = task.author_name
        cached = self._profiles.get(author_key)
        if cached is not None:
            return cached

        stored = (
            self._db.get_author_profile(author_key) if self._db else None
        )
        if stored is not None:
            if stored.prompt_hash != prompt_hash(task.author_prompt):
                logger.warning(
                    "Author prompt for %r changed since its byline was "
                    "generated; keeping the stored profile for stability.",
                    author_key,
                )
            self._profiles[author_key] = stored
            self._taken_names.add(stored.display_name.casefold())
            return stored

        display_name = ""
        blurb = ""
        if self._profile_agent is not None:
            prompt = _PROFILE_PROMPT_TEMPLATE.format(
                author_key=author_key,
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
                blurb = result.output.blurb.strip()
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
            display_name = fallback_display_name(
                author_key, frozenset(self._taken_names)
            )
            blurb = ""
        if not blurb:
            blurb = fallback_blurb(
                author_key, task.author_prompt, display_name
            )

        profile = AuthorProfile(
            author_key=author_key,
            display_name=display_name,
            blurb=blurb,
            prompt_hash=prompt_hash(task.author_prompt),
            model=self._model_name,
            created_at=utc_now(),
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
            "Author byline for %r: %s", author_key, display_name
        )
        return profile

    async def _subtitle(self, task: ArticleTask, title: str) -> str:
        """Generate (or fall back to) the article subtitle."""
        subtitle = ""
        if self._subtitle_agent is not None:
            prompt = _SUBTITLE_PROMPT_TEMPLATE.format(
                title=title or "(untitled)",
                topic=task.topic,
            )
            try:
                logger.info("Metadata subtitle prompt:\n%s", prompt)
                result = await self._subtitle_agent.run(
                    prompt,
                    deps=SubtitleContext(
                        title=title,
                        topic=task.topic,
                        taken_subtitles=tuple(self._taken_subtitles),
                    ),
                )
                subtitle = result.output.subtitle.strip()
            except Exception as exc:  # enrichment must not fail an issue
                logger.warning(
                    "Metadata agent could not generate a subtitle for "
                    "article %d (%s); using the fallback.",
                    task.position,
                    exc,
                )
        if not subtitle:
            subtitle = fallback_subtitle(task.topic)
        self._taken_subtitles.append(subtitle)
        return subtitle


def _with_byline(article: GeneratedArticle) -> str:
    """Insert the byline and blurb after the article title.

    The article body is never modified: the lead paragraph is extracted
    into metadata for future use, but it is not rendered here because the
    article already contains it. The subtitle is also not rendered yet.
    """
    meta = article.metadata
    if (
        meta is None
        or not meta.author_display_name
        or not meta.author_blurb
    ):
        return article.markdown
    body = article.markdown.strip()
    lines = body.splitlines()
    title_index: int | None = None
    for index, line in enumerate(lines):
        if line.strip().startswith("#"):
            title_index = index
            break
    header = (
        f"*By {meta.author_display_name}*\n\n"
        f"{meta.author_blurb}"
    )
    if title_index is None:
        return f"{header}\n\n{body}"
    before = "\n".join(lines[: title_index + 1])
    after = "\n".join(lines[title_index + 1 :]).strip()
    return f"{before}\n\n{header}\n\n{after}".rstrip()


def concatenate_articles(request: AssemblyRequest) -> str:
    """Reducer: add the issue H1, then concatenate the article Markdown."""
    header = (
        f"# {request.magazine_name} - Issue #{request.issue_number}"
    )
    articles = [_with_byline(article).strip() for article in request.articles]
    if not articles:
        return header + "\n"
    return "\n\n".join([header, *articles]).rstrip() + "\n"
