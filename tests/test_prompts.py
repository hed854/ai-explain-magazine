from __future__ import annotations

import unittest

from aem.models import (
    ArticleSourceView,
    Author,
    Format,
    PlanRequest,
)
from aem.prompts import (
    build_article_prompt,
    build_mapper_prompt,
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

    def test_mapper_prompt_contains_every_source(self) -> None:
        request = PlanRequest(
            magazine_name="Test Magazine",
            magazine_prompt="editorial line",
            issue_number=3,
            articles=(
                ArticleSourceView(
                    position=1,
                    keywords=("alpha",),
                    urls=(),
                ),
                ArticleSourceView(
                    position=2,
                    keywords=(),
                    urls=("https://example.com",),
                ),
            ),
            authors=(Author("it-teacher", "technical"),),
            formats=(Format("deep-dive", "long form"),),
        )
        prompt = build_mapper_prompt(request)
        self.assertIn("Test Magazine", prompt)
        self.assertIn("ISSUE: #3", prompt)
        self.assertIn("ARTICLES TO PLAN: 2", prompt)
        self.assertIn("--- ARTICLE 1 ---", prompt)
        self.assertIn("keywords: alpha", prompt)
        self.assertIn("urls: https://example.com", prompt)
        self.assertIn("Return exactly 2 planned article(s)", prompt)


if __name__ == "__main__":
    unittest.main()
