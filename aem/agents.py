"""Agents for the mapper, interviewer, writer and reducer stages.

The mapper and reducer are deterministic ``NotAgent`` instances. The
interviewer and writer are PydanticAI agents. ``NotAgent`` exposes the same
minimal ``await agent.run(input).output`` interface as a PydanticAI agent.
"""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass
from typing import Callable, Generic, TypeVar
from urllib.parse import urlsplit

from pydantic_ai import Agent
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import ModelSettings

from .config import Settings
from .models import AssemblyRequest, PlanRequest
from .prompts import INTERVIEWER_INSTRUCTIONS, WRITER_INSTRUCTIONS
from .schemas import MagazinePlan, PlannedArticle

logger = logging.getLogger(__name__)

InputT = TypeVar("InputT")
OutputT = TypeVar("OutputT")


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


@dataclass(frozen=True)
class NotAgentResult(Generic[OutputT]):
    """Minimal stand-in for PydanticAI's ``AgentRunResult``."""

    output: OutputT


class NotAgent(Generic[InputT, OutputT]):
    """Mimic ``Agent.run(...).output`` with a pure, synchronous function."""

    def __init__(self, function: Callable[[InputT], OutputT]):
        self._function = function

    async def run(self, input: InputT) -> NotAgentResult[OutputT]:
        return NotAgentResult(output=self._function(input))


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
        super().__init__(self._plan)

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


class PydanticWriter:
    """Writer agent: turns one consolidated article prompt into Markdown."""

    def __init__(self, settings: Settings):
        self._agent: Agent[None, str] = Agent(
            model=_build_model(settings, settings.writer_model),
            output_type=str,
            instructions=WRITER_INSTRUCTIONS,
            retries=2,
            model_settings=_model_settings(settings),
            name="writer",
        )

    async def write(self, prompt: str) -> str:
        logger.info("Writer prompt:\n%s", prompt)
        result = await self._agent.run(prompt)
        logger.debug("Writer output:\n%s", result.output)
        article = _clean_markdown(result.output)
        if not article:
            raise RuntimeError("The writer agent returned an empty article.")
        return article


class PydanticInterviewer:
    """Interviewer agent: writes articles using the interview format."""

    def __init__(self, settings: Settings):
        self._agent: Agent[None, str] = Agent(
            model=_build_model(settings, settings.interviewer_model),
            output_type=str,
            instructions=INTERVIEWER_INSTRUCTIONS,
            retries=2,
            model_settings=_model_settings(settings),
            name="interviewer",
        )

    async def write(self, prompt: str) -> str:
        logger.info("Interviewer prompt:\n%s", prompt)
        result = await self._agent.run(prompt)
        logger.debug("Interviewer output:\n%s", result.output)
        article = _clean_markdown(result.output)
        if not article:
            raise RuntimeError(
                "The interviewer agent returned an empty article."
            )
        return article


def concatenate_articles(request: AssemblyRequest) -> str:
    """Reducer: add the issue H1, then concatenate the article Markdown."""
    header = (
        f"# {request.magazine_name} - Issue #{request.issue_number}"
    )
    articles = [article.markdown.strip() for article in request.articles]
    if not articles:
        return header + "\n"
    return "\n\n".join([header, *articles]).rstrip() + "\n"
