"""Supported magazine languages and small localization helpers."""

from __future__ import annotations

DEFAULT_LANGUAGE = "en"
SUPPORTED_LANGUAGES = ("en", "fr")

LANGUAGE_NAMES = {
    "en": "English",
    "fr": "French",
}
LANGUAGE_NATIVE_NAMES = {
    "en": "English",
    "fr": "français",
}

_LANGUAGE_ALIASES = {
    "en": "en",
    "eng": "en",
    "english": "en",
    "fr": "fr",
    "fra": "fr",
    "fre": "fr",
    "french": "fr",
    "francais": "fr",
    "français": "fr",
}

ARTICLE_LANGUAGE_DIRECTIVES = {
    "en": "Write the finished article in English.",
    "fr": (
        "Write the finished article in French (français). "
        "Rédige l'article final en français."
    ),
}

METADATA_LANGUAGE_DIRECTIVES = {
    "en": "Write the subtitle and the author bio in English.",
    "fr": (
        "Write the subtitle and the author bio in French (français). "
        "Rédige le sous-titre et la biographie de l'auteur en français."
    ),
}


def normalize_language(value: str | None) -> str:
    """Return a supported language code (``en`` or ``fr``).

    The CLI accepts ``english``/``french``, ``en``/``fr`` and the common
    French spellings. Unknown values raise ``ValueError`` so the caller can
    present a human-readable CLI error.
    """
    if value is None:
        return DEFAULT_LANGUAGE
    key = value.strip().casefold()
    if not key:
        return DEFAULT_LANGUAGE
    try:
        return _LANGUAGE_ALIASES[key]
    except KeyError as exc:
        allowed = ", ".join(SUPPORTED_LANGUAGES)
        raise ValueError(
            f"Unsupported language {value!r}; choose one of: {allowed}."
        ) from exc


def language_name(language: str) -> str:
    """English display name of a language code."""
    return LANGUAGE_NAMES[normalize_language(language)]


def language_native_name(language: str) -> str:
    """Native display name of a language code."""
    return LANGUAGE_NATIVE_NAMES[normalize_language(language)]


def localize(language: str, english: str, french: str) -> str:
    """Pick the French or English string for a language code."""
    return french if normalize_language(language) == "fr" else english


def article_language_directive(language: str) -> str:
    """Instruction appended to the consolidated article prompt."""
    return ARTICLE_LANGUAGE_DIRECTIVES[normalize_language(language)]


def metadata_language_directive(language: str) -> str:
    """Instruction added to the per-article metadata prompt."""
    return METADATA_LANGUAGE_DIRECTIVES[normalize_language(language)]
