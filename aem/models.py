"""Domain models for AEM Prototype 1.

The database stores magazine metadata, issue metadata and article prompts.
Generated Markdown (and logs) live only on the filesystem.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .language import DEFAULT_LANGUAGE, language_name

MAGAZINE_PROMPT_FILENAME = "magazine.md"

ISSUE_STATUSES = ("draft", "generating", "generated", "failed")


@dataclass(frozen=True)
class Author:
    """An author voice loaded from the author prompt directory."""

    name: str
    prompt: str


@dataclass(frozen=True)
class Format:
    """An article format loaded from the format prompt directory."""

    name: str
    prompt: str


@dataclass(frozen=True)
class Magazine:
    id: int
    name: str
    slug: str
    directory: Path
    created_at: str
    language: str = DEFAULT_LANGUAGE

    @property
    def language_name(self) -> str:
        return language_name(self.language)

    @property
    def prompt_path(self) -> Path:
        return self.directory / MAGAZINE_PROMPT_FILENAME

    def read_prompt(self) -> str:
        """Read the magazine prompt from disk (empty file/missing file -> '')."""
        try:
            return self.prompt_path.read_text(encoding="utf-8").strip()
        except (FileNotFoundError, OSError, UnicodeDecodeError):
            return ""


@dataclass(frozen=True)
class Issue:
    id: int
    magazine_id: int
    number: int
    directory: Path
    title: str | None
    status: str
    created_at: str
    generated_at: str | None = None

    @property
    def markdown_path(self) -> Path:
        return self.directory / f"issue-{self.number:03d}.md"

    @property
    def html_path(self) -> Path:
        return self.directory / f"issue-{self.number:03d}.html"

    @property
    def assets_dir(self) -> Path:
        return self.directory / "assets"

    @property
    def log_path(self) -> Path:
        return self.directory / "generation.log"

    @property
    def directory_name(self) -> str:
        return f"{self.number:03d}"


@dataclass(frozen=True)
class ArticleSource:
    """Sources supplied by the user for one article."""

    keywords: tuple[str, ...] = ()
    urls: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.keywords and not self.urls:
            raise ValueError("An article needs at least one keyword or URL.")

    @property
    def label(self) -> str:
        parts: list[str] = []
        if self.keywords:
            parts.append("keywords: " + ", ".join(self.keywords))
        if self.urls:
            parts.append("urls: " + ", ".join(self.urls))
        return " | ".join(parts)


@dataclass(frozen=True)
class Article:
    id: int
    issue_id: int
    position: int
    input_keywords: tuple[str, ...] = ()
    input_urls: tuple[str, ...] = ()
    topic: str = ""
    keywords: tuple[str, ...] = ()
    author_name: str | None = None
    format_name: str | None = None
    prompt: str = ""


@dataclass(frozen=True)
class ArticleSourceView:
    """Article sources as seen by the mapper agent (no prompt yet)."""

    position: int
    keywords: tuple[str, ...]
    urls: tuple[str, ...]


@dataclass(frozen=True)
class PlanRequest:
    magazine_name: str
    magazine_prompt: str
    issue_number: int
    articles: tuple[ArticleSourceView, ...]
    authors: tuple[Author, ...]
    formats: tuple[Format, ...]
    language: str = DEFAULT_LANGUAGE


@dataclass(frozen=True)
class ArticleTask:
    """One planned article, passed through the per-article step chain."""

    position: int
    topic: str
    keywords: tuple[str, ...]
    author_name: str
    format_name: str
    prompt: str
    urls: tuple[str, ...] = ()
    author_prompt: str = ""
    language: str = DEFAULT_LANGUAGE


@dataclass(frozen=True)
class WriteRequest:
    """Input for the writer/interviewer agents."""

    task: ArticleTask
    research: str = ""
    language: str = DEFAULT_LANGUAGE


@dataclass(frozen=True)
class ResearchSourceSummary:
    """One URL source fetched and summarized by the research agent.

    ``summary`` is the model-generated prose for this source. ``error`` is
    set instead when fetching or summarizing failed; the other sources are
    still processed.
    """

    url: str
    title: str = ""
    summary: str = ""
    error: str = ""


@dataclass(frozen=True)
class ResearchResult:
    """Per-article research output, one entry per URL source."""

    sources: tuple[ResearchSourceSummary, ...] = ()


@dataclass(frozen=True)
class ArticleMetadata:
    """Per-article metadata produced after the article has been written.

    ``title`` and ``lead`` are extracted deterministically from the draft
    (the lead is a copy: the article keeps its opening paragraph). The
    author display name is a stable fake identity cached per author voice;
    the ``author_blurb`` is generated per article. The ``subtitle`` is
    stored but deliberately not rendered yet; it is meant for a future
    magazine table of contents.
    """

    title: str = ""
    subtitle: str = ""
    lead: str = ""
    author_display_name: str = ""
    author_blurb: str = ""
    author_portrait: str = ""


@dataclass(frozen=True)
class AuthorProfile:
    """Stable byline identity cached for one author voice.

    ``author_key`` is the internal catalog name (the author prompt file
    stem, e.g. ``detective``); ``display_name`` is the fake human name
    shown to readers; ``sex`` and ``portrait`` select the matching image.
    ``blurb`` is a legacy column kept for database compatibility; per-article
    blurbs live in ``ArticleMetadata``.
    """

    author_key: str
    display_name: str
    blurb: str
    prompt_hash: str
    model: str
    created_at: str
    sex: str = ""
    portrait: str = ""


@dataclass(frozen=True)
class MetadataRequest:
    """Input for the metadata agent, after an article has been written."""

    task: ArticleTask
    draft: str
    research: str = ""
    language: str = DEFAULT_LANGUAGE


@dataclass(frozen=True)
class GeneratedArticle:
    position: int
    topic: str
    author_name: str
    format_name: str
    markdown: str
    metadata: ArticleMetadata | None = None


@dataclass(frozen=True)
class AssemblyRequest:
    magazine_name: str
    magazine_prompt: str
    issue_number: int
    issue_title: str
    articles: tuple[GeneratedArticle, ...]
    issue_directory: Path | None = None
    language: str = DEFAULT_LANGUAGE


@dataclass(frozen=True)
class ArticlePlanUpdate:
    position: int
    topic: str
    keywords: tuple[str, ...]
    author_name: str
    format_name: str
    prompt: str


@dataclass(frozen=True)
class ArticlePromptPreview:
    position: int
    topic: str
    author_name: str
    format_name: str
    prompt: str


@dataclass(frozen=True)
class DryRunResult:
    title: str
    prompts: tuple[ArticlePromptPreview, ...]


@dataclass(frozen=True)
class GenerationResult:
    issue: Issue
    title: str
    markdown: str
    markdown_path: Path
