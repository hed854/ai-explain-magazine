"""Deterministic metadata helpers for the metadata agent stage.

This module owns everything that does not need a language model:

- ``extract_title`` and ``extract_lead`` pull the title and the opening
  paragraph out of a finished draft. The lead is a *copy*: the article
  keeps its opening paragraph.
- ``fallback_display_name`` / ``fallback_blurb`` / ``fallback_subtitle``
  build stable metadata without any model call, so enrichment can never
  fail an issue.
- The ``*Context`` dataclasses carry the information the PydanticAI
  output validators need (taken names, title words, ...).
- ``validate_author_profile`` and ``validate_subtitle`` enforce the
  editorial constraints and raise :class:`~pydantic_ai.ModelRetry` so the
  model fixes itself instead of delegating to tools.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from pydantic_ai import ModelRetry

from .schemas import ArticleMetadataOut, AuthorProfileOut

_FIRST_NAMES = (
    "Martin",
    "Elena",
    "Victor",
    "Nora",
    "Felix",
    "Clara",
    "Oscar",
    "Iris",
    "Hugo",
    "Marta",
    "Leo",
    "Sylvia",
    "Bruno",
    "Vera",
    "Damien",
    "Odile",
    "Casper",
    "Renata",
    "Emile",
    "Pauline",
)
_LAST_NAMES = (
    "Keller",
    "Marchetti",
    "Okafor",
    "Lindqvist",
    "Ferreira",
    "Novak",
    "Aubert",
    "Tanaka",
    "Rojas",
    "Delacroix",
    "Bergman",
    "Ostrowski",
    "Costa",
    "Vasquez",
    "Halloran",
    "Petrova",
    "Moreau",
    "Santiago",
    "Winter",
    "Blake",
)

_PUBLIC_FIGURE_NAMES = frozenset(
    {
        "jensen huang",
        "sam altman",
        "elon musk",
        "sundar pichai",
        "satya nadella",
        "tim cook",
        "mark zuckerberg",
        "jeff bezos",
        "dario amodei",
    }
)

_NAME_PATTERN = re.compile(
    r"^[A-Z][A-Za-z'’-]*(?: [A-Z][A-Za-z'’-]*){1,2}$"
)
_PERSON_PATTERN = re.compile(
    r"\b(i|me|my|mine|we|us|our|ours|you|your|yours)\b", re.IGNORECASE
)
_FORBIDDEN_WORDS_PATTERN = re.compile(
    r"\b(ai|llm|language model|prompt|persona)\b", re.IGNORECASE
)
_DIALOG_PATTERN = re.compile(r"^(?:\*\*)?(?:Q|A|Journalist|Expert)\b[^:]*:\*\*")


@dataclass(frozen=True)
class AuthorContext:
    """Information the author-profile validators need."""

    author_key: str
    author_prompt: str
    taken_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class SubtitleContext:
    """Information the subtitle validators need."""

    title: str
    topic: str
    taken_subtitles: tuple[str, ...] = ()


# -- extraction ------------------------------------------------------------


def _strip_inline_markdown(text: str) -> str:
    """Remove simple inline Markdown (emphasis, code, quotes) from text."""
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[*_`>]+", "", text)
    return text.strip()


def _normalize_paragraph(text: str) -> str:
    """Collapse internal line breaks and repeated spaces in a paragraph."""
    lines = [line.strip() for line in text.strip().splitlines()]
    return re.sub(r"\s{2,}", " ", " ".join(line for line in lines if line))


def extract_title(draft: str) -> str:
    """Return the draft's first heading text as the article title."""
    for line in draft.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            return _strip_inline_markdown(stripped[3:])
        if stripped.startswith("# "):
            return _strip_inline_markdown(stripped[2:])
    return ""


def _is_prose_block(block: str) -> bool:
    first = block.splitlines()[0].lstrip()
    if first.startswith("#"):
        return False
    if first.startswith("```"):
        return False
    if first.startswith(">"):
        return False
    if first.startswith("!["):
        return False
    if re.match(r"([-*+]|\d+[.)])\s", first):
        return False
    if first.startswith("|") or first.endswith("|"):
        return False
    if _DIALOG_PATTERN.match(first):
        return False
    return True


def _first_sentences(text: str, count: int = 2) -> str:
    """First sentences of the first block that is not a heading or fence.

    Used as a last resort when no paragraph qualified as a lead: lists,
    quotes and tables are accepted here.
    """
    for block in (part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()):
        first = block.splitlines()[0].lstrip()
        if first.startswith("#") or first.startswith("```"):
            continue
        plain = _strip_inline_markdown(_normalize_paragraph(block))
        sentences = [
            sentence
            for sentence in re.split(r"(?<=[.!?])\s+", plain)
            if sentence.strip()
        ]
        if sentences:
            return " ".join(sentences[:count]).strip()
    return ""


def extract_lead(draft: str) -> str:
    """Copy the article's opening paragraph as the lead.

    The draft is never modified: the lead is a copy of the first prose
    paragraph after the title. Headings, code fences, blockquotes, images,
    lists and tables are skipped. For interview-style drafts, the first
    question/answer exchange is used when no prose paragraph exists. As a
    last resort, the first two sentences of the draft text are returned.
    """
    blocks = [block.strip() for block in re.split(r"\n\s*\n", draft) if block.strip()]
    for block in blocks:
        if not _is_prose_block(block):
            continue
        return _normalize_paragraph(block)

    # Interview-style draft: take the first question/answer exchange.
    dialog: list[str] = []
    for block in blocks:
        if _DIALOG_PATTERN.match(block.strip()):
            dialog.append(_normalize_paragraph(block))
            if len(dialog) == 2:
                return "\n\n".join(dialog)
    if dialog:
        return "\n\n".join(dialog)

    sentences = _first_sentences(draft)
    if sentences:
        return sentences
    return ""


# -- validators -------------------------------------------------------------


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", text.lower())
        if len(token) > 2
    }


def _ngrams(text: str, size: int = 8) -> set[tuple[str, ...]]:
    words = re.sub(r"[^a-z0-9\s]", " ", text.lower()).split()
    return {tuple(words[i : i + size]) for i in range(len(words) - size + 1)}


def validate_author_profile(
    context: AuthorContext, data: AuthorProfileOut
) -> AuthorProfileOut:
    """Validate the generated byline; raise ModelRetry on violation."""
    display_name = " ".join(data.display_name.split())
    blurb = " ".join(data.blurb.split())
    lowered = display_name.casefold()

    if not _NAME_PATTERN.match(display_name):
        raise ModelRetry(
            "The byline must be 2-3 capitalized name words "
            "(letters, apostrophes and hyphens only)."
        )
    if lowered in _PUBLIC_FIGURE_NAMES:
        raise ModelRetry(
            "Do not use the name of a real public figure; invent one."
        )
    if re.sub(r"[-_]+", " ", context.author_key).casefold() in lowered:
        raise ModelRetry(
            "The byline must not contain the internal persona key "
            f"{context.author_key!r}."
        )
    if lowered in {name.casefold() for name in context.taken_names}:
        raise ModelRetry(
            "That name is already used by another columnist; invent a "
            "different one."
        )

    words = len(blurb.split())
    if not 25 <= words <= 50:
        raise ModelRetry(
            f"The bio must be 25-50 words (got {words})."
        )
    if _PERSON_PATTERN.search(blurb):
        raise ModelRetry(
            "The bio must be written in the third person; remove "
            "first- and second-person pronouns."
        )
    if _FORBIDDEN_WORDS_PATTERN.search(blurb):
        raise ModelRetry(
            "The bio must not mention AI, language models, prompts or "
            "personas."
        )
    if display_name.casefold() not in blurb.casefold():
        raise ModelRetry(
            "The bio must naturally mention the byline name."
        )
    if _ngrams(blurb) & _ngrams(context.author_prompt):
        raise ModelRetry(
            "The bio copies the persona description verbatim; rewrite it "
            "in your own words."
        )
    return AuthorProfileOut(display_name=display_name, blurb=blurb)


def validate_subtitle(
    context: SubtitleContext, data: ArticleMetadataOut
) -> ArticleMetadataOut:
    """Validate the generated subtitle; raise ModelRetry on violation."""
    subtitle = " ".join(data.subtitle.split())
    words = len(subtitle.split())
    if not 5 <= words <= 12:
        raise ModelRetry(
            f"The subtitle must be 5-12 words (got {words})."
        )
    if subtitle.endswith((".", "!", "?", ",", ";", ":")):
        raise ModelRetry("The subtitle must not end with punctuation.")
    title_tokens = _tokens(context.title)
    subtitle_tokens = _tokens(subtitle)
    if subtitle_tokens and title_tokens:
        overlap = len(subtitle_tokens & title_tokens) / len(subtitle_tokens)
        if overlap > 0.5:
            raise ModelRetry(
                "The subtitle repeats the title; complement it instead."
            )
    if subtitle.casefold() in {
        taken.casefold() for taken in context.taken_subtitles
    }:
        raise ModelRetry(
            "Another article in this issue already uses this subtitle."
        )
    return ArticleMetadataOut(subtitle=subtitle)


# -- deterministic fallbacks ------------------------------------------------


def prompt_hash(text: str) -> str:
    """Stable hash of an author prompt, used to detect stale profiles."""
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


def fallback_display_name(
    author_key: str, taken: frozenset[str] = frozenset()
) -> str:
    """Deterministically invent a unique byline name from the author key."""
    digest = hashlib.sha256(author_key.encode("utf-8")).digest()
    name = ""
    lowered = {value.casefold() for value in taken}
    for attempt in range(len(_FIRST_NAMES)):
        name = (
            f"{_FIRST_NAMES[(digest[0] + attempt) % len(_FIRST_NAMES)]} "
            f"{_LAST_NAMES[(digest[1] + attempt) % len(_LAST_NAMES)]}"
        )
        if name.casefold() not in lowered:
            return name
    return name


def _first_clause(text: str) -> str:
    """Return the first sentence of an author prompt, lightly cleaned."""
    plain = _strip_inline_markdown(_normalize_paragraph(text))
    sentence = re.split(r"(?<=[.!?])\s+", plain)[0].strip().rstrip(".")
    if not sentence:
        return "writes about technology"
    # Lowercase a leading common word so it fits after the byline name.
    first_word = sentence.split()[0]
    if first_word[:1].isupper() and first_word[1:2].islower():
        sentence = sentence[:1].lower() + sentence[1:]
    return sentence


def fallback_blurb(
    author_key: str, author_prompt: str, display_name: str
) -> str:
    """Deterministically build a short third-person bio from the prompt."""
    clause = _first_clause(author_prompt)
    blurb = f"{display_name} is {clause}."
    words = len(blurb.split())
    if words < 25:
        blurb = (
            f"{blurb} They have covered the technology beat for years and "
            "are known for breaking complex subjects down into plain, "
            "memorable language."
        )
    return " ".join(blurb.split())


def fallback_subtitle(topic: str) -> str:
    """Deterministic subtitle used when the model call fails."""
    cleaned = topic.strip().rstrip(".")
    if not cleaned:
        return "A closer look"
    return f"A closer look at {cleaned}"
