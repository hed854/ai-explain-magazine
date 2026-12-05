"""Deterministic web fetching and Markdown rendering for the research step.

The research feature is deliberately split in two:

* this module fetches one URL at a time and renders the final Markdown file;
* :class:`aem.agents.ResearchAgent` only asks the model to summarize the
  fetched text of one URL.

The model never chooses sources, their order, headings or filenames. That
keeps ``research-xx.md`` deterministic for the same fetched text and model
outputs.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Awaitable, Callable

from .config import Settings
from .models import ArticleTask, ResearchSourceSummary

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FetchedPage:
    """Readable text fetched from one URL."""

    url: str
    title: str = ""
    content: str = ""


FetchFn = Callable[[str], Awaitable[FetchedPage]]


def truncate_source(text: str, max_chars: int) -> str:
    """Trim a fetched page before it is sent to the local model.

    The marker makes truncation visible to the model and to a human reading
    the research notes. ``max_chars <= 0`` disables truncation.
    """
    cleaned = text.strip()
    if max_chars <= 0 or len(cleaned) <= max_chars:
        return cleaned
    return (
        cleaned[:max_chars].rstrip()
        + f"\n\n[Source truncated after {max_chars} characters.]"
    )


def _keywords(task: ArticleTask) -> str:
    return ", ".join(task.keywords) if task.keywords else "none"


def _error_line(error: str) -> str:
    """Keep a multi-line exception readable inside a Markdown blockquote."""
    return error.strip().replace("\r\n", "\n").replace("\n", " ")


def render_research_markdown(
    task: ArticleTask,
    sources: tuple[ResearchSourceSummary, ...] | list[ResearchSourceSummary],
    *,
    include_errors: bool = True,
) -> str:
    """Render research notes deterministically from per-source summaries.

    Source numbers always follow the order of ``task.urls``. When
    ``include_errors`` is false, failed sources are omitted from the writer
    handoff but the remaining sources keep their original numbers.
    """
    lines = [
        f"# Research notes - Article {task.position:02d}",
        "",
        f"- Topic: {task.topic}",
        f"- Keywords: {_keywords(task)}",
        f"- Author: {task.author_name}",
        f"- Format: {task.format_name}",
    ]

    rendered = 0
    for index, source in enumerate(sources, start=1):
        if source.error and not include_errors:
            continue
        if not source.summary and not source.error:
            continue
        rendered += 1
        lines.extend(["", f"## Source {index} - {source.url}", ""])
        if source.title:
            title = source.title.strip().replace("\r\n", " ").replace("\n", " ")
            lines.extend([f"**Title:** {title}", ""])
        if source.summary:
            summary = source.summary.strip().replace("\r\n", "\n")
            lines.extend(["### Summary", "", summary])
        else:
            lines.extend(
                [
                    "**Status:** fetch or summary failed",
                    "",
                    f"> {_error_line(source.error)}",
                ]
            )

    if rendered == 0:
        lines.extend(["", "No readable source summaries were produced."])

    return "\n".join(lines).rstrip() + "\n"


def build_fetcher(settings: Settings) -> FetchFn:
    """Build the deterministic URL fetcher used by the research agent.

    PydanticAI's local web-fetch tool runs in this Python process (unlike
    LM Studio plugins), so the extracted text, timeout and truncation are
    under our control. The optional import keeps commands that never
    research (``--dry-run``, ``list``, ``self-check``) usable even when the
    web-fetch extra is missing.
    """
    try:
        from pydantic_ai.common_tools.web_fetch import WebFetchLocalTool
    except ImportError as exc:  # pragma: no cover - depends on installation
        raise RuntimeError(
            "The research step needs the PydanticAI web-fetch extra. "
            'Install it with: pip install "pydantic-ai[web-fetch]"'
        ) from exc

    tool = WebFetchLocalTool(
        max_content_length=None,
        allow_local_urls=settings.research_allow_local_urls,
        timeout=max(1, int(settings.research_timeout)),
    )

    async def fetch(url: str) -> FetchedPage:
        result = await tool(url)
        if isinstance(result, dict):
            return FetchedPage(
                url=str(result.get("url") or url),
                title=str(result.get("title") or ""),
                content=str(result.get("content") or ""),
            )
        media_type = getattr(result, "media_type", "binary")
        raise RuntimeError(
            "Unsupported binary content "
            f"({media_type}); only text and HTML sources are supported."
        )

    return fetch
