"""Deterministic metadata helpers for the metadata agent stage.

This module owns everything that does not need a language model:

- ``extract_title`` and ``extract_lead`` pull the title and the opening
  paragraph out of a finished draft. The lead is a *copy*: the article
  keeps its opening paragraph.
- ``fallback_display_name`` / ``fallback_blurb`` / ``fallback_subtitle``
  build metadata without any model call, so enrichment can never fail an
  issue.
- The ``*Context`` dataclasses carry the information the PydanticAI
  output validators need (taken names, title words, ...).
- ``validate_author_profile`` validates the stable byline name.
  ``validate_article_metadata`` validates the per-article subtitle and
  author blurb, raising :class:`~pydantic_ai.ModelRetry` so the model fixes
  itself instead of delegating to tools.
"""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass
from pathlib import Path

from pydantic_ai import ModelRetry

from .language import DEFAULT_LANGUAGE, normalize_language
from .schemas import ArticleMetadataOut, AuthorProfileOut

_MALE_FIRST_NAMES = (
    "Martin",
    "Victor",
    "Felix",
    "Oscar",
    "Hugo",
    "Leo",
    "Bruno",
    "Damien",
    "Casper",
    "Emile",
    "Paul",
    "Jules",
)
_FEMALE_FIRST_NAMES = (
    "Elena",
    "Nora",
    "Clara",
    "Iris",
    "Marta",
    "Sylvia",
    "Vera",
    "Odile",
    "Renata",
    "Pauline",
    "Camille",
    "Louise",
)
_MALE_NAME_HINTS = frozenset(
    name.casefold()
    for name in _MALE_FIRST_NAMES
    + (
        "Zane", "Ezra", "Benedict", "Graeme", "Gregory", "Jared",
        "James", "John", "Michael", "David", "Daniel", "Thomas",
        "Charles", "Joseph", "Andrew", "Peter", "Samuel", "Adam",
    )
)
_FEMALE_NAME_HINTS = frozenset(
    name.casefold()
    for name in _FEMALE_FIRST_NAMES
    + (
        "Alice", "Anna", "Charlotte", "Emily", "Grace", "Hannah",
        "Isabella", "Julia", "Laura", "Mary", "Olivia", "Sophia",
        "Victoria", "Maya", "Nina", "Rose",
    )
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
    r"\b(i|me|my|mine|we|us|our|ours|you|your|yours|"
    r"j|je|me|moi|mon|ma|mes|nous|notre|nos|vous|votre|vos|"
    r"tu|te|toi|ton|ta|tes)\b",
    re.IGNORECASE,
)
_MALE_PRONOUN_PATTERN = re.compile(
    r"\b(he|him|his|himself|il|lui)\b", re.IGNORECASE
)
_FEMALE_PRONOUN_PATTERN = re.compile(
    r"\b(she|her|hers|herself|elle)\b", re.IGNORECASE
)
_FORBIDDEN_WORDS_PATTERN = re.compile(
    r"\b(ai|llm|language model|prompt|persona|"
    r"ia|intelligence artificielle|modele de langage|modèle de langage)\b",
    re.IGNORECASE,
)
_DIALOG_PATTERN = re.compile(
    r"^(?:\*\*)?(?:Q|A|Journalist|Journaliste|Expert)\b[^:]*:\*\*"
)


@dataclass(frozen=True)
class AuthorContext:
    """Information the author-profile validators need."""

    author_key: str
    author_prompt: str
    taken_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class SubtitleContext:
    """Information the per-article metadata validators need."""

    title: str
    topic: str
    taken_subtitles: tuple[str, ...] = ()
    display_name: str = ""
    author_prompt: str = ""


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


# -- text sanitizing --------------------------------------------------------

_HTML_BREAK_PATTERN = re.compile(r"(?i)<br\s*/?>")
_HTML_BLOCK_END_PATTERN = re.compile(
    r"(?i)</(?:p|div|li|h[1-6]|blockquote|tr|ul|ol)\s*>"
)
_HTML_TAG_PATTERN = re.compile(
    r"(?i)</?(?:p|div|span|br|hr|strong|b|em|i|u|ul|ol|li|h[1-6]|"
    r"blockquote|pre|code|table|thead|tbody|tr|th|td|a|img|figure|"
    r"figcaption|small|sup|sub|section|article|header|footer|nav|"
    r"aside|dl|dt|dd)\b[^>]*>"
)
_HTML_CODE_FENCE_PATTERN = re.compile(r"(```.*?```)", re.DOTALL)


def strip_html_tags(text: str) -> str:
    """Remove HTML markup while preserving paragraph breaks and entities."""
    if not text:
        return ""
    text = _HTML_BREAK_PATTERN.sub("\n", text)
    text = _HTML_BLOCK_END_PATTERN.sub("\n\n", text)
    text = _HTML_TAG_PATTERN.sub("", text)
    text = html.unescape(text).replace("\xa0", " ")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def strip_html_tags_outside_code(text: str) -> str:
    """Strip HTML tags from Markdown while leaving fenced code untouched."""
    parts = _HTML_CODE_FENCE_PATTERN.split(text)
    return "".join(
        part if part.startswith("```") else strip_html_tags(part)
        for part in parts
    )


def clean_author_blurb(blurb: str, display_name: str) -> str:
    """Return a clean blurb, dropping a leading standalone byline fragment."""
    cleaned = strip_html_tags(blurb)
    clean_name = strip_html_tags(display_name)
    if not cleaned:
        return ""

    paragraphs = [
        paragraph.strip()
        for paragraph in re.split(r"\n\s*\n", cleaned)
        if paragraph.strip()
    ]
    if len(paragraphs) > 1:
        normalized_name = re.sub(
            r"[^a-z0-9]+", "", clean_name.casefold()
        )
        normalized_first = re.sub(
            r"[^a-z0-9]+", "", paragraphs[0].casefold()
        )
        if normalized_name and normalized_first == normalized_name:
            paragraphs = paragraphs[1:]
    return "\n\n".join(paragraphs).strip()


# -- validators -------------------------------------------------------------


_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "have", "has",
        "are", "was", "were", "but", "not", "you", "your", "his", "her",
        "their", "its", "our", "all", "one", "two", "new", "old", "more",
        "than", "over", "into", "about", "after", "before", "when", "where",
        "while", "they", "them", "there", "here", "what", "which", "who",
        "how", "why", "can", "will", "would", "could", "should", "may",
        "might", "must", "been", "being", "does", "did", "doing", "a", "an",
        "of", "to", "in", "on", "at", "by", "as", "is", "it", "be", "or",
        "if", "so", "we", "us", "my", "me", "i", "still", "every",
        "le", "la", "les", "un", "une", "des", "du", "de", "d", "et", "ou",
        "mais", "pour", "par", "avec", "sans", "dans", "sur", "sous",
        "entre", "chez", "est", "sont", "etait", "être", "avoir", "a",
        "ont", "au", "aux", "ce", "cette", "ces", "cet", "son", "sa", "ses",
        "leur", "leurs", "qui", "que", "quoi", "dont", "où", "il", "elle",
        "ils", "elles", "on", "nous", "vous", "je", "tu", "ne", "pas",
        "plus", "moins", "très", "tout", "tous", "toute", "toutes",
        "comme", "aussi", "bien",
    }
)


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[^\W\d_]+", text.lower(), re.UNICODE)
        if len(token) > 2 and token not in _STOPWORDS
    }


def _ngrams(text: str, size: int = 8) -> set[tuple[str, ...]]:
    words = re.sub(r"[^\w\s]|_", " ", text.lower(), flags=re.UNICODE).split()
    return {tuple(words[i : i + size]) for i in range(len(words) - size + 1)}


def validate_author_profile(
    context: AuthorContext, data: AuthorProfileOut
) -> AuthorProfileOut:
    """Validate the stable byline name; raise ModelRetry on violation."""
    display_name = " ".join(strip_html_tags(data.display_name).split())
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
    return AuthorProfileOut(display_name=display_name)


def validate_subtitle(
    context: SubtitleContext, data: ArticleMetadataOut
) -> ArticleMetadataOut:
    """Validate the generated subtitle; raise ModelRetry on violation."""
    subtitle = " ".join(strip_html_tags(data.subtitle).split())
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
    return ArticleMetadataOut(subtitle=subtitle, blurb=data.blurb)


def _validate_blurb(context: SubtitleContext, blurb: str) -> str:
    """Validate the per-article author bio; raise ModelRetry on violation."""
    blurb = " ".join(blurb.split())
    display_name = strip_html_tags(context.display_name).strip()
    if not display_name:
        raise ModelRetry(
            "The author byline is missing; cannot validate the bio."
        )

    words = len(blurb.split())
    if not 25 <= words <= 50:
        raise ModelRetry(f"The bio must be 25-50 words (got {words}).")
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
    if context.author_prompt and (
        _ngrams(blurb) & _ngrams(context.author_prompt)
    ):
        raise ModelRetry(
            "The bio copies the persona description verbatim; rewrite it "
            "in your own words."
        )
    if not (_tokens(blurb) & (_tokens(context.title) | _tokens(context.topic))):
        raise ModelRetry(
            "The bio must connect to this article; mention a word from "
            "the article title or topic."
        )
    return blurb


def validate_article_metadata(
    context: SubtitleContext, data: ArticleMetadataOut
) -> ArticleMetadataOut:
    """Validate the per-article subtitle and author blurb."""
    cleaned = ArticleMetadataOut(
        subtitle=strip_html_tags(data.subtitle),
        blurb=clean_author_blurb(data.blurb, context.display_name),
    )
    subtitle = validate_subtitle(context, cleaned).subtitle
    blurb = _validate_blurb(context, cleaned.blurb)
    return ArticleMetadataOut(subtitle=subtitle, blurb=blurb)


# -- deterministic fallbacks ------------------------------------------------


def prompt_hash(text: str) -> str:
    """Stable hash of an author prompt, used to detect stale profiles."""
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


def fallback_sex(name: str, persona: str = "") -> str:
    """Infer a sex from a name or persona, deterministically as a last resort."""
    if persona:
        male = bool(_MALE_PRONOUN_PATTERN.search(persona))
        female = bool(_FEMALE_PRONOUN_PATTERN.search(persona))
        if male and not female:
            return "male"
        if female and not male:
            return "female"
    first_name = name.split()[0].casefold() if name else ""
    if first_name in _MALE_NAME_HINTS:
        return "male"
    if first_name in _FEMALE_NAME_HINTS:
        return "female"
    digest = hashlib.sha256(name.casefold().encode("utf-8")).digest()
    return "male" if digest[0] % 2 == 0 else "female"


def fallback_display_name(
    author_key: str,
    taken: frozenset[str] = frozenset(),
    sex: str = "",
) -> str:
    """Deterministically invent a unique byline name from the author key."""
    digest = hashlib.sha256(author_key.encode("utf-8")).digest()
    if sex not in {"male", "female"}:
        sex = "male" if digest[2] % 2 == 0 else "female"
    first_names = (
        _MALE_FIRST_NAMES if sex == "male" else _FEMALE_FIRST_NAMES
    )
    name = ""
    lowered = {value.casefold() for value in taken}
    for attempt in range(len(first_names)):
        name = (
            f"{first_names[(digest[0] + attempt) % len(first_names)]} "
            f"{_LAST_NAMES[(digest[1] + attempt) % len(_LAST_NAMES)]}"
        )
        if name.casefold() not in lowered:
            return name
    return name


def portrait_path(authors_dir: Path, author_key: str, sex: str) -> Path:
    """Return the portrait path for an author and an inferred sex."""
    suffix = "01" if sex == "male" else "02"
    return Path(authors_dir) / f"{author_key}-{suffix}.png"


def _first_clause(text: str, language: str = DEFAULT_LANGUAGE) -> str:
    """Return the first sentence of an author prompt, lightly cleaned."""
    plain = _strip_inline_markdown(_normalize_paragraph(text))
    sentence = re.split(r"(?<=[.!?])\s+", plain)[0].strip().rstrip(".")
    if not sentence:
        return (
            "écrit sur la technologie"
            if normalize_language(language) == "fr"
            else "writes about technology"
        )
    # Lowercase a leading common word so it fits after the byline name.
    first_word = sentence.split()[0]
    if first_word[:1].isupper() and first_word[1:2].islower():
        sentence = sentence[:1].lower() + sentence[1:]
    return sentence


def fallback_blurb(
    author_key: str,
    author_prompt: str,
    display_name: str,
    topic: str = "",
    language: str = DEFAULT_LANGUAGE,
) -> str:
    """Deterministically build a third-person bio for one article."""
    language = normalize_language(language)
    clause = _first_clause(author_prompt, language)
    cleaned_topic = topic.strip().rstrip(".")
    if language == "fr":
        blurb = f"{display_name} est {clause}."
        if len(blurb.split()) < 25:
            blurb = (
                f"{blurb} Ses articles couvrent depuis des années l’actualité "
                "technologique et savent rendre les sujets complexes clairs "
                "et mémorables."
            )
        if cleaned_topic:
            blurb = f"{blurb} Cet article examine {cleaned_topic}."
    else:
        blurb = f"{display_name} is {clause}."
        if len(blurb.split()) < 25:
            blurb = (
                f"{blurb} They have covered the technology beat for years and "
                "are known for breaking complex subjects down into plain, "
                "memorable language."
            )
        if cleaned_topic:
            blurb = f"{blurb} This article examines {cleaned_topic}."
    words = blurb.split()
    if len(words) > 50:
        blurb = " ".join(words[:50]).rstrip(".,;:") + "."
    return " ".join(blurb.split())


def fallback_subtitle(
    topic: str, language: str = DEFAULT_LANGUAGE
) -> str:
    """Deterministic subtitle used when the model call fails."""
    cleaned = topic.strip().rstrip(".")
    if normalize_language(language) == "fr":
        if not cleaned:
            return "Un regard plus attentif"
        return f"Un regard plus attentif sur {cleaned}"
    if not cleaned:
        return "A closer look"
    return f"A closer look at {cleaned}"
