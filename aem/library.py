"""Load author and format prompts from their prompt directories."""

from __future__ import annotations

from pathlib import Path

from .language import DEFAULT_LANGUAGE, normalize_language
from .models import Author, Format

TEXT_SUFFIXES = {"", ".md", ".markdown", ".txt", ".prompt"}


def language_prompt_dir(directory: Path, language: str) -> Path | None:
    """Return the optional language override directory for a catalog."""
    language = normalize_language(language)
    if language == DEFAULT_LANGUAGE:
        return None
    candidate = Path(directory) / language
    return candidate if candidate.is_dir() else None


def _load_directory(directory: Path, prompts: dict[str, str]) -> None:
    if not directory.is_dir():
        return
    for path in sorted(directory.iterdir(), key=lambda item: item.name.casefold()):
        if not path.is_file():
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        try:
            content = path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            continue
        if not content:
            continue
        prompts[path.stem] = content


def load_prompt_files(
    directory: Path, *, language: str = DEFAULT_LANGUAGE
) -> dict[str, str]:
    """Load ``{name: prompt}`` from text files in ``directory``.

    The file stem is the prompt name, the file content is the prompt.
    Empty files are ignored, as required by the spec.

    For non-default languages, files under ``directory/<language>/`` override
    the base catalog. Missing translations fall back to the base prompt, so a
    new author or format remains available even before it is translated.
    """
    language = normalize_language(language)
    prompts: dict[str, str] = {}
    _load_directory(Path(directory), prompts)
    override_dir = language_prompt_dir(Path(directory), language)
    if override_dir is not None:
        _load_directory(override_dir, prompts)
    return prompts


def load_authors(
    directory: Path, *, language: str = DEFAULT_LANGUAGE
) -> dict[str, Author]:
    return {
        name: Author(name=name, prompt=prompt)
        for name, prompt in load_prompt_files(
            directory, language=language
        ).items()
    }


def load_formats(
    directory: Path, *, language: str = DEFAULT_LANGUAGE
) -> dict[str, Format]:
    return {
        name: Format(name=name, prompt=prompt)
        for name, prompt in load_prompt_files(
            directory, language=language
        ).items()
    }
