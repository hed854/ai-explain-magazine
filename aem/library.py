"""Load author and format prompts from their prompt directories."""

from __future__ import annotations

from pathlib import Path

from .models import Author, Format

TEXT_SUFFIXES = {"", ".md", ".markdown", ".txt", ".prompt"}


def load_prompt_files(directory: Path) -> dict[str, str]:
    """Load ``{name: prompt}`` from text files in ``directory``.

    The file stem is the prompt name, the file content is the prompt.
    Empty files are ignored, as required by the spec.
    """
    if not directory.is_dir():
        return {}

    prompts: dict[str, str] = {}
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
    return prompts


def load_authors(directory: Path) -> dict[str, Author]:
    return {
        name: Author(name=name, prompt=prompt)
        for name, prompt in load_prompt_files(directory).items()
    }


def load_formats(directory: Path) -> dict[str, Format]:
    return {
        name: Format(name=name, prompt=prompt)
        for name, prompt in load_prompt_files(directory).items()
    }
