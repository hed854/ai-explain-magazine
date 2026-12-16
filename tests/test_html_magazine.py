from __future__ import annotations

import json
import logging
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from aem.config import Settings
from aem.html_magazine import (
    ParsedArticle,
    Visual,
    _article_image_query,
    _cover_image_query,
    parse_issue_markdown,
    publish_issue_html,
    render_issue_html,
    render_markdown,
)
from aem.models import Article, ArticleMetadata, Issue, Magazine
from aem.unsplash import UnsplashPhoto

MARKDOWN = """# Test Magazine - Issue #1

## First Article: A Test

![Portrait of Jane Doe](<../../../authors/person-01.png>)

*By Jane Doe*

Jane Doe is a test author who writes about test topics and explains things
clearly for readers. This article examines the first topic.

Opening paragraph of the first body.

### A subheading

More body text with a [link](https://example.com).

## Second Article: Another Test

*By John Smith*

John Smith writes about second topics for readers and explains the stakes
clearly in a way that stays useful and grounded for everyone.

Second body paragraph.
"""


class FakeDb:
    def __init__(
        self,
        articles: list[Article],
        metadata: dict[int, ArticleMetadata],
    ):
        self.articles = articles
        self.metadata = metadata

    def list_articles(self, issue_id: int) -> list[Article]:
        return self.articles

    def get_article_metadata(self, article_id: int) -> ArticleMetadata | None:
        return self.metadata.get(article_id)


def make_articles() -> list[Article]:
    return [
        Article(
            id=1,
            issue_id=1,
            position=1,
            input_keywords=("nvidia", "blackwell"),
            topic="nvidia blackwell",
            keywords=("nvidia", "blackwell"),
            author_name="person",
            format_name="deep-dive",
        ),
        Article(
            id=2,
            issue_id=1,
            position=2,
            input_keywords=("local models",),
            topic="local models",
            keywords=("local models", "quantization"),
            author_name="person",
            format_name="terminology",
        ),
    ]


def make_metadata(portrait: Path | None = None) -> dict[int, ArticleMetadata]:
    return {
        1: ArticleMetadata(
            title="First Article: A Test",
            subtitle="A test subtitle for the first story",
            lead="Opening paragraph of the first body.",
            author_display_name="Jane Doe",
            author_blurb=(
                "Jane Doe is a test author who writes about test topics and "
                "explains things clearly for readers. This article examines "
                "the first topic."
            ),
            author_portrait=str(portrait or ""),
        ),
        2: ArticleMetadata(
            title="Second Article: Another Test",
            subtitle="A second subtitle for the issue",
            lead="Second body paragraph.",
            author_display_name="John Smith",
            author_blurb=(
                "John Smith writes about second topics for readers and "
                "explains the stakes clearly in a way that stays useful and "
                "grounded for everyone."
            ),
            author_portrait="",
        ),
    }


class MarkdownRenderingTests(unittest.TestCase):
    def test_inline_math_becomes_mathml(self) -> None:
        html = render_markdown(
            r"the token $t_2$ and $P'(t_1) = P(t_1) + \delta$."
        )
        self.assertIn("<math", html)
        self.assertIn('display="inline"', html)
        self.assertNotIn("$t_2$", html)
        self.assertNotIn(r"\delta", html)
        self.assertIn("&#x003B4;", html)

    def test_block_math_gets_a_wrapper(self) -> None:
        html = render_markdown(
            "Before.\n\n$$\nP(t) = \\frac{1}{2}\n$$\n\nAfter."
        )
        self.assertIn('<div class="math-block"><math', html)
        self.assertIn('display="block"', html)
        self.assertIn("<mfrac>", html)

    def test_currency_is_not_treated_as_math(self) -> None:
        html = render_markdown("It costs $5 and $10, not $x$.")
        self.assertIn("costs $5 and $10", html)
        self.assertIn("<math", html)

    def test_invalid_math_falls_back_to_styled_code(self) -> None:
        html = render_markdown(r"Before $\invalid{$ after.")
        self.assertIn("math-fallback", html)
        self.assertNotIn("<math", html)

    def test_fenced_code_is_highlighted_with_pygments(self) -> None:
        html = render_markdown(
            "```python\ndef f(x):\n    # comment\n    return x + 1\n```"
        )
        self.assertIn('class="language-python"', html)
        self.assertIn('class="k"', html)
        self.assertIn('class="nf"', html)
        self.assertIn('class="c1"', html)

    def test_unknown_code_language_is_still_safe(self) -> None:
        html = render_markdown("```not-a-language\nplain < code\n```")
        self.assertIn("plain &lt; code", html)
        self.assertIn("<pre>", html)

    def test_mermaid_fence_becomes_a_diagram_container(self) -> None:
        html = render_markdown(
            "```mermaid\nflowchart TD\n    A[Start] --> B{End}\n```"
        )
        self.assertIn('class="diagram-block" data-diagram="mermaid"', html)
        self.assertIn('<pre class="diagram-source">', html)
        self.assertIn('<div class="diagram-render"></div>', html)
        self.assertIn("A[Start] --&gt; B{End}", html)
        self.assertNotIn("language-mermaid", html)

    def test_mermaid_source_is_escaped(self) -> None:
        html = render_markdown(
            '```mermaid\nflowchart TD\n    A["<img src=x onerror=1>"]\n```'
        )
        self.assertIn("&lt;img src=x onerror=1&gt;", html)
        self.assertNotIn("<img src=x", html)

    def test_issue_html_includes_mathml_and_pygments_css(self) -> None:
        parsed = [
            ParsedArticle(
                position=1,
                title="Math and code",
                subtitle="",
                topic="test",
                author_name="",
                author_display_name="",
                author_blurb="",
                portrait=None,
                body_markdown=(
                    "Inline $t_2$ and:\n\n"
                    "```python\n"
                    "def f(x):\n"
                    "    return x + 1\n"
                    "```\n"
                ),
            )
        ]
        magazine = Magazine(
            id=1,
            name="Test Magazine",
            slug="test",
            directory=Path("."),
            created_at="2026-01-01T00:00:00+00:00",
        )
        issue = Issue(
            id=1,
            magazine_id=1,
            number=1,
            directory=Path("."),
            title="Test Magazine - Issue #1",
            status="generated",
            created_at="2026-01-01T00:00:00+00:00",
        )
        html = render_issue_html(
            magazine=magazine,
            issue=issue,
            issue_title="Test Magazine - Issue #1",
            parsed=parsed,
            cover=Visual(source="none"),
            article_visuals={},
            portrait_urls={},
        )
        self.assertIn("<math", html)
        self.assertIn('<span class="k">def</span>', html)
        self.assertIn(".page-body .page-content pre .k", html)


class ParsingTests(unittest.TestCase):
    def test_parses_titles_bodies_bylines_and_blurbs(self) -> None:
        issue_title, parsed = parse_issue_markdown(
            MARKDOWN, make_articles(), make_metadata()
        )
        self.assertEqual(issue_title, "Test Magazine - Issue #1")
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0].title, "First Article: A Test")
        self.assertEqual(parsed[0].subtitle, "A test subtitle for the first story")
        self.assertEqual(parsed[0].author_display_name, "Jane Doe")
        self.assertIn("test author", parsed[0].author_blurb)
        self.assertTrue(parsed[0].body_markdown.startswith("Opening paragraph"))
        self.assertIn("### A subheading", parsed[0].body_markdown)
        self.assertNotIn("*By Jane Doe*", parsed[0].body_markdown)
        self.assertEqual(parsed[1].title, "Second Article: Another Test")
        self.assertTrue(parsed[1].body_markdown.startswith("Second body"))

    def test_falls_back_to_headings_without_database_rows(self) -> None:
        issue_title, parsed = parse_issue_markdown(MARKDOWN, [], {})
        self.assertEqual(issue_title, "Test Magazine - Issue #1")
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0].title, "First Article: A Test")
        self.assertEqual(parsed[1].title, "Second Article: Another Test")

    def test_parses_french_byline_block(self) -> None:
        markdown = (
            "# Test Magazine - Numéro 1\n\n"
            "## Titre français\n\n"
            "![Portrait de Jane Doe](<../../../authors/person-01.png>)\n\n"
            "*Par Jane Doe*\n\n"
            "Jane Doe écrit sur les tests.\n\n"
            "Premier paragraphe du corps.\n"
        )
        _, parsed = parse_issue_markdown(markdown, [], {})

        self.assertEqual(parsed[0].author_display_name, "Jane Doe")
        self.assertIn(
            "Premier paragraphe du corps.", parsed[0].body_markdown
        )
        self.assertNotIn("*Par Jane Doe*", parsed[0].body_markdown)

    def test_parses_metadata_blurb_with_html_tags(self) -> None:
        metadata = make_metadata()
        metadata[1] = ArticleMetadata(
            title="First Article: A Test",
            subtitle="A test subtitle",
            lead="",
            author_display_name="Jane Doe",
            author_blurb="<p>Jane Doe writes about tests.</p>",
        )
        markdown = MARKDOWN.replace(
            "Jane Doe is a test author who writes about test topics and explains things\n"
            "clearly for readers. This article examines the first topic.",
            "<p>Jane Doe writes about tests.</p>",
        )
        _, parsed = parse_issue_markdown(markdown, make_articles(), metadata)
        self.assertEqual(parsed[0].author_blurb, "Jane Doe writes about tests.")
        self.assertTrue(parsed[0].body_markdown.startswith("Opening paragraph"))


class RenderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.magazine = Magazine(
            id=1,
            name="Test Magazine",
            slug="test-magazine",
            directory=Path("."),
            created_at="2026-01-01T00:00:00+00:00",
        )
        self.issue = Issue(
            id=1,
            magazine_id=1,
            number=1,
            directory=Path("."),
            title="Test Magazine - Issue #1",
            status="generated",
            created_at="2026-01-01T00:00:00+00:00",
            generated_at="2026-01-02T00:00:00+00:00",
        )
        _, self.parsed = parse_issue_markdown(
            MARKDOWN, make_articles(), make_metadata()
        )

    def render(self, parsed: list[ParsedArticle] | None = None) -> str:
        return render_issue_html(
            magazine=self.magazine,
            issue=self.issue,
            issue_title="Test Magazine - Issue #1",
            parsed=parsed or self.parsed,
            cover=Visual(source="none"),
            article_visuals={},
            portrait_urls={},
        )

    def test_cover_contains_title_issue_and_article_titles(self) -> None:
        html = self.render()
        self.assertIn('class="cover-masthead"', html)
        self.assertIn('class="cover-title">Test Magazine</h1>', html)
        self.assertIn("Issue 01", html)
        self.assertIn('class="cover-titles" data-count="2"', html)
        self.assertIn('class="cover-band-label">deep-dive</span>', html)
        self.assertIn('class="cover-band-label">terminology</span>', html)
        self.assertIn("First Article: A Test", html)
        self.assertIn("Second Article: Another Test", html)
        self.assertIn('data-magazine="Test Magazine"', html)
        self.assertNotIn("cover-kicker", html)
        self.assertNotIn("stories in this issue", html)
        self.assertNotIn("cover-card", html)
        self.assertNotIn("cover-deck", html)
        self.assertIn("--accent:#1f5eff", html)

    def test_cover_has_one_band_per_article(self) -> None:
        html = self.render()
        self.assertEqual(html.count('class="cover-band-label"'), len(self.parsed))

    def test_cover_band_falls_back_to_feature_label(self) -> None:
        parsed = [replace(self.parsed[0], format_name="")]
        html = self.render(parsed)
        self.assertIn('class="cover-band-label">Feature</span>', html)

    def test_contents_and_article_sources_are_present(self) -> None:
        html = self.render()
        self.assertIn("Contents", html)
        self.assertIn("A test subtitle for the first story", html)
        self.assertIn('data-toc-link="1"', html)
        self.assertIn('class="article-source" data-article="1"', html)
        self.assertIn("<h3>A subheading</h3>", html)
        self.assertIn('href="https://example.com"', html)
        self.assertNotIn("Article 01", html)
        self.assertIn('<p class="eyebrow">deep-dive</p>', html)
        self.assertIn('<p class="eyebrow">terminology</p>', html)

    def test_issue_html_inlines_mermaid_only_when_needed(self) -> None:
        self.assertNotIn("__esbuild_esm_mermaid_nm", self.render())
        parsed = [
            replace(
                self.parsed[0],
                body_markdown="```mermaid\nflowchart TD\n    A --> B\n```",
            )
        ]
        html = self.render(parsed)
        self.assertIn("__esbuild_esm_mermaid_nm", html)
        self.assertIn('class="diagram-block"', html)

    def test_french_magazine_localizes_reading_interface(self) -> None:
        magazine = replace(self.magazine, language="fr")
        html = render_issue_html(
            magazine=magazine,
            issue=self.issue,
            issue_title="Test Magazine - Numéro 1",
            parsed=self.parsed,
            cover=Visual(source="none"),
            article_visuals={},
            portrait_urls={},
        )

        self.assertIn('<html lang="fr">', html)
        self.assertIn("Sommaire", html)
        self.assertIn("Dans ce numéro", html)
        self.assertIn("Numéro 01", html)
        self.assertIn(">Par ", html)
        self.assertIn('data-issue-label="Numéro"', html)
        self.assertIn("Enregistrer en PDF", html)
        self.assertNotIn(">Contents<", html)
        self.assertIn(
            'class="cover-band-label">Zoom</span>', html
        )
        self.assertIn(
            'class="cover-band-label">Terminologie</span>', html
        )
        self.assertIn('<p class="eyebrow">Zoom</p>', html)
        self.assertIn(
            '<p class="eyebrow">Terminologie</p>', html
        )
        self.assertNotIn(
            'class="cover-band-label">deep-dive</span>', html
        )
        self.assertNotIn(
            'class="cover-band-label">terminology</span>', html
        )

    def test_french_format_labels_are_localized(self) -> None:
        magazine = replace(self.magazine, language="fr")
        parsed = [
            replace(
                self.parsed[0],
                position=index,
                format_name=format_name,
            )
            for index, format_name in enumerate(
                (
                    "terminology",
                    "pros-cons",
                    "diy",
                    "deep-dive",
                    "interview",
                ),
                start=1,
            )
        ]
        html = render_issue_html(
            magazine=magazine,
            issue=self.issue,
            issue_title="Test Magazine - Numéro 1",
            parsed=parsed,
            cover=Visual(source="none"),
            article_visuals={},
            portrait_urls={},
        )

        for raw, label in (
            ("terminology", "Terminologie"),
            ("pros-cons", "Pour-Contre"),
            ("diy", "Tutorial"),
            ("deep-dive", "Zoom"),
            ("interview", "Entretien"),
        ):
            self.assertIn(
                f'class="cover-band-label">{label}</span>', html
            )
            self.assertIn(f'<p class="eyebrow">{label}</p>', html)
            self.assertNotIn(
                f'class="cover-band-label">{raw}</span>', html
            )

    def test_metadata_and_markdown_html_are_escaped(self) -> None:
        parsed = list(self.parsed)
        parsed[0] = ParsedArticle(
            position=1,
            title="A <script>alert(1)</script> Title",
            subtitle="<b>subtitle</b>",
            topic="test",
            author_name="person",
            author_display_name="Jane <b>Doe</b>",
            author_blurb="<script>bad()</script>",
            portrait=None,
            body_markdown="A paragraph with <script>alert(2)</script>.",
        )
        html = self.render(parsed)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertNotIn("<script>bad()</script>", html)
        self.assertNotIn("<script>alert(2)</script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)

    def test_no_external_stylesheets_or_fonts(self) -> None:
        html = self.render()
        self.assertNotIn('<link rel="stylesheet"', html)
        self.assertNotIn("fonts.googleapis.com", html)
        self.assertNotIn("cdn.jsdelivr.net", html)

    def test_pdf_control_and_print_pages_are_present(self) -> None:
        html = self.render()
        self.assertIn('data-action="pdf"', html)
        self.assertIn("Save as PDF", html)
        self.assertIn("@page", html)
        self.assertIn("size: 210mm 297mm", html)
        self.assertIn("print-sheet", html)

    def test_unsplash_hotlink_and_attribution(self) -> None:
        parsed = self.parsed
        cover = Visual(
            source="unsplash",
            url="https://images.unsplash.com/photo-1?ixid=xyz&w=1600",
            srcset="https://images.unsplash.com/photo-1?ixid=xyz&w=800 800w",
            sizes="100vw",
            alt="A test scene",
            color="336699",
            raw_url="https://images.unsplash.com/photo-1?ixid=xyz",
            photographer="Ada Lens",
            photographer_url="https://unsplash.com/@adalens",
            photo_url="https://unsplash.com/photos/abc123",
            photo_id="abc123",
        )
        html = render_issue_html(
            magazine=self.magazine,
            issue=self.issue,
            issue_title="Test Magazine - Issue #1",
            parsed=parsed,
            cover=cover,
            article_visuals={},
            portrait_urls={},
        )
        self.assertIn("images.unsplash.com/photo-1", html)
        self.assertIn("ixid=xyz", html)
        self.assertIn("Photo by", html)
        self.assertIn("Ada Lens", html)
        self.assertIn("utm_source=aem_magazine", html)
        self.assertIn("utm_medium=referral", html)


class PublishTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)
        self.magazine_dir = self.root / "library" / "test-magazine"
        self.issue_dir = self.magazine_dir / "001"
        self.issue_dir.mkdir(parents=True)
        (self.root / "authors").mkdir()
        (self.root / "formats").mkdir()
        self.portrait = self.root / "authors" / "person-01.png"
        self.portrait.write_bytes(b"\x89PNG\r\n\x1a\nfake")

        self.magazine = Magazine(
            id=1,
            name="Test Magazine",
            slug="test-magazine",
            directory=self.magazine_dir,
            created_at="2026-01-01T00:00:00+00:00",
        )
        self.issue = Issue(
            id=1,
            magazine_id=1,
            number=1,
            directory=self.issue_dir,
            title="Test Magazine - Issue #1",
            status="generated",
            created_at="2026-01-01T00:00:00+00:00",
            generated_at="2026-01-02T00:00:00+00:00",
        )
        self.settings = Settings(
            data_dir=self.root,
            library_dir=self.root / "library",
            authors_dir=self.root / "authors",
            formats_dir=self.root / "formats",
            db_path=self.root / "aem.db",
            base_url="http://localhost:1234/v1",
            api_key="test",
            interviewer_model="test",
            writer_model="test",
            metadata_model="test",
            log_level=logging.INFO,
        )
        self.metadata = make_metadata(self.portrait)
        self.metadata[1] = ArticleMetadata(
            title="First Article: A Test",
            subtitle="A test subtitle for the first story",
            lead="",
            author_display_name="Jane Doe",
            author_blurb=(
                "Jane Doe is a test author who writes about test topics."
            ),
            author_portrait=str(self.portrait),
        )
        self.db = FakeDb(make_articles(), self.metadata)

    def test_publishes_html_assets_and_credits(self) -> None:
        self.issue.markdown_path.write_text(MARKDOWN, encoding="utf-8")
        result = publish_issue_html(
            settings=self.settings,
            db=self.db,
            magazine=self.magazine,
            issue=self.issue,
            use_images=False,
        )
        self.assertTrue(result.html_path.is_file())
        self.assertEqual(result.html_path.name, "index.html")
        self.assertEqual(result.html_path, self.issue_dir / "index.html")
        self.assertTrue((self.issue_dir / "assets" / "credits.json").is_file())
        self.assertTrue(
            (
                self.issue_dir
                / "assets"
                / "portraits"
                / "portrait-01.png"
            ).is_file()
        )
        html = result.html_path.read_text(encoding="utf-8")
        self.assertIn("assets/portraits/portrait-01.png", html)
        self.assertIn("First Article: A Test", html)
        credits = json.loads(
            (self.issue_dir / "assets" / "credits.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(credits["cover"]["source"], "none")
        self.assertEqual(credits["articles"]["1"]["source"], "none")

    def test_local_overrides_win_without_unsplash(self) -> None:
        self.issue.markdown_path.write_text(MARKDOWN, encoding="utf-8")
        assets = self.issue_dir / "assets"
        assets.mkdir()
        (assets / "cover.jpg").write_bytes(b"cover")
        (assets / "article-01.png").write_bytes(b"article")
        result = publish_issue_html(
            settings=self.settings,
            db=self.db,
            magazine=self.magazine,
            issue=self.issue,
            use_images=True,
        )
        html = result.html_path.read_text(encoding="utf-8")
        self.assertIn('src="assets/cover.jpg"', html)
        self.assertIn('src="assets/article-01.png"', html)
        credits = json.loads(
            (assets / "credits.json").read_text(encoding="utf-8")
        )
        self.assertEqual(credits["cover"]["source"], "local")
        self.assertEqual(credits["articles"]["1"]["source"], "local")

    def test_existing_unsplash_credits_are_reused_without_a_key(self) -> None:
        self.issue.markdown_path.write_text(MARKDOWN, encoding="utf-8")
        assets = self.issue_dir / "assets"
        assets.mkdir()
        entry = {
            "source": "unsplash",
            "raw_url": "https://images.unsplash.com/photo-1?ixid=xyz",
            "alt": "A test scene",
            "color": "#336699",
            "photographer": "Ada Lens",
            "photographer_url": "https://unsplash.com/@adalens",
            "photo_url": "https://unsplash.com/photos/abc123",
            "query": "nvidia blackwell",
            "photo_id": "abc123",
            "download_triggered": True,
        }
        (assets / "credits.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "cover": entry,
                    "articles": {"1": entry, "2": entry},
                }
            ),
            encoding="utf-8",
        )
        result = publish_issue_html(
            settings=self.settings,
            db=self.db,
            magazine=self.magazine,
            issue=self.issue,
            use_images=True,
        )
        html = result.html_path.read_text(encoding="utf-8")
        self.assertIn("images.unsplash.com/photo-1", html)
        self.assertIn("ixid=xyz", html)
        self.assertIn("Ada Lens", html)
        self.assertIn("utm_source=aem_magazine", html)
        self.assertEqual(result.visual_count, 3)

    def test_new_unsplash_photo_is_hotlinked_and_credited(self) -> None:
        self.issue.markdown_path.write_text(MARKDOWN, encoding="utf-8")
        photo = UnsplashPhoto(
            id="abc123",
            width=4000,
            height=3000,
            color="#336699",
            description="A test scene",
            alt_description="A test scene",
            raw_url="https://images.unsplash.com/photo-1?ixid=xyz",
            page_url="https://unsplash.com/photos/abc123",
            download_location="https://api.unsplash.com/photos/abc123/download",
            photographer="Ada Lens",
            photographer_username="adalens",
            photographer_url="https://unsplash.com/@adalens",
        )

        class FakeClient:
            def __init__(self, *args: object, **kwargs: object):
                self.utm_source = "aem_magazine"
                self.downloads: list[str] = []

            def pick(self, query: str, **kwargs: object) -> UnsplashPhoto:
                return photo

            def trigger_download(self, selected: UnsplashPhoto) -> bool:
                self.downloads.append(selected.id)
                return True

        settings = Settings(
            **{
                **self.settings.__dict__,
                "unsplash_access_key": "test-key",
            }
        )
        with patch("aem.html_magazine.UnsplashClient", FakeClient):
            result = publish_issue_html(
                settings=settings,
                db=self.db,
                magazine=self.magazine,
                issue=self.issue,
                use_images=True,
            )
        html = result.html_path.read_text(encoding="utf-8")
        self.assertIn("images.unsplash.com/photo-1", html)
        self.assertIn("Ada Lens", html)
        self.assertIn("utm_source=aem_magazine", html)
        self.assertEqual(result.visual_count, 3)
        credits = json.loads(
            (self.issue_dir / "assets" / "credits.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(credits["cover"]["source"], "unsplash")
        self.assertTrue(credits["cover"]["download_triggered"])

    def test_missing_markdown_raises(self) -> None:
        with self.assertRaises(Exception):
            publish_issue_html(
                settings=self.settings,
                db=self.db,
                magazine=self.magazine,
                issue=self.issue,
                use_images=False,
            )


class _LastTwoRng:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], int]] = []

    def sample(self, values: tuple[str, ...], k: int) -> list[str]:
        items = list(values)
        self.calls.append((items, k))
        return items[-k:]


class ImageQueryTests(unittest.TestCase):
    def _article(
        self,
        *,
        position: int = 1,
        title: str = "Ghost in the Machine",
        topic: str = "deskilling",
        keywords: tuple[str, ...] = (
            "deskilling",
            "fatigue",
            "cognitive",
            "ai",
        ),
    ) -> ParsedArticle:
        return ParsedArticle(
            position=position,
            title=title,
            subtitle="",
            topic=topic,
            author_name="",
            author_display_name="",
            author_blurb="",
            portrait=None,
            body_markdown="",
            format_name="deep-dive",
            keywords=keywords,
        )

    def test_article_query_uses_two_keywords_and_topic_without_title(
        self,
    ) -> None:
        rng = _LastTwoRng()
        query = _article_image_query(self._article(), rng)  # type: ignore[arg-type]

        self.assertEqual(rng.calls, [(["deskilling", "fatigue", "cognitive", "ai"], 2)])
        self.assertEqual(query, "cognitive ai deskilling")
        self.assertNotIn("Ghost", query)

    def test_article_query_falls_back_to_topic_only(self) -> None:
        article = self._article(
            title="Titre Localisé Sans Rapport",
            topic="agents",
            keywords=(),
        )
        query = _article_image_query(article, _LastTwoRng())  # type: ignore[arg-type]
        self.assertEqual(query, "agents")
        self.assertNotIn("Titre", query)

    def test_article_query_uses_one_keyword_when_only_one_exists(self) -> None:
        article = self._article(keywords=("solo",), topic="agents")
        rng = _LastTwoRng()
        query = _article_image_query(article, rng)  # type: ignore[arg-type]
        self.assertEqual(rng.calls, [(["solo"], 1)])
        self.assertEqual(query, "solo agents")

    def test_cover_query_uses_two_random_keywords_per_article_without_titles(
        self,
    ) -> None:
        first = self._article(
            title="First Localized Title",
            keywords=("alpha", "beta", "gamma"),
        )
        second = self._article(
            position=2,
            title="Second Localized Title",
            keywords=("delta", "epsilon", "zeta"),
        )
        magazine = Magazine(
            id=1,
            name="Local News",
            slug="local-news",
            directory=Path("."),
            created_at="",
        )

        query = _cover_image_query([first, second], magazine, _LastTwoRng())  # type: ignore[arg-type]

        self.assertEqual(query, "beta gamma epsilon zeta")
        self.assertNotIn("Localized", query)
        self.assertNotIn("Title", query)


if __name__ == "__main__":
    unittest.main()
