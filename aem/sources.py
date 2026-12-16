"""YAML sources sheets for new issues, and the editor launcher."""

from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path

import yaml

from .models import ArticleSource


class SourceSheetError(ValueError):
    """A user-facing error in a YAML sources sheet or editor setup."""


_TOP_LEVEL_FIELDS = {"articles"}
_ARTICLE_FIELDS = {"keywords", "urls"}


def build_source_template(article_count: int) -> str:
    """Return an empty YAML sources sheet with one block per article."""
    if article_count < 1:
        raise ValueError("An article count must be at least 1.")
    blocks = "\n".join(
        "  - keywords: []\n    urls: []" for _ in range(article_count)
    )
    return (
        "# AEM issue sources\n"
        "# One list item per article, in order. Each article needs at least one\n"
        "# keyword or URL. Add or remove list items to change the number of\n"
        "# articles. Inline lists such as [local-first, ai] are accepted.\n"
        "\n"
        "articles:\n"
        f"{blocks}\n"
        "\n"
        "# Example:\n"
        "#   - keywords: [local-first, ai]\n"
        "#     urls:\n"
        "#       - https://example.com/article\n"
        "#       - https://example.org/report\n"
    )


def parse_sources_sheet(text: str) -> list[ArticleSource]:
    """Parse and validate a YAML sources sheet."""
    try:
        document = yaml.load(text, Loader=yaml.BaseLoader)
    except yaml.YAMLError as exc:
        raise SourceSheetError(_yaml_error_message(exc)) from exc

    if document is None:
        raise SourceSheetError("The sources sheet is empty.")
    if not isinstance(document, dict):
        raise SourceSheetError(
            "The sources sheet must be a mapping with an 'articles' list."
        )

    unknown_top = [key for key in document if key not in _TOP_LEVEL_FIELDS]
    if unknown_top:
        raise SourceSheetError(
            "Unknown top-level field(s): "
            + ", ".join(repr(key) for key in unknown_top)
            + ". Only 'articles' is allowed."
        )
    if "articles" not in document:
        raise SourceSheetError("Missing required field 'articles'.")

    raw_articles = document["articles"]
    if not isinstance(raw_articles, list):
        raise SourceSheetError(
            "'articles' must be a list of article mappings."
        )
    if not raw_articles:
        raise SourceSheetError("At least one article is required.")

    sources: list[ArticleSource] = []
    for position, raw_article in enumerate(raw_articles, start=1):
        if not isinstance(raw_article, dict):
            raise SourceSheetError(
                f"Article {position} must be a mapping with "
                "'keywords' and/or 'urls'."
            )
        unknown = [
            key for key in raw_article if key not in _ARTICLE_FIELDS
        ]
        if unknown:
            raise SourceSheetError(
                f"Article {position}: unknown field(s): "
                + ", ".join(repr(key) for key in unknown)
                + ". Only 'keywords' and 'urls' are allowed."
            )

        keywords = _normalize_items(
            raw_article.get("keywords", []),
            article=position,
            field="keywords",
        )
        urls = _normalize_items(
            raw_article.get("urls", []),
            article=position,
            field="urls",
        )
        if not keywords and not urls:
            raise SourceSheetError(
                f"Article {position} needs at least one keyword or URL."
            )
        sources.append(ArticleSource(keywords=keywords, urls=urls))
    return sources


def _normalize_items(
    raw: object,
    *,
    article: int,
    field: str,
) -> tuple[str, ...]:
    if not isinstance(raw, list):
        raise SourceSheetError(
            f"Article {article}: '{field}' must be a YAML list of strings."
        )
    items: list[str] = []
    seen: set[str] = set()
    for index, value in enumerate(raw, start=1):
        if not isinstance(value, str):
            raise SourceSheetError(
                f"Article {article}: '{field}' item {index} "
                "must be a string."
            )
        cleaned = value.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            items.append(cleaned)
    return tuple(items)


def _yaml_error_message(exc: yaml.YAMLError) -> str:
    mark = getattr(exc, "problem_mark", None)
    problem = getattr(exc, "problem", None)
    if mark is not None and problem:
        return (
            f"Invalid YAML at line {mark.line + 1}, "
            f"column {mark.column + 1}: {problem}."
        )
    return f"Invalid YAML: {str(exc).strip()}"


def editor_command() -> list[str]:
    """Return the editor command from VISUAL/EDITOR or a platform fallback."""
    raw = (
        os.environ.get("VISUAL", "").strip()
        or os.environ.get("EDITOR", "").strip()
    )
    if raw:
        try:
            command = _split_command(raw)
        except ValueError as exc:
            raise SourceSheetError(
                f"Invalid VISUAL/EDITOR command: {exc}"
            ) from exc
        if command:
            return command
    if os.name == "nt":
        return ["notepad"]
    return ["vi"]


def _split_command(raw: str) -> list[str]:
    if os.name == "nt":
        parts = shlex.split(raw, posix=False)
        command: list[str] = []
        for part in parts:
            if (
                len(part) >= 2
                and part[0] == part[-1]
                and part[0] in {'"', "'"}
            ):
                part = part[1:-1]
            if part:
                command.append(part)
        return command
    return shlex.split(raw)


def edit_file_in_editor(path: Path) -> None:
    """Open a file in the user's editor and wait for it to close."""
    command = [*editor_command(), str(path)]
    try:
        subprocess.run(command, check=False)
    except OSError as exc:
        raise SourceSheetError(
            f"Could not start editor {command[0]!r}: {exc}"
        ) from exc
