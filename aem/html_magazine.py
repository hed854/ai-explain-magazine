"""Deterministic HTML5 magazine publisher.

The publisher reads an assembled ``issue-NNN.md``, combines it with the
article metadata stored in SQLite, and writes ``index.html`` next to it.
Unsplash photos are hotlinked (never downloaded or re-hosted) and credited
according to the Unsplash API guidelines.
"""

from __future__ import annotations

import html as html_lib
import json
import logging
import random
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote

from latex2mathml.converter import convert as latex_to_mathml
from markdown_it import MarkdownIt
from mdit_py_plugins.dollarmath import dollarmath_plugin
from pygments import highlight as pygments_highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import TextLexer, get_lexer_by_name
from pygments.util import ClassNotFound

from .config import Settings, UNSPLASH_UTM_SOURCE
from .language import DEFAULT_LANGUAGE, normalize_language
from .models import Article, ArticleMetadata, Issue, Magazine
from .storage import copy_file_atomic, write_text_atomic
from .unsplash import (
    DEFAULT_CACHE_TTL,
    UnsplashClient,
    UnsplashPhoto,
    build_query,
    with_utm,
)

logger = logging.getLogger(__name__)

TEMPLATE_DIR = Path(__file__).resolve().with_name("templates")
DEFAULT_ACCENT = "#1f5eff"
FALLBACK_IMAGE_COLOR = "#e6ecfb"
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".avif")
PYGMENTS_STYLE = "monokai"


def _ui_labels(language: str) -> dict[str, str]:
    """Reading-interface labels for the HTML edition."""
    if normalize_language(language) == "fr":
        return {
            "feature": "Rubrique",
            "issue": "Numéro",
            "contents": "Sommaire",
            "in_this_issue": "Dans ce numéro",
            "by": "Par",
            "cover_alt": "Illustration de couverture",
            "article_alt": "Illustration de l'article",
            "portrait_alt": "Portrait de",
            "about": "À propos de ce numéro",
            "cover": "Couverture",
            "assembled": (
                "Cette édition a été assemblée à partir de l'édition "
                "Markdown par une chaîne de publication déterministe."
            ),
            "no_stock": "Aucune photo de stock n'a été utilisée.",
            "unsplash_note": (
                "Les photographies sont utilisées sous la licence Unsplash "
                "et sont liées depuis Unsplash."
            ),
            "local_note": (
                "Les illustrations sont des ressources locales ou des "
                "images de remplacement générées."
            ),
            "read_markdown": "Lire l'édition Markdown",
            "generated": "Généré",
            "produced": "Produit avec AEM",
            "preparing": "Préparation de l'édition…",
            "previous_page": "Page précédente",
            "next_page": "Page suivante",
            "go_contents": "Aller au sommaire",
            "save_pdf": "Enregistrer en PDF",
            "save_pdf_title": (
                "Enregistrer en PDF (une page du magazine par page PDF)"
            ),
            "toggle_fullscreen": "Basculer en plein écran",
            "magazine_controls": "Commandes du magazine",
            "nojs": (
                "Cette édition utilise JavaScript pour la mise en page."
            ),
        }
    return {
        "feature": "Feature",
        "issue": "Issue",
        "contents": "Contents",
        "in_this_issue": "In this issue",
        "by": "By",
        "cover_alt": "Cover artwork",
        "article_alt": "Article illustration",
        "portrait_alt": "Portrait of",
        "about": "About this issue",
        "cover": "Cover",
        "assembled": (
            "This edition was assembled from the Markdown issue with a "
            "deterministic publishing pipeline."
        ),
        "no_stock": "No stock photography was used.",
        "unsplash_note": (
            "Photographs are used under the Unsplash License and are "
            "hotlinked from Unsplash."
        ),
        "local_note": (
            "Illustrations are local assets or generated placeholders."
        ),
        "read_markdown": "Read the Markdown edition",
        "generated": "Generated",
        "produced": "Produced with AEM",
        "preparing": "Preparing the edition…",
        "previous_page": "Previous page",
        "next_page": "Next page",
        "go_contents": "Go to contents",
        "save_pdf": "Save as PDF",
        "save_pdf_title": (
            "Save as PDF (one magazine page per PDF page)"
        ),
        "toggle_fullscreen": "Toggle fullscreen",
        "magazine_controls": "Magazine controls",
        "nojs": "This edition uses JavaScript for page layout.",
    }


_FRENCH_FORMAT_LABELS = {
    "terminology": "Terminologie",
    "pros-cons": "Pour-Contre",
    "diy": "Tutorial",
    "deep-dive": "Zoom",
    "interview": "Entretien",
}


def _format_label(format_name: str, language: str) -> str:
    """Localized display label for an article format name.

    The stored format name is a catalog key (and drives the ``interview``
    route), so it must never be translated in the database. Only the HTML
    display is localized; unknown/custom formats keep their catalog name.
    """
    name = format_name.strip()
    if not name or normalize_language(language) != "fr":
        return name
    key = re.sub(r"[\s_]+", "-", name.casefold())
    return _FRENCH_FORMAT_LABELS.get(key, name)


def _highlight_code(code: str, lang: str, attrs: str) -> str:
    """Highlight a fenced code block with Pygments (server-side, offline)."""
    language = (lang or "").strip().split()[0]
    try:
        lexer = (
            get_lexer_by_name(language, stripall=False)
            if language
            else TextLexer()
        )
    except ClassNotFound:
        lexer = TextLexer()
    return pygments_highlight(
        code, lexer, HtmlFormatter(nowrap=True)
    )


def _render_fence(
    renderer: object,
    tokens: object,
    index: int,
    options: object,
    env: object,
) -> str:
    """Render Mermaid fences as client-rendered diagrams, others as code."""
    token = tokens[index]  # type: ignore[index]
    info = (token.info or "").strip()
    language = info.split()[0].casefold() if info else ""
    if language != "mermaid":
        return renderer.fence(tokens, index, options, env)  # type: ignore[attr-defined]
    source = html_lib.escape(token.content, quote=False)
    return (
        '<div class="diagram-block" data-diagram="mermaid">'
        f'<pre class="diagram-source">{source}</pre>'
        '<div class="diagram-render"></div>'
        "</div>\n"
    )


_MARKDOWN = MarkdownIt(
    "commonmark",
    {
        "html": False,
        "linkify": False,
        "typographer": True,
        "highlight": _highlight_code,
    },
)
_MARKDOWN.enable("table")
_MARKDOWN.enable("strikethrough")
_MARKDOWN.use(
    dollarmath_plugin,
    # Compact delimiters and no adjacent digits keep currency amounts like
    # "$5 and $10" from being mistaken for inline math.
    allow_digits=False,
    allow_space=False,
    allow_labels=False,
)

_MATHML_UNSAFE_ATTR = re.compile(
    r"\s+(?:href|xlink:href|on[a-z]+|style)\s*=\s*"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s>]+)",
    re.IGNORECASE,
)

_PORTRAIT_RE = re.compile(
    r"^!\[[^\]]*\]\(\s*<?([^)>]+)>?\s*\)$"
)
_BYLINE_PATTERNS = (
    re.compile(r"^\*By\s+(.+?)\*$", re.IGNORECASE),
    re.compile(r"^_By\s+(.+?)_$", re.IGNORECASE),
    re.compile(r"^\*Par\s+(.+?)\*$", re.IGNORECASE),
    re.compile(r"^_Par\s+(.+?)_$", re.IGNORECASE),
)
_UNSAFE_URL_RE = re.compile(r"^\s*(?:javascript|vbscript|data)\s*:", re.I)
_URL_ATTR_RE = re.compile(
    r'(?P<attr>\b(?:href|src))=(?P<quote>["\'])(?P<url>.*?)(?P=quote)',
    re.IGNORECASE | re.DOTALL,
)
_HEX_COLOR_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")


class HtmlPublishError(RuntimeError):
    """Raised when the web edition cannot be prepared."""


@dataclass(frozen=True)
class ParsedArticle:
    """One article recovered from the assembled Markdown."""

    position: int
    title: str
    subtitle: str
    topic: str
    author_name: str
    author_display_name: str
    author_blurb: str
    portrait: Path | None
    body_markdown: str
    format_name: str = ""
    keywords: tuple[str, ...] = ()


@dataclass(frozen=True)
class Visual:
    """A cover or article image, either local, hotlinked or absent."""

    source: str = "none"
    url: str = ""
    srcset: str = ""
    sizes: str = ""
    alt: str = ""
    color: str = ""
    file: str = ""
    raw_url: str = ""
    photographer: str = ""
    photographer_url: str = ""
    photo_url: str = ""
    query: str = ""
    photo_id: str = ""
    download_triggered: bool = False
    credit: str = ""

    @property
    def available(self) -> bool:
        return self.source in {"local", "unsplash"} and bool(self.url)


@dataclass
class PublishResult:
    html_path: Path
    assets_dir: Path
    article_count: int
    visual_count: int


# -- Markdown parsing ------------------------------------------------------


def _plain_inline(text: str) -> str:
    """Strip simple inline Markdown from a title or heading."""
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[*_`>]+", "", text)
    return " ".join(text.split())


def _plain_text(text: str) -> str:
    """Remove HTML tags and collapse whitespace from model-provided text."""
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)
    return " ".join(text.split())


def _normalize(text: str) -> str:
    return _plain_text(text).casefold()


def _clean_blurb(blurb: str, display_name: str) -> str:
    """Remove a leading byline slug occasionally emitted by small models."""
    if not blurb or not display_name:
        return blurb
    first, _, rest = blurb.partition(" ")
    compact_first = re.sub(r"[^a-z0-9]", "", first.casefold())
    compact_name = re.sub(r"[^a-z0-9]", "", display_name.casefold())
    if compact_first and compact_first == compact_name and rest:
        return rest.lstrip()
    return blurb


def _heading_text(line: str) -> str:
    stripped = line.strip()
    if stripped.startswith("#"):
        stripped = stripped.lstrip("#").strip()
    return _plain_inline(stripped)


def _find_heading(
    lines: list[str], start: int, expected: str
) -> int | None:
    """Find ``## expected`` at or after ``start``."""
    wanted = f"## {expected.strip()}".strip()
    wanted_h1 = f"# {expected.strip()}".strip()
    for index in range(max(0, start), len(lines)):
        line = lines[index].strip()
        if line in (wanted, wanted_h1):
            return index
    return None


def _find_next_h2(lines: list[str], start: int) -> int | None:
    for index in range(max(0, start), len(lines)):
        line = lines[index].lstrip()
        if line.startswith("## ") or line.startswith("##\t"):
            return index
    return None


def _split_article_starts(
    markdown: str,
    articles: list[Article],
    metadata: dict[int, ArticleMetadata],
) -> tuple[str, list[tuple[Article | None, int]]]:
    """Locate the issue H1 and the start line of each article."""
    lines = markdown.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    issue_title = ""
    body_start = 0
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("# "):
            issue_title = _heading_text(stripped)
            body_start = index + 1
            break
        if stripped:
            body_start = index
            break

    if not articles:
        starts: list[tuple[Article | None, int]] = []
        for index in range(body_start, len(lines)):
            if lines[index].lstrip().startswith("## "):
                starts.append((None, index))
        if not starts and any(line.strip() for line in lines[body_start:]):
            starts.append((None, body_start))
        return issue_title, starts

    ordered = sorted(articles, key=lambda item: item.position)
    starts = []
    cursor = body_start
    for article in ordered:
        meta = metadata.get(article.position)
        expected = (meta.title if meta else "") or article.topic
        index = _find_heading(lines, cursor, expected) if expected else None
        if index is None:
            index = _find_next_h2(lines, cursor)
        if index is None:
            break
        starts.append((article, index))
        cursor = index + 1
    return issue_title, starts


def _resolve_link(link: str, issue_directory: Path | None) -> Path | None:
    cleaned = unquote(link.strip().strip("<>")).strip()
    if not cleaned or "://" in cleaned:
        return None
    path = Path(cleaned)
    if not path.is_absolute() and issue_directory is not None:
        path = issue_directory / path
    return path


def _parse_article_section(
    section: list[str],
    article: Article | None,
    metadata: ArticleMetadata | None,
    issue_directory: Path | None,
    fallback_position: int,
) -> ParsedArticle:
    heading_index = 0
    for index, line in enumerate(section):
        if line.lstrip().startswith("#"):
            heading_index = index
            break

    heading = _heading_text(section[heading_index]) if section else ""
    position = article.position if article is not None else fallback_position
    title = (
        heading
        or (metadata.title if metadata else "")
        or (article.topic if article else "")
        or f"Article {position}"
    )

    rest = section[heading_index + 1 :]
    cursor = 0

    def skip_blank() -> None:
        nonlocal cursor
        while cursor < len(rest) and not rest[cursor].strip():
            cursor += 1

    skip_blank()
    portrait: Path | None = None
    if cursor < len(rest):
        match = _PORTRAIT_RE.match(rest[cursor].strip())
        if match:
            portrait = _resolve_link(match.group(1), issue_directory)
            cursor += 1
            skip_blank()

    byline = ""
    if cursor < len(rest):
        for pattern in _BYLINE_PATTERNS:
            match = pattern.match(rest[cursor].strip())
            if match:
                byline = " ".join(match.group(1).split())
                cursor += 1
                skip_blank()
                break

    blurb = ""
    if metadata and metadata.author_blurb and cursor < len(rest):
        block_start = cursor
        block_lines: list[str] = []
        while cursor < len(rest) and rest[cursor].strip():
            block_lines.append(rest[cursor])
            cursor += 1
        block_text = "\n".join(block_lines)
        if _normalize(block_text) == _normalize(metadata.author_blurb):
            blurb = metadata.author_blurb
            skip_blank()
        else:
            cursor = block_start

    body = "\n".join(rest[cursor:]).strip()
    if metadata is not None:
        subtitle = metadata.subtitle
        display_name = metadata.author_display_name or byline
        if not blurb:
            blurb = metadata.author_blurb
        if portrait is None and metadata.author_portrait:
            portrait = _resolve_link(metadata.author_portrait, None)
    else:
        subtitle = ""
        display_name = byline

    return ParsedArticle(
        position=position,
        title=title,
        subtitle=subtitle,
        topic=(article.topic if article else ""),
        author_name=(article.author_name if article else "") or "",
        author_display_name=display_name,
        author_blurb=_clean_blurb(_plain_text(blurb), display_name),
        portrait=portrait,
        body_markdown=body,
        format_name=(article.format_name if article else "") or "",
        keywords=tuple(article.keywords if article else ()),
    )


def parse_issue_markdown(
    markdown: str,
    articles: list[Article],
    metadata: dict[int, ArticleMetadata],
    issue_directory: Path | None = None,
) -> tuple[str, list[ParsedArticle]]:
    """Split the assembled issue into a title and its articles.

    Article boundaries are located with the metadata titles when possible;
    the parser falls back to the next level-2 heading. The reducer's portrait,
    byline and blurb block is removed from the beginning of each article.
    """
    issue_title, starts = _split_article_starts(markdown, articles, metadata)
    if not starts:
        text = markdown.strip()
        if not text:
            return issue_title, []
        return issue_title, [
            ParsedArticle(
                position=1,
                title=issue_title or "Issue",
                subtitle="",
                topic="",
                author_name="",
                author_display_name="",
                author_blurb="",
                portrait=None,
                body_markdown=text,
            )
        ]

    lines = markdown.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    parsed: list[ParsedArticle] = []
    for index, (article, start) in enumerate(starts):
        end = starts[index + 1][1] if index + 1 < len(starts) else len(lines)
        meta = metadata.get(article.position) if article is not None else None
        parsed.append(
            _parse_article_section(
                lines[start:end],
                article,
                meta,
                issue_directory,
                fallback_position=index + 1,
            )
        )
    return issue_title, parsed


# -- Markdown rendering ----------------------------------------------------


def _sanitize_html_urls(rendered: str) -> str:
    """Neutralise dangerous URL schemes in rendered Markdown."""

    def replace(match: re.Match[str]) -> str:
        url = match.group("url")
        if _UNSAFE_URL_RE.match(url):
            url = "#"
        return (
            f'{match.group("attr")}={match.group("quote")}'
            f'{url}{match.group("quote")}'
        )

    return _URL_ATTR_RE.sub(replace, rendered)


def _sanitize_mathml(mathml: str) -> str:
    """Remove link and event attributes from generated MathML."""
    mathml = _MATHML_UNSAFE_ATTR.sub("", mathml)
    return re.sub(
        r"<\s*/?\s*script\b[^>]*>", "", mathml, flags=re.IGNORECASE
    )


def _render_math(tex: str, display: str) -> str:
    """Convert LaTeX to MathML, with a readable fallback for bad input."""
    cleaned = tex.strip()
    if not cleaned:
        return ""
    try:
        mathml = latex_to_mathml(cleaned, display=display)
    except Exception:
        escaped = html_lib.escape(cleaned, quote=False)
        if display == "block":
            return (
                '<div class="math-block">'
                f'<code class="math-fallback">{escaped}</code></div>'
            )
        return f'<code class="math-fallback">{escaped}</code>'
    mathml = _sanitize_mathml(mathml)
    if display == "block":
        return f'<div class="math-block">{mathml}</div>'
    return mathml


def _render_math_inline(
    renderer: object,
    tokens: object,
    index: int,
    options: object,
    env: object,
) -> str:
    return _render_math(tokens[index].content, "inline")  # type: ignore[index]


def _render_math_block(
    renderer: object,
    tokens: object,
    index: int,
    options: object,
    env: object,
) -> str:
    return _render_math(tokens[index].content, "block")  # type: ignore[index]


_MARKDOWN.add_render_rule("math_inline", _render_math_inline)
_MARKDOWN.add_render_rule("math_block", _render_math_block)
_MARKDOWN.add_render_rule("math_block_label", _render_math_block)
_MARKDOWN.add_render_rule("fence", _render_fence)


def render_markdown(markdown: str) -> str:
    """Render article Markdown to safe HTML (raw HTML is escaped)."""
    if not markdown.strip():
        return ""
    return _sanitize_html_urls(_MARKDOWN.render(markdown)).strip()


# -- Visuals ---------------------------------------------------------------


def _sized_url(raw_url: str, width: int, quality: int = 80) -> str:
    if not raw_url:
        return ""
    separator = "&" if "?" in raw_url else "?"
    return (
        f"{raw_url}{separator}w={int(width)}"
        f"&q={int(quality)}&auto=format&fit=crop"
    )


def _srcset(raw_url: str, widths: tuple[int, ...], quality: int = 80) -> str:
    return ", ".join(
        f"{_sized_url(raw_url, width, quality)} {width}w" for width in widths
    )


def _find_local_image(assets_dir: Path, stem: str) -> Path | None:
    if not assets_dir.is_dir():
        return None
    for path in sorted(assets_dir.iterdir()):
        if (
            path.is_file()
            and path.suffix.lower() in IMAGE_SUFFIXES
            and path.stem.casefold() == stem.casefold()
        ):
            return path
    return None


def _entry_is_unsplash(entry: object) -> bool:
    return isinstance(entry, dict) and entry.get("source") == "unsplash"


def _visual_from_entry(
    entry: object, assets_dir: Path, width: int, sizes: str
) -> Visual | None:
    if not isinstance(entry, dict):
        return None
    source = str(entry.get("source") or "")
    if source == "local":
        file_name = str(entry.get("file") or "")
        if not file_name:
            return None
        path = assets_dir / file_name
        if not path.is_file():
            return None
        return Visual(
            source="local",
            url=f"assets/{file_name}",
            alt=str(entry.get("alt") or ""),
            color=str(entry.get("color") or ""),
            file=file_name,
            credit=str(entry.get("credit") or ""),
        )
    if source == "unsplash":
        raw_url = str(entry.get("raw_url") or entry.get("image_url") or "")
        if not raw_url:
            return None
        return Visual(
            source="unsplash",
            url=_sized_url(raw_url, width),
            srcset=_srcset(raw_url, (width // 2, width, width * 2)),
            sizes=sizes,
            alt=str(entry.get("alt") or ""),
            color=str(entry.get("color") or ""),
            raw_url=raw_url,
            photographer=str(entry.get("photographer") or ""),
            photographer_url=str(entry.get("photographer_url") or ""),
            photo_url=str(entry.get("photo_url") or ""),
            query=str(entry.get("query") or ""),
            photo_id=str(entry.get("photo_id") or ""),
            download_triggered=bool(entry.get("download_triggered")),
        )
    return None


def _visual_from_photo(
    photo: UnsplashPhoto,
    query: str,
    width: int,
    sizes: str,
    download_triggered: bool,
) -> Visual:
    return Visual(
        source="unsplash",
        url=photo.sized_url(width),
        srcset=photo.srcset((width // 2, width, width * 2)),
        sizes=sizes,
        alt=photo.alt,
        color=photo.color,
        raw_url=photo.raw_url,
        photographer=photo.photographer,
        photographer_url=photo.photographer_url,
        photo_url=photo.page_url or "https://unsplash.com/",
        query=query,
        photo_id=photo.id,
        download_triggered=download_triggered,
    )


def _entry_from_visual(visual: Visual) -> dict[str, object]:
    return {
        "source": visual.source,
        "file": visual.file,
        "alt": visual.alt,
        "color": visual.color,
        "raw_url": visual.raw_url,
        "photographer": visual.photographer,
        "photographer_url": visual.photographer_url,
        "photo_url": visual.photo_url,
        "query": visual.query,
        "photo_id": visual.photo_id,
        "download_triggered": visual.download_triggered,
        "credit": visual.credit,
    }


def _pick_photo(
    client: UnsplashClient,
    query: str,
    used_ids: set[str],
    seed: int,
) -> UnsplashPhoto | None:
    if not query:
        return None
    photo = client.pick(query, used_ids=used_ids, seed=seed)
    if photo is None:
        shorter = " ".join(query.split()[:2])
        if shorter and shorter != query:
            photo = client.pick(shorter, used_ids=used_ids, seed=seed)
    return photo


def _resolve_visual(
    *,
    assets_dir: Path,
    stem: str,
    existing: object,
    client: UnsplashClient | None,
    use_images: bool,
    refresh_images: bool,
    query: str,
    used_ids: set[str],
    seed: int,
    width: int,
    sizes: str,
) -> Visual:
    local = _find_local_image(assets_dir, stem)
    if local is not None:
        entry = existing if isinstance(existing, dict) else {}
        return Visual(
            source="local",
            url=f"assets/{local.name}",
            alt=str(entry.get("alt") or ""),
            color=str(entry.get("color") or ""),
            file=local.name,
            credit=str(entry.get("credit") or ""),
        )

    if use_images and not refresh_images:
        reused = _visual_from_entry(existing, assets_dir, width, sizes)
        if reused is not None:
            if reused.photo_id:
                used_ids.add(reused.photo_id)
            return reused

    if use_images and client is not None:
        photo = _pick_photo(client, query, used_ids, seed)
        if photo is not None:
            used_ids.add(photo.id)
            tracked = client.trigger_download(photo)
            return _visual_from_photo(
                photo, query, width, sizes, download_triggered=tracked
            )

    return Visual(source="none", color=FALLBACK_IMAGE_COLOR)


def _sample_keywords(
    keywords: tuple[str, ...],
    count: int = 2,
    rng: random.Random | None = None,
) -> list[str]:
    """Pick up to ``count`` keywords without using any localized title."""
    values = list(keywords)
    if not values:
        return []
    generator = rng or random
    return generator.sample(values, k=min(count, len(values)))


def _article_image_query(
    article: ParsedArticle,
    rng: random.Random | None = None,
) -> str:
    """Build an image query from two random keywords plus the topic."""
    selected = _sample_keywords(article.keywords, 2, rng)
    query = build_query(" ".join(selected), article.topic, max_terms=6)
    if query:
        return query
    return build_query(article.topic, max_terms=4)


def _cover_image_query(
    parsed: list[ParsedArticle],
    magazine: Magazine,
    rng: random.Random | None = None,
) -> str:
    """Build the cover query from two random keywords per article."""
    terms: list[str] = []
    for article in parsed:
        terms.extend(_sample_keywords(article.keywords, 2, rng))
    query = build_query(" ".join(terms), max_terms=6)
    if query:
        return query
    return build_query(magazine.name, "editorial", max_terms=4)


def _prepare_visuals(
    *,
    settings: Settings,
    magazine: Magazine,
    parsed: list[ParsedArticle],
    assets_dir: Path,
    existing_credits: dict[str, object],
    use_images: bool,
    refresh_images: bool,
    cover_query: str | None,
) -> tuple[Visual, dict[int, Visual], dict[str, object]]:
    assets_dir.mkdir(parents=True, exist_ok=True)
    client = (
        UnsplashClient(
            settings.unsplash_access_key,
            settings.resolved_unsplash_cache_dir,
            timeout=settings.unsplash_timeout,
            cache_ttl=0 if refresh_images else DEFAULT_CACHE_TTL,
        )
        if use_images and settings.unsplash_access_key
        else None
    )
    if use_images and client is None:
        logger.info(
            "No AEM_UNSPLASH_ACCESS_KEY configured; reusing saved credits, "
            "local image overrides or designed placeholders."
        )

    existing_cover = existing_credits.get("cover")
    existing_articles = existing_credits.get("articles")
    if not isinstance(existing_articles, dict):
        existing_articles = {}

    computed_cover_query = _cover_image_query(parsed, magazine)
    effective_cover_query = (
        cover_query.strip()
        if cover_query and cover_query.strip()
        else computed_cover_query
    )
    if not effective_cover_query:
        effective_cover_query = build_query(magazine.name, "editorial")

    used_ids: set[str] = set()
    cover = _resolve_visual(
        assets_dir=assets_dir,
        stem="cover",
        existing=existing_cover,
        client=client,
        use_images=use_images,
        refresh_images=refresh_images,
        query=effective_cover_query,
        used_ids=used_ids,
        seed=0,
        width=1600,
        sizes="100vw",
    )

    article_visuals: dict[int, Visual] = {}
    for article in parsed:
        query = _article_image_query(article)
        article_visuals[article.position] = _resolve_visual(
            assets_dir=assets_dir,
            stem=f"article-{article.position:02d}",
            existing=existing_articles.get(str(article.position)),
            client=client,
            use_images=use_images,
            refresh_images=refresh_images,
            query=query,
            used_ids=used_ids,
            seed=article.position,
            width=1200,
            sizes="(max-width: 900px) 94vw, 46vw",
        )

    credits: dict[str, object] = {
        "version": 1,
        "utm_source": client.utm_source if client else UNSPLASH_UTM_SOURCE,
        "cover": _entry_from_visual(cover),
        "articles": {
            str(position): _entry_from_visual(visual)
            for position, visual in article_visuals.items()
        },
    }
    return cover, article_visuals, credits


def _load_credits(path: Path) -> dict[str, object]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


# -- Portraits -------------------------------------------------------------


def _find_portrait(
    settings: Settings, article: ParsedArticle
) -> Path | None:
    if article.portrait is not None and article.portrait.is_file():
        return article.portrait
    if not article.author_name:
        return None
    for suffix in ("01", "02"):
        candidate = settings.authors_dir / (
            f"{article.author_name}-{suffix}.png"
        )
        if candidate.is_file():
            return candidate
    return None


def _copy_portraits(
    settings: Settings,
    parsed: list[ParsedArticle],
    assets_dir: Path,
) -> dict[int, str]:
    target_dir = assets_dir / "portraits"
    urls: dict[int, str] = {}
    for article in parsed:
        source = _find_portrait(settings, article)
        if source is None:
            continue
        suffix = source.suffix.lower() or ".png"
        destination = target_dir / (
            f"portrait-{article.position:02d}{suffix}"
        )
        try:
            if source.resolve() != destination.resolve():
                copy_file_atomic(source, destination)
        except OSError as exc:
            logger.warning(
                "Could not copy portrait %s for article %d (%s).",
                source,
                article.position,
                exc,
            )
            continue
        urls[article.position] = f"assets/portraits/{destination.name}"
    return urls


# -- HTML rendering --------------------------------------------------------


def _escape(text: object) -> str:
    return html_lib.escape(str(text or ""), quote=True)


def _credit_html(visual: Visual, utm_source: str) -> str:
    if visual.source == "unsplash" and visual.photographer:
        name = _escape(visual.photographer)
        if visual.photographer_url:
            photographer = _escape(
                with_utm(visual.photographer_url, utm_source)
            )
            name_html = (
                f'<a href="{photographer}" target="_blank" '
                f'rel="noopener noreferrer">{name}</a>'
            )
        else:
            name_html = name
        unsplash = _escape(with_utm("https://unsplash.com/", utm_source))
        return (
            f"Photo by {name_html} on "
            f'<a href="{unsplash}" target="_blank" '
            f'rel="noopener noreferrer">Unsplash</a>'
        )
    if visual.source == "local" and visual.credit:
        return _escape(visual.credit)
    return ""


def _image_html(
    visual: Visual,
    *,
    css_class: str,
    fallback_alt: str,
    loading: str,
    fetch_priority: str = "",
) -> str:
    alt = visual.alt or fallback_alt
    if visual.source == "local":
        return (
            f'<img class="{css_class}" src="{_escape(visual.url)}" '
            f'alt="{_escape(alt)}" loading="{loading}" decoding="async" '
            f'style="background-color:{_escape(visual.color or FALLBACK_IMAGE_COLOR)}">'
        )
    if visual.source == "unsplash":
        attrs = [
            f'class="{css_class}"',
            f'src="{_escape(visual.url)}"',
            f'alt="{_escape(alt)}"',
            f'loading="{loading}"',
            'decoding="async"',
        ]
        if visual.srcset:
            attrs.append(f'srcset="{_escape(visual.srcset)}"')
        if visual.sizes:
            attrs.append(f'sizes="{_escape(visual.sizes)}"')
        if visual.color:
            attrs.append(
                f'style="background-color:{_escape(visual.color)}"'
            )
        if fetch_priority:
            attrs.append(f'fetchpriority="{_escape(fetch_priority)}"')
        return f"<img {' '.join(attrs)}>"
    return (
        f'<div class="{css_class} image-fallback" '
        f'role="img" aria-label="{_escape(alt)}" '
        f'style="background-color:{_escape(visual.color or FALLBACK_IMAGE_COLOR)}">'
        f'<span>{_escape(fallback_alt)}</span></div>'
    )


def _hex_to_rgb(color: str) -> tuple[int, int, int] | None:
    match = _HEX_COLOR_RE.match(color.strip())
    if not match:
        return None
    value = match.group(1)
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    return "#" + "".join(f"{max(0, min(255, value)):02x}" for value in rgb)


def _soft_accent(color: str) -> str:
    rgb = _hex_to_rgb(color)
    if rgb is None:
        rgb = _hex_to_rgb(DEFAULT_ACCENT) or (31, 94, 255)
    mixed = tuple(round(channel + (255 - channel) * 0.88) for channel in rgb)
    return _rgb_to_hex(mixed)


def _template(name: str) -> str:
    path = TEMPLATE_DIR / name
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise HtmlPublishError(
            f"Cannot read the HTML template {path}: {exc}"
        ) from exc


@lru_cache(maxsize=1)
def _mermaid_runtime() -> str:
    """Vendored Mermaid runtime, inlined only in issues with diagrams."""
    return _template("mermaid.min.js")


@lru_cache(maxsize=1)
def _pygments_css() -> str:
    """Pygments token colours for the dark code panels."""
    return HtmlFormatter(style=PYGMENTS_STYLE).get_style_defs(
        ".page-body .page-content pre"
    )


def _cover_section(
    magazine: Magazine,
    issue: Issue,
    parsed: list[ParsedArticle],
    cover: Visual,
    utm_source: str,
) -> str:
    labels = _ui_labels(magazine.language)
    bands = []
    for article in parsed:
        label = (
            _format_label(article.format_name, magazine.language)
            or labels["feature"]
        )
        bands.append(
            "<li>"
            f'<span class="cover-band-label">{_escape(label)}</span>'
            f'<span class="cover-article-title">{_escape(article.title)}</span>'
            "</li>"
        )

    count = len(parsed)
    if count > 10:
        scale = 0.80
    elif count > 6:
        scale = 0.86
    elif count > 4:
        scale = 0.92
    else:
        scale = 1.00

    credit = _credit_html(cover, utm_source)
    credit_html = (
        f'<p class="cover-credit">{credit}</p>' if credit else ""
    )
    bands_html = (
        f'<ol class="cover-titles" data-count="{count}" '
        f'style="--band-scale:{scale:.2f}">{"".join(bands)}</ol>'
        if bands
        else ""
    )
    return f"""
<section class="page page-cover" data-page-type="cover" data-article="0">
  <div class="cover-media">
    {_image_html(cover, css_class="cover-image", fallback_alt=labels["cover_alt"], loading="eager", fetch_priority="high")}
    <div class="cover-shade"></div>
  </div>
  <header class="cover-masthead">
    <div class="cover-meta">
      <p class="cover-issue">{labels["issue"]} {issue.number:02d}</p>
      {credit_html}
    </div>
    <h1 class="cover-title">{_escape(magazine.name)}</h1>
  </header>
  {bands_html}
</section>"""


def _toc_section(
    issue: Issue,
    magazine: Magazine,
    parsed: list[ParsedArticle],
) -> str:
    labels = _ui_labels(magazine.language)
    items = []
    for article in parsed:
        subtitle = (
            f'<span class="toc-sub">{_escape(article.subtitle)}</span>'
            if article.subtitle
            else ""
        )
        author = (
            f'<span class="toc-author">{labels["by"]} '
            f'{_escape(article.author_display_name)}</span>'
            if article.author_display_name
            else ""
        )
        items.append(
            f"""
<li>
  <a href="#article-{article.position}" data-toc-link="{article.position}">
    <span class="toc-number">{article.position:02d}</span>
    <span class="toc-text">
      <span class="toc-title">{_escape(article.title)}</span>
      {subtitle}
      {author}
    </span>
    <span class="toc-page" data-toc-page="{article.position}">&mdash;</span>
  </a>
</li>"""
        )
    return f"""
<section class="page page-toc" data-page-type="toc" data-article="0">
  <div class="toc-inner">
    <p class="eyebrow">{labels["in_this_issue"]}</p>
    <h2 class="toc-heading">{labels["contents"]}</h2>
    <ol class="toc-list">{''.join(items)}</ol>
    <p class="toc-foot">{_escape(magazine.name)} &middot; {labels["issue"]} {issue.number:02d}</p>
  </div>
</section>"""


def _opener_section(
    article: ParsedArticle,
    visual: Visual,
    portrait_url: str,
    utm_source: str,
    language: str = DEFAULT_LANGUAGE,
) -> str:
    labels = _ui_labels(language)
    subtitle = (
        f'<p class="opener-subtitle">{_escape(article.subtitle)}</p>'
        if article.subtitle
        else ""
    )
    byline = ""
    if article.author_display_name or article.author_blurb:
        portrait = (
            f'<img class="portrait" src="{_escape(portrait_url)}" '
            f'alt="{labels["portrait_alt"]} '
            f'{_escape(article.author_display_name)}" '
            'loading="lazy" decoding="async">'
            if portrait_url
            else '<span class="portrait portrait-fallback" aria-hidden="true">'
            f"{_escape((article.author_display_name or '?')[:1])}</span>"
        )
        name = (
            f'<p class="byline-name">{labels["by"]} '
            f'{_escape(article.author_display_name)}</p>'
            if article.author_display_name
            else ""
        )
        blurb = (
            f'<p class="byline-blurb">{_escape(article.author_blurb)}</p>'
            if article.author_blurb
            else ""
        )
        byline = (
            f'<div class="byline">{portrait}<div class="byline-text">'
            f"{name}{blurb}</div></div>"
        )
    credit = _credit_html(visual, utm_source)
    credit_html = (
        f'<p class="image-credit">{credit}</p>' if credit else ""
    )
    format_label_text = _format_label(article.format_name, language)
    format_label = (
        f'<p class="eyebrow">{_escape(format_label_text)}</p>'
        if format_label_text
        else ""
    )
    return f"""
<section class="page page-opener" data-page-type="opener" data-article="{article.position}">
  <div class="opener-media">
    {_image_html(visual, css_class="opener-image", fallback_alt=labels["article_alt"], loading="eager")}
  </div>
  <div class="opener-content">
    {format_label}
    <h2 class="opener-title">{_escape(article.title)}</h2>
    {subtitle}
    {byline}
    {credit_html}
  </div>
</section>"""


def _source_section(article: ParsedArticle) -> str:
    body = render_markdown(article.body_markdown)
    return (
        f'<div class="article-source" data-article="{article.position}" '
        f'data-title="{_escape(article.title)}" hidden>{body}</div>'
    )


def _colophon_section(
    magazine: Magazine,
    issue: Issue,
    cover: Visual,
    article_visuals: dict[int, Visual],
    parsed: list[ParsedArticle],
    utm_source: str,
) -> str:
    labels = _ui_labels(magazine.language)
    credits: list[str] = []
    cover_credit = _credit_html(cover, utm_source)
    if cover_credit:
        credits.append(
            f"<li><strong>{labels['cover']}</strong> &mdash; {cover_credit}</li>"
        )
    for article in parsed:
        visual = article_visuals.get(article.position)
        if visual is None:
            continue
        credit = _credit_html(visual, utm_source)
        if credit:
            credits.append(
                f"<li><strong>{_escape(article.title)}</strong> "
                f"&mdash; {credit}</li>"
            )
    credit_block = (
        f'<ul class="colophon-credits">{"".join(credits)}</ul>'
        if credits
        else f'<p class="colophon-empty">{labels["no_stock"]}</p>'
    )
    has_unsplash = cover.source == "unsplash" or any(
        visual.source == "unsplash" for visual in article_visuals.values()
    )
    photo_note = (
        labels["unsplash_note"]
        if has_unsplash
        else labels["local_note"]
    )
    generated = (issue.generated_at or "")[:10] or datetime.now(
        timezone.utc
    ).date().isoformat()
    return f"""
<section class="page page-colophon" data-page-type="colophon" data-article="0">
  <div class="colophon-inner">
    <p class="eyebrow">{labels["about"]}</p>
    <h2 class="colophon-heading">{_escape(magazine.name)}<br>{labels["issue"]} {issue.number:02d}</h2>
    <p class="colophon-text">{labels["assembled"]} {photo_note}</p>
    <p class="colophon-text"><a href="issue-{issue.number:03d}.md">{labels["read_markdown"]}</a></p>
    {credit_block}
    <p class="colophon-meta">{labels["generated"]} {_escape(generated)} &middot; {labels["produced"]}</p>
  </div>
</section>"""


def render_issue_html(
    *,
    magazine: Magazine,
    issue: Issue,
    issue_title: str,
    parsed: list[ParsedArticle],
    cover: Visual,
    article_visuals: dict[int, Visual],
    portrait_urls: dict[int, str],
    utm_source: str = UNSPLASH_UTM_SOURCE,
) -> str:
    """Build the complete self-contained HTML document (CSS/JS inline)."""
    css = _template("issue.css")
    js = _template("issue.js")
    css = (
        f"{css}\n/* Pygments token colours */\n{_pygments_css()}\n"
        "/* keep the magazine's code rhythm after Pygments' base rule */\n"
        ".page-body .page-content pre { line-height: 1.48; }\n"
    )

    accent = DEFAULT_ACCENT
    soft = _soft_accent(accent)
    labels = _ui_labels(magazine.language)
    fallback_title = (
        f"{magazine.name} - {labels['issue']} {issue.number}"
    )
    document_title = issue_title or fallback_title
    description = ""
    if parsed:
        description = parsed[0].subtitle or parsed[0].author_blurb
    if not description:
        description = f"{magazine.name}, {labels['issue']} {issue.number}"

    cover_html = _cover_section(
        magazine, issue, parsed, cover, utm_source
    )
    toc_html = _toc_section(issue, magazine, parsed)
    openers = "".join(
        _opener_section(
            article,
            article_visuals.get(
                article.position,
                Visual(source="none", color=FALLBACK_IMAGE_COLOR),
            ),
            portrait_urls.get(article.position, ""),
            utm_source,
            magazine.language,
        )
        for article in parsed
    )
    sources = "".join(_source_section(article) for article in parsed)
    mermaid_script = (
        f"<script>\n{_mermaid_runtime()}\n</script>\n"
        if 'class="diagram-block"' in sources
        else ""
    )
    colophon = _colophon_section(
        magazine, issue, cover, article_visuals, parsed, utm_source
    )

    language_code = normalize_language(magazine.language)
    return f"""<!doctype html>
<html lang="{language_code}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="{_escape(description)}">
<meta name="generator" content="AEM Prototype 1">
<title>{_escape(document_title)}</title>
<style>
{css}
</style>
</head>
<body>
<div class="app" style="--accent:{_escape(accent)};--accent-soft:{_escape(soft)}">
  <div class="loading" aria-hidden="true">
    <span class="loading-mark">AEM</span>
    <span>{labels["preparing"]}</span>
  </div>

  <div class="stage">
    <div class="book-viewport" id="viewport" data-view="spread">
      <div class="book" id="book" data-magazine="{_escape(magazine.name)}" data-issue="{issue.number}" data-issue-label="{labels['issue']}" aria-label="{_escape(document_title)}">
        {cover_html}
        {toc_html}
        {openers}
        {colophon}
      </div>
    </div>
    <button class="edge edge-prev" data-action="prev" aria-label="{labels['previous_page']}"></button>
    <button class="edge edge-next" data-action="next" aria-label="{labels['next_page']}"></button>
  </div>

  <nav class="controls" aria-label="{labels['magazine_controls']}">
    <button type="button" data-action="prev" aria-label="{labels['previous_page']}">&#8592;</button>
    <button type="button" data-action="contents" aria-label="{labels['go_contents']}">{labels["contents"]}</button>
    <span class="page-counter" data-page-counter aria-live="polite">1 / 1</span>
    <div class="progress" aria-hidden="true"><span data-progress></span></div>
    <button type="button" data-action="next" aria-label="{labels['next_page']}">&#8594;</button>
    <button type="button" data-action="pdf" aria-label="{labels['save_pdf']}" title="{labels['save_pdf_title']}">PDF</button>
    <button type="button" data-action="fullscreen" aria-label="{labels['toggle_fullscreen']}">&#9974;</button>
  </nav>

  <div class="nojs-note">
    <p class="eyebrow">AEM</p>
    <h1>{_escape(document_title)}</h1>
    <p>{labels["nojs"]}
    <a href="issue-{issue.number:03d}.md">{labels["read_markdown"]}</a>.</p>
  </div>

  {sources}
</div>
<noscript>
<style>
  .book-viewport, .controls, .edge, .loading {{ display: none !important; }}
  .nojs-note {{ display: block !important; max-width: 780px; margin: 0 auto; padding: 48px 24px 0; }}
  .article-source {{ display: block !important; max-width: 780px; margin: 0 auto; padding: 0 24px 48px; }}
  .article-source::before {{ content: attr(data-title); display: block; font: 700 2rem/1.1 system-ui, sans-serif; margin: 2rem 0 1rem; }}
  .article-source h2, .article-source h3 {{ font-family: system-ui, sans-serif; }}
</style>
</noscript>
{mermaid_script}<script>
{js}
</script>
</body>
</html>
"""


# -- Public API ------------------------------------------------------------


def publish_issue_html(
    *,
    settings: Settings,
    db: object,
    magazine: Magazine,
    issue: Issue,
    use_images: bool = True,
    refresh_images: bool = False,
    cover_query: str | None = None,
) -> PublishResult:
    """Publish ``index.html`` next to the assembled Markdown issue."""
    if not issue.markdown_path.is_file():
        raise HtmlPublishError(
            f"No Markdown issue found at {issue.markdown_path}. "
            "Generate the issue first with: python -m aem generate issue"
        )
    try:
        markdown = issue.markdown_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise HtmlPublishError(
            f"Cannot read {issue.markdown_path}: {exc}"
        ) from exc

    articles = list(db.list_articles(issue.id))
    metadata: dict[int, ArticleMetadata] = {}
    for article in articles:
        try:
            meta = db.get_article_metadata(article.id)
        except Exception as exc:  # enrichment must not block publishing
            logger.warning(
                "Could not read metadata for article %d (%s).",
                article.position,
                exc,
            )
            continue
        if meta is not None:
            metadata[article.position] = meta

    issue_title, parsed = parse_issue_markdown(
        markdown, articles, metadata, issue.directory
    )
    if not parsed:
        parsed = [
            ParsedArticle(
                position=1,
                title=issue_title
                or (
                    f"{magazine.name} - "
                    f"{_ui_labels(magazine.language)['issue']} "
                    f"{issue.number}"
                ),
                subtitle="",
                topic="",
                author_name="",
                author_display_name="",
                author_blurb="",
                portrait=None,
                body_markdown=markdown,
            )
        ]

    assets_dir = issue.assets_dir
    assets_dir.mkdir(parents=True, exist_ok=True)
    existing_credits = _load_credits(assets_dir / "credits.json")

    cover, article_visuals, credits = _prepare_visuals(
        settings=settings,
        magazine=magazine,
        parsed=parsed,
        assets_dir=assets_dir,
        existing_credits=existing_credits,
        use_images=use_images,
        refresh_images=refresh_images,
        cover_query=cover_query,
    )
    portrait_urls = _copy_portraits(settings, parsed, assets_dir)
    html_text = render_issue_html(
        magazine=magazine,
        issue=issue,
        issue_title=issue_title,
        parsed=parsed,
        cover=cover,
        article_visuals=article_visuals,
        portrait_urls=portrait_urls,
    )

    try:
        write_text_atomic(issue.html_path, html_text)
        write_text_atomic(
            assets_dir / "credits.json",
            json.dumps(credits, indent=2, ensure_ascii=False) + "\n",
        )
    except OSError as exc:
        raise HtmlPublishError(
            f"Cannot write the HTML edition: {exc}"
        ) from exc

    visual_count = int(cover.available) + sum(
        1 for visual in article_visuals.values() if visual.available
    )
    logger.info(
        "HTML edition written to %s (%d article(s), %d image(s))",
        issue.html_path,
        len(parsed),
        visual_count,
    )
    return PublishResult(
        html_path=issue.html_path,
        assets_dir=assets_dir,
        article_count=len(parsed),
        visual_count=visual_count,
    )
