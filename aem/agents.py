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
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import ModelSettings

from .config import Settings
from .models import (
    ArticleMetadata,
    AssemblyRequest,
    MetadataRequest,
    PlanRequest,
    WriteRequest,
)
from .prompts import INTERVIEWER_INSTRUCTIONS, WRITER_INSTRUCTIONS
from .schemas import MagazinePlan, PlannedArticle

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


class MetadataAgent:
    """Placeholder metadata agent: currently produces no metadata.

    It implements the shared agent contract so the metadata step can already
    be part of the pipeline. Replace ``run`` with a real implementation later.
    """

    name = "metadata"

    async def run(
        self, request: MetadataRequest
    ) -> AgentResult[ArticleMetadata]:
        return AgentResult(output=ArticleMetadata())


def concatenate_articles(request: AssemblyRequest) -> str:
    """Reducer: add the issue H1, then concatenate the article Markdown."""
    header = (
        f"# {request.magazine_name} - Issue #{request.issue_number}"
    )
    articles = [article.markdown.strip() for article in request.articles]
    if not articles:
        return header + "\n"
    return "\n\n".join([header, *articles]).rstrip() + "\n"
