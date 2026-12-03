from __future__ import annotations

import unittest

from aem.prompts import (
    INTERVIEWER_INSTRUCTIONS,
    build_article_prompt,
    format_sources,
)


class PromptTests(unittest.TestCase):
    def test_article_prompt_matches_spec_template(self) -> None:
        prompt = build_article_prompt(
            topic="Retrieval augmented generation",
            keywords=("RAG", "vector database"),
            sources="https://example.com/article",
            author_prompt="very technical.",
            format_prompt="write a deep dive.",
            magazine_prompt="tech magazine",
        )
        self.assertEqual(
            prompt,
            "Write an article about Retrieval augmented generation "
            "(RAG, vector database).\n"
            "You write as very technical..\n"
            "Main sources (visit websites): https://example.com/article\n"
            "The article should follow this format: write a deep dive.\n"
            "The article should also follow the editorial requirements: "
            "tech magazine\n",
        )

    def test_sources_include_keywords_and_urls(self) -> None:
        self.assertEqual(
            format_sources(("https://a.test",), ("alpha", "beta")),
            "https://a.test; keywords: alpha, beta",
        )
        self.assertEqual(format_sources((), ()), "none")

    def test_empty_magazine_prompt_is_replaced(self) -> None:
        prompt = build_article_prompt(
            topic="T",
            keywords=("k",),
            sources="s",
            author_prompt="a",
            format_prompt="f",
            magazine_prompt="  ",
        )
        self.assertIn("No specific editorial requirements.", prompt)

    def test_interviewer_instructions_require_interview_structure(self) -> None:
        instructions = INTERVIEWER_INSTRUCTIONS.lower()
        self.assertIn("interview", instructions)
        self.assertIn("question", instructions)
        self.assertIn("level-2", instructions)
        self.assertIn("bold", instructions)
        self.assertIn("never use markdown headings", instructions)


if __name__ == "__main__":
    unittest.main()
