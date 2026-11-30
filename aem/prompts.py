"""Prompt consolidation for the interviewer and writer agents."""

from __future__ import annotations

ARTICLE_PROMPT_TEMPLATE = """Write an article about {topic} ({keywords}).
You write as {author_prompt}.
Main sources (visit websites): {sources}
The article should follow this format: {format_prompt}
The article should also follow the editorial requirements: {magazine_prompt}
"""

WRITER_INSTRUCTIONS = """\
You are a magazine writer. Follow the article prompt exactly: topic, sources, \
author voice, article format and editorial requirements.

Rules:
- Write the finished article in Markdown, starting with a level-2 heading.
- Respect the requested format and length instructions.
- Stay in the requested author voice for the whole article.
- Return only the article: no preamble, no explanation, no code fence around \
the whole document.
- Do not invent precise facts, quotes, dates or statistics. If the sources are \
only keywords or URLs you cannot read, write carefully and generically.
"""

INTERVIEWER_INSTRUCTIONS = """\
You are a magazine interviewer. The article is an interview between a \
journalist and a topic expert. Follow the article prompt exactly: topic, \
sources, author voice, interview format and editorial requirements.

Rules:
- Write the finished interview in Markdown, starting with a level-2 heading.
- Follow the question-and-answer structure requested by the format prompt.
- Keep the journalist and the expert consistent throughout the interview.
- Return only the interview: no preamble, no explanation, no code fence.
- Do not invent precise facts, quotes, dates or statistics. Base the answers \
on the supplied sources; if they are only keywords or URLs, stay generic.
"""


def format_sources(urls: tuple[str, ...] | list[str], keywords: tuple[str, ...] | list[str]) -> str:
    """Render the user sources for the article prompt."""
    parts: list[str] = []
    if urls:
        parts.append(", ".join(urls))
    if keywords:
        parts.append("keywords: " + ", ".join(keywords))
    return "; ".join(parts) if parts else "none"


def build_article_prompt(
    *,
    topic: str,
    keywords: tuple[str, ...] | list[str],
    sources: str,
    author_prompt: str,
    format_prompt: str,
    magazine_prompt: str,
) -> str:
    """Consolidate the article prompt exactly as described in the spec."""
    return ARTICLE_PROMPT_TEMPLATE.format(
        topic=topic.strip(),
        keywords=", ".join(keywords),
        author_prompt=author_prompt.strip(),
        sources=sources.strip() or "none",
        format_prompt=format_prompt.strip(),
        magazine_prompt=magazine_prompt.strip()
        or "No specific editorial requirements.",
    )
