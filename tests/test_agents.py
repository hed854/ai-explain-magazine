from __future__ import annotations

import unittest

from aem.agents import NotAgent, concatenate_articles
from aem.models import AssemblyRequest, GeneratedArticle


class NotAgentTests(unittest.IsolatedAsyncioTestCase):
    async def test_reducer_only_concatenates_articles(self) -> None:
        request = AssemblyRequest(
            magazine_name="Test Magazine",
            magazine_prompt="editorial line",
            issue_number=7,
            issue_title="The Issue",
            articles=(
                GeneratedArticle(
                    position=1,
                    topic="First",
                    author_name="it-teacher",
                    format_name="deep-dive",
                    markdown="## First\n\nBody one.\n",
                ),
                GeneratedArticle(
                    position=2,
                    topic="Second",
                    author_name="golden-retriever",
                    format_name="terminology",
                    markdown="## Second\n\nBody two.",
                ),
            ),
        )

        result = await NotAgent(concatenate_articles).run(request)

        self.assertEqual(
            result.output,
            "## First\n\nBody one.\n\n## Second\n\nBody two.\n",
        )
        self.assertNotIn("Test Magazine", result.output)
        self.assertNotIn("The Issue", result.output)

    async def test_empty_article_list(self) -> None:
        request = AssemblyRequest(
            magazine_name="Test Magazine",
            magazine_prompt="",
            issue_number=1,
            issue_title="Empty",
            articles=(),
        )
        result = await NotAgent(concatenate_articles).run(request)
        self.assertEqual(result.output, "")


if __name__ == "__main__":
    unittest.main()
