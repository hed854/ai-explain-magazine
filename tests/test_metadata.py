from __future__ import annotations

import unittest

from pydantic_ai import ModelRetry

from aem.metadata import (
    AuthorContext,
    SubtitleContext,
    extract_lead,
    extract_title,
    fallback_blurb,
    fallback_display_name,
    fallback_subtitle,
    prompt_hash,
    validate_author_profile,
    validate_subtitle,
)
from aem.schemas import ArticleMetadataOut, AuthorProfileOut


class ExtractionTests(unittest.TestCase):
    def test_title_comes_from_the_first_heading(self) -> None:
        self.assertEqual(
            extract_title("## The Silicon Scramble\n\nBody."),
            "The Silicon Scramble",
        )
        self.assertEqual(extract_title("# Plain H1\n\nBody."), "Plain H1")

    def test_title_strips_inline_markdown(self) -> None:
        self.assertEqual(
            extract_title("## **Bold** and *linked* [text](https://x.y)\n"),
            "Bold and linked text",
        )

    def test_title_is_empty_without_heading(self) -> None:
        self.assertEqual(extract_title("Just some text."), "")

    def test_lead_is_the_first_prose_paragraph(self) -> None:
        draft = (
            "## The Silicon Scramble\n\n"
            "The opening paragraph sets the stakes for the whole story.\n\n"
            "### 1. Blackwell\n\n"
            "Definition text.\n"
        )
        self.assertEqual(
            extract_lead(draft),
            "The opening paragraph sets the stakes for the whole story.",
        )

    def test_lead_skips_code_fence_and_list(self) -> None:
        draft = (
            "## Title\n\n"
            "```python\nprint('hello')\n```\n\n"
            "- first bullet\n- second bullet\n\n"
            "The real opening paragraph lives here.\n"
        )
        self.assertEqual(
            extract_lead(draft), "The real opening paragraph lives here."
        )

    def test_lead_skips_blockquote_and_image(self) -> None:
        draft = (
            "## Title\n\n"
            "> A quoted line.\n\n"
            "![alt](https://example.com/x.png)\n\n"
            "Opening paragraph.\n"
        )
        self.assertEqual(extract_lead(draft), "Opening paragraph.")

    def test_lead_collapses_internal_line_breaks(self) -> None:
        draft = "## Title\n\nFirst line of the lead\ncontinues on the next line.\n"
        self.assertEqual(
            extract_lead(draft),
            "First line of the lead continues on the next line.",
        )

    def test_lead_uses_first_question_and_answer_for_interviews(self) -> None:
        draft = (
            "## Interview\n\n"
            "**Q:** What is a local model?\n\n"
            "**A:** A model that runs on your own hardware.\n\n"
            "**Q:** Next question?\n\n"
            "**A:** Another answer.\n"
        )
        self.assertEqual(
            extract_lead(draft),
            "**Q:** What is a local model?\n\n"
            "**A:** A model that runs on your own hardware.",
        )

    def test_lead_falls_back_to_first_two_sentences(self) -> None:
        draft = (
            "## Title\n\n"
            "> A quote. With two sentences. Here.\n\n"
            "```code```\n"
        )
        self.assertEqual(extract_lead(draft), "A quote. With two sentences.")

    def test_lead_is_empty_without_any_text(self) -> None:
        self.assertEqual(extract_lead(""), "")


class FallbackTests(unittest.TestCase):
    def test_display_name_is_deterministic(self) -> None:
        first = fallback_display_name("jaded-critic")
        second = fallback_display_name("jaded-critic")
        self.assertEqual(first, second)
        self.assertRegex(first, r"^[A-Z][a-z'’-]+ [A-Z][a-z'’-]+$")

    def test_display_name_avoids_taken_names(self) -> None:
        taken = frozenset({fallback_display_name("jaded-critic")})
        self.assertNotIn(
            fallback_display_name("jaded-critic", taken).casefold(),
            {name.casefold() for name in taken},
        )

    def test_blurb_mentions_the_byline_and_stays_third_person(self) -> None:
        blurb = fallback_blurb(
            "jaded-critic",
            "An experienced but disillusioned writer. Prone to tangents.",
            "Martin Keller",
        )
        self.assertIn("Martin Keller", blurb)
        self.assertNotRegex(blurb, r"(?i)\b(i|we|you|your|my)\b")
        self.assertLessEqual(len(blurb.split()), 50)

    def test_subtitle_uses_the_topic(self) -> None:
        self.assertEqual(
            fallback_subtitle("nvidia blackwell"),
            "A closer look at nvidia blackwell",
        )
        self.assertEqual(fallback_subtitle("  "), "A closer look")

    def test_prompt_hash_is_stable(self) -> None:
        self.assertEqual(prompt_hash("abc"), prompt_hash(" abc "))
        self.assertNotEqual(prompt_hash("abc"), prompt_hash("abd"))


class AuthorProfileValidatorTests(unittest.TestCase):
    def _context(self, taken: tuple[str, ...] = ()) -> AuthorContext:
        return AuthorContext(
            author_key="jaded-critic",
            author_prompt=(
                "An experienced but disillusioned writer. Likes retro "
                "tech and often rambles about the Commodore 64."
            ),
            taken_names=taken,
        )

    def _valid(self) -> AuthorProfileOut:
        return AuthorProfileOut(
            display_name="Martin Keller",
            blurb=(
                "Martin Keller has spent more than two decades covering "
                "the technology industry with a permanently weary eye. "
                "He still prefers the honest hum of retro machines over "
                "shiny new ones."
            ),
        )

    def test_valid_profile_passes(self) -> None:
        data = validate_author_profile(self._context(), self._valid())
        self.assertEqual(data.display_name, "Martin Keller")

    def test_short_name_is_rejected(self) -> None:
        data = AuthorProfileOut(
            display_name="Keller", blurb=self._valid().blurb
        )
        with self.assertRaises(ModelRetry):
            validate_author_profile(self._context(), data)

    def test_public_figure_name_is_rejected(self) -> None:
        data = AuthorProfileOut(
            display_name="Jensen Huang", blurb=self._valid().blurb
        )
        with self.assertRaises(ModelRetry):
            validate_author_profile(self._context(), data)

    def test_internal_key_in_name_is_rejected(self) -> None:
        data = AuthorProfileOut(
            display_name="Jaded Critic", blurb=self._valid().blurb
        )
        with self.assertRaises(ModelRetry):
            validate_author_profile(self._context(), data)

    def test_taken_name_is_rejected(self) -> None:
        context = self._context(taken=("Martin Keller",))
        with self.assertRaises(ModelRetry):
            validate_author_profile(context, self._valid())

    def test_blurb_word_count_is_enforced(self) -> None:
        data = AuthorProfileOut(
            display_name="Martin Keller",
            blurb="Martin Keller writes things.",
        )
        with self.assertRaises(ModelRetry):
            validate_author_profile(self._context(), data)

    def test_first_person_blurb_is_rejected(self) -> None:
        data = AuthorProfileOut(
            display_name="Martin Keller",
            blurb=(
                "Martin Keller has covered the technology industry for "
                "two decades with a permanently weary eye, and I still "
                "prefer retro machines over modern ones these days."
            ),
        )
        with self.assertRaises(ModelRetry):
            validate_author_profile(self._context(), data)

    def test_ai_mention_is_rejected(self) -> None:
        data = AuthorProfileOut(
            display_name="Martin Keller",
            blurb=(
                "Martin Keller is a persona who has covered the "
                "technology beat for two decades with a permanently "
                "weary eye for hype cycles and questionable launches."
            ),
        )
        with self.assertRaises(ModelRetry):
            validate_author_profile(self._context(), data)

    def test_missing_byline_mention_is_rejected(self) -> None:
        data = AuthorProfileOut(
            display_name="Martin Keller",
            blurb=(
                "The columnist has spent more than two decades covering "
                "the technology industry with a permanently weary eye "
                "for hype cycles and vendor promises from chipmakers."
            ),
        )
        with self.assertRaises(ModelRetry):
            validate_author_profile(self._context(), data)

    def test_verbatim_prompt_copy_is_rejected(self) -> None:
        data = AuthorProfileOut(
            display_name="Martin Keller",
            blurb=(
                "Over twenty years on the beat, Martin Keller is an "
                "experienced but disillusioned writer who likes retro "
                "tech and often rambles about the Commodore 64 era."
            ),
        )
        with self.assertRaises(ModelRetry):
            validate_author_profile(self._context(), data)


class SubtitleValidatorTests(unittest.TestCase):
    def _context(
        self, title: str = "The Silicon Scramble", taken: tuple[str, ...] = ()
    ) -> SubtitleContext:
        return SubtitleContext(
            title=title,
            topic="nvidia blackwell",
            taken_subtitles=taken,
        )

    def test_valid_subtitle_passes(self) -> None:
        data = ArticleMetadataOut(
            subtitle="Export controls meet the GPU arms race"
        )
        result = validate_subtitle(self._context(), data)
        self.assertEqual(result.subtitle, "Export controls meet the GPU arms race")

    def test_too_short_subtitle_is_rejected(self) -> None:
        with self.assertRaises(ModelRetry):
            validate_subtitle(
                self._context(), ArticleMetadataOut(subtitle="GPU race")
            )

    def test_title_repetition_is_rejected(self) -> None:
        with self.assertRaises(ModelRetry):
            validate_subtitle(
                self._context(),
                ArticleMetadataOut(subtitle="Silicon Scramble in silicon"),
            )

    def test_trailing_punctuation_is_rejected(self) -> None:
        with self.assertRaises(ModelRetry):
            validate_subtitle(
                self._context(),
                ArticleMetadataOut(
                    subtitle="Export controls meet the GPU arms race."
                ),
            )

    def test_duplicate_subtitle_is_rejected(self) -> None:
        context = self._context(taken=("Export controls meet the GPU arms race",))
        with self.assertRaises(ModelRetry):
            validate_subtitle(
                context,
                ArticleMetadataOut(
                    subtitle="Export controls meet the GPU arms race"
                ),
            )


if __name__ == "__main__":
    unittest.main()
