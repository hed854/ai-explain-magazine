"""Prompt consolidation for the mapper, writer and reducer agents."""

from __future__ import annotations

from .models import AssemblyRequest, PlanRequest

ARTICLE_PROMPT_TEMPLATE = """Write an article about {topic} ({keywords}).
You write as {author_prompt}.
Main sources (visit websites): {sources}
The article should follow this format: {format_prompt}
The article should also follow the editorial requirements: {magazine_prompt}
"""

MAPPER_INSTRUCTIONS = """\
You are the mapper agent of a local-first markdown magazine. Your job is to \
turn the sources supplied for each article into a concrete plan.

For every source article, you must:
1. Derive a specific, interesting topic from its keywords and URLs.
2. Produce 4 to 8 keywords that define the angle of the article.
3. Pick exactly one author voice from the AUTHORS catalog.
4. Pick exactly one article format from the FORMATS catalog.

Rules:
- Plan exactly the requested number of articles and keep their 1-based order.
- Use only the exact author and format names from the catalogs.
- Match the author voice and format to the sources and the editorial line.
- Do not merge or drop source articles.
- Give the issue a short, specific title.

AUTHORS
{authors}

FORMATS
{formats}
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

REDUCER_INSTRUCTIONS = """\
You are the reducer agent of a magazine. You receive the finished articles of \
one issue and assemble them into a single, coherent Markdown magazine.

Rules:
- Start with a level-1 title containing the magazine name and issue number.
- Add a short editorial introduction and a table of contents.
- Include every supplied article, in order, preserving its content and headings.
- Keep the author voices distinct and add smooth transitions where useful.
- Do not invent extra articles or new facts.
- Return only the finished Markdown magazine, with no code fence and no commentary.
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


def build_mapper_prompt(request: PlanRequest) -> str:
    lines = [
        f"MAGAZINE: {request.magazine_name}",
        f"ISSUE: #{request.issue_number}",
        "EDITORIAL REQUIREMENTS:",
        request.magazine_prompt.strip() or "(none provided)",
        "",
        f"ARTICLES TO PLAN: {len(request.articles)}",
    ]
    for article in request.articles:
        lines.append(f"--- ARTICLE {article.position} ---")
        lines.append("keywords: " + (", ".join(article.keywords) or "(none)"))
        lines.append("urls: " + (", ".join(article.urls) or "(none)"))
    lines.extend(
        [
            "",
            f"Return exactly {len(request.articles)} planned article(s), "
            "using the same 1-based indexes.",
            "Choose one author and one format per article from the catalogs "
            "in your instructions.",
        ]
    )
    return "\n".join(lines)


def build_assembly_prompt(request: AssemblyRequest) -> str:
    lines = [
        f"MAGAZINE: {request.magazine_name}",
        f"ISSUE: #{request.issue_number} - {request.issue_title}",
        "EDITORIAL REQUIREMENTS:",
        request.magazine_prompt.strip() or "(none provided)",
        "",
        f"ARTICLES (1 to {len(request.articles)}, in order):",
    ]
    for article in request.articles:
        lines.extend(
            [
                f"===== ARTICLE {article.position} =====",
                f"Topic: {article.topic}",
                f"Author voice: {article.author_name}",
                f"Format: {article.format_name}",
                "---",
                article.markdown.strip(),
                "",
            ]
        )
    lines.append("Assemble the complete magazine now.")
    return "\n".join(lines)
