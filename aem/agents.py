"""Agents for the mapper, writer and reducer stages.

Mapper and writer are PydanticAI agents. The reducer is a deterministic
``NotAgent``: it shares the minimal ``await agent.run(input).output`` interface
but performs no LLM call.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Generic, Iterable, TypeVar

from pydantic_ai import Agent, ModelRetry, RunContext
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import ModelSettings

from .config import Settings
from .models import AssemblyRequest, Author, Format, PlanRequest
from .prompts import (
    MAPPER_INSTRUCTIONS,
    WRITER_INSTRUCTIONS,
    build_mapper_prompt,
)
from .schemas import MagazinePlan

logger = logging.getLogger(__name__)

InputT = TypeVar("InputT")


@dataclass(frozen=True)
class MapperDeps:
    article_count: int
    author_names: frozenset[str]
    format_names: frozenset[str]


def _build_model(settings: Settings, model_name: str) -> OpenAIChatModel:
    """Create an OpenAI-compatible model pointing at LM Studio (or similar)."""
    provider = OpenAIProvider(
        base_url=settings.base_url.rstrip("/"),
        api_key=settings.api_key or "lm-studio",
    )
    return OpenAIChatModel(model_name, provider=provider)


def _model_settings(settings: Settings) -> ModelSettings | None:
    if settings.temperature is None:
        return None
    return ModelSettings(temperature=settings.temperature)


def _clean_markdown(text: str) -> str:
    """Strip a single outer code fence that some local models like to add."""
    cleaned = text.strip()
    lines = cleaned.splitlines()
    if len(lines) >= 3 and lines[0].strip() in {"```", "```markdown", "```md"}:
        if lines[-1].strip() == "```":
            cleaned = "\n".join(lines[1:-1]).strip()
    return cleaned


def _catalog(items: Iterable[Author | Format]) -> str:
    rendered = [f"- {item.name}: {item.prompt}" for item in items]
    return "\n".join(rendered) if rendered else "(no entries available)"


class PydanticMapper:
    """Mapper agent: plans topics, keywords, authors and formats."""

    def __init__(
        self,
        settings: Settings,
        authors: Iterable[Author],
        formats: Iterable[Format],
    ):
        author_list = tuple(authors)
        format_list = tuple(formats)
        self._author_names = frozenset(author.name for author in author_list)
        self._format_names = frozenset(item.name for item in format_list)
        if not self._author_names:
            raise ValueError("No author prompts available.")
        if not self._format_names:
            raise ValueError("No format prompts available.")

        instructions = MAPPER_INSTRUCTIONS.format(
            authors=_catalog(sorted(author_list, key=lambda a: a.name)),
            formats=_catalog(sorted(format_list, key=lambda f: f.name)),
        )

        self._agent: Agent[MapperDeps, MagazinePlan] = Agent(
            model=_build_model(settings, settings.mapper_model),
            output_type=MagazinePlan,
            deps_type=MapperDeps,
            instructions=instructions,
            retries=2,
            model_settings=_model_settings(settings),
            name="mapper",
        )

        @self._agent.output_validator
        def validate_plan(
            ctx: RunContext[MapperDeps], plan: MagazinePlan
        ) -> MagazinePlan:
            expected = set(range(1, ctx.deps.article_count + 1))
            indexes = [article.index for article in plan.articles]

            if len(plan.articles) != ctx.deps.article_count:
                raise ModelRetry(
                    f"Expected exactly {ctx.deps.article_count} articles, "
                    f"got {len(plan.articles)}."
                )
            if len(indexes) != len(set(indexes)) or set(indexes) != expected:
                raise ModelRetry(
                    "Article indexes must be exactly "
                    f"{sorted(expected)} but were {indexes}."
                )
            if not plan.title.strip():
                raise ModelRetry("The issue title must not be empty.")

            for article in plan.articles:
                if not article.topic.strip():
                    raise ModelRetry(
                        f"Article {article.index} has an empty topic."
                    )
                if not article.keywords:
                    raise ModelRetry(
                        f"Article {article.index} needs at least one keyword."
                    )
                if article.author not in ctx.deps.author_names:
                    raise ModelRetry(
                        f"Unknown author {article.author!r} for article "
                        f"{article.index}. Use one of "
                        f"{sorted(ctx.deps.author_names)}."
                    )
                if article.format not in ctx.deps.format_names:
                    raise ModelRetry(
                        f"Unknown format {article.format!r} for article "
                        f"{article.index}. Use one of "
                        f"{sorted(ctx.deps.format_names)}."
                    )
            return plan

    async def plan(self, request: PlanRequest) -> MagazinePlan:
        prompt = build_mapper_prompt(request)
        logger.debug("Mapper prompt:\n%s", prompt)
        result = await self._agent.run(
            prompt,
            deps=MapperDeps(
                article_count=len(request.articles),
                author_names=self._author_names,
                format_names=self._format_names,
            ),
        )
        logger.debug("Mapper output: %s", result.output)
        return result.output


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
        logger.debug("Writer prompt:\n%s", prompt)
        result = await self._agent.run(prompt)
        logger.debug("Writer output:\n%s", result.output)
        article = _clean_markdown(result.output)
        if not article:
            raise RuntimeError("The writer agent returned an empty article.")
        return article


@dataclass(frozen=True)
class NotAgentResult:
    """Minimal stand-in for PydanticAI's ``AgentRunResult``."""

    output: str


class NotAgent(Generic[InputT]):
    """Mimic ``Agent.run(...).output`` with a pure, synchronous function."""

    def __init__(self, function: Callable[[InputT], str]):
        self._function = function

    async def run(self, input: InputT) -> NotAgentResult:
        return NotAgentResult(output=self._function(input))


def concatenate_articles(request: AssemblyRequest) -> str:
    """Reducer: concatenate the article Markdown and nothing else."""
    articles = [article.markdown.strip() for article in request.articles]
    if not articles:
        return ""
    return "\n\n".join(articles).rstrip() + "\n"
