from __future__ import annotations

import unittest

from aem.agents import ResearchAgent
from aem.models import (
    ArticleTask,
    ResearchSourceSummary,
)
from aem.research import (
    FetchedPage,
    render_research_markdown,
    truncate_source,
)


def _task(urls: tuple[str, ...] = ()) -> ArticleTask:
    return ArticleTask(
        position=3,
        topic="Retrieval augmented generation",
        keywords=("RAG", "embeddings"),
        author_name="it-teacher",
        format_name="deep-dive",
        prompt="Write the article.",
        urls=urls,
    )


class ResearchMarkdownTests(unittest.TestCase):
    def test_rendering_is_deterministic_and_keeps_source_order(self) -> None:
        task = _task(("https://a.test", "https://b.test"))
        sources = (
            ResearchSourceSummary(
                url="https://a.test",
                title="Source A",
                summary="Summary A.",
            ),
            ResearchSourceSummary(
                url="https://b.test",
                title="Source B",
                summary="Summary B.",
            ),
        )

        first = render_research_markdown(task, sources)
        second = render_research_markdown(task, sources)

        self.assertEqual(first, second)
        self.assertTrue(first.startswith("# Research notes - Article 03\n"))
        self.assertIn("- Topic: Retrieval augmented generation", first)
        self.assertIn("- Keywords: RAG, embeddings", first)
        self.assertLess(first.index("https://a.test"), first.index("https://b.test"))
        self.assertIn("**Title:** Source A", first)
        self.assertIn("### Summary\n\nSummary A.", first)
        self.assertTrue(first.endswith("\n"))

    def test_errors_can_be_excluded_from_the_writer_handoff(self) -> None:
        task = _task(("https://a.test", "https://b.test"))
        sources = (
            ResearchSourceSummary(url="https://a.test", error="Timeout"),
            ResearchSourceSummary(
                url="https://b.test",
                title="Source B",
                summary="Summary B.",
            ),
        )

        full = render_research_markdown(task, sources)
        writer = render_research_markdown(
            task, sources, include_errors=False
        )

        self.assertIn("**Status:** fetch or summary failed", full)
        self.assertIn("> Timeout", full)
        self.assertNotIn("https://a.test", writer)
        self.assertIn("## Source 2 - https://b.test", writer)
        self.assertIn("Summary B.", writer)

    def test_empty_result_is_explicit(self) -> None:
        markdown = render_research_markdown(_task(), ())

        self.assertIn("No readable source summaries were produced.", markdown)


class TruncateSourceTests(unittest.TestCase):
    def test_short_text_is_unchanged(self) -> None:
        self.assertEqual(truncate_source("  hello  ", 100), "hello")

    def test_long_text_is_cut_and_marked(self) -> None:
        result = truncate_source("abcdefghij", 4)

        self.assertTrue(result.startswith("abcd"))
        self.assertIn("[Source truncated after 4 characters.]", result)

    def test_zero_disables_truncation(self) -> None:
        self.assertEqual(truncate_source("abcdefghij", 0), "abcdefghij")


class ResearchAgentTests(unittest.IsolatedAsyncioTestCase):
    async def test_fetches_and_summarizes_each_url_in_order(self) -> None:
        fetch_calls: list[str] = []
        summarize_calls: list[tuple[str, str, str, str]] = []

        async def fetch(url: str) -> FetchedPage:
            fetch_calls.append(url)
            return FetchedPage(
                url=url,
                title=f"Title for {url}",
                content=f"Content for {url}",
            )

        async def summarize(
            task: ArticleTask,
            url: str,
            title: str,
            content: str,
        ) -> str:
            summarize_calls.append((url, title, content, task.topic))
            return f"Summary for {url}"

        agent = ResearchAgent(fetch, summarize, max_chars=1000)
        result = (
            await agent.run(
                _task(("https://a.test", "https://b.test"))
            )
        ).output

        self.assertEqual(fetch_calls, ["https://a.test", "https://b.test"])
        self.assertEqual(
            [call[0] for call in summarize_calls],
            ["https://a.test", "https://b.test"],
        )
        self.assertEqual(
            [source.url for source in result.sources],
            ["https://a.test", "https://b.test"],
        )
        self.assertEqual(result.sources[0].title, "Title for https://a.test")
        self.assertEqual(result.sources[0].summary, "Summary for https://a.test")

    async def test_fetch_error_is_recorded_and_other_urls_continue(self) -> None:
        async def fetch(url: str) -> FetchedPage:
            if url == "https://bad.test":
                raise RuntimeError("connection refused")
            return FetchedPage(url=url, title="Good", content="Readable text")

        async def summarize(
            task: ArticleTask,
            url: str,
            title: str,
            content: str,
        ) -> str:
            return "Good summary."

        result = (
            await ResearchAgent(fetch, summarize).run(
                _task(("https://bad.test", "https://good.test"))
            )
        ).output

        self.assertEqual(len(result.sources), 2)
        self.assertIn("connection refused", result.sources[0].error)
        self.assertEqual(result.sources[1].summary, "Good summary.")

    async def test_empty_page_is_recorded_as_an_error(self) -> None:
        async def fetch(url: str) -> FetchedPage:
            return FetchedPage(url=url, title="Empty", content="   ")

        async def summarize(
            task: ArticleTask,
            url: str,
            title: str,
            content: str,
        ) -> str:
            raise AssertionError("summarize should not be called")

        result = (
            await ResearchAgent(fetch, summarize).run(
                _task(("https://empty.test",))
            )
        ).output

        self.assertEqual(result.sources[0].title, "Empty")
        self.assertIn("No readable text", result.sources[0].error)

    async def test_summary_error_is_recorded(self) -> None:
        async def fetch(url: str) -> FetchedPage:
            return FetchedPage(url=url, title="Title", content="Readable text")

        async def summarize(
            task: ArticleTask,
            url: str,
            title: str,
            content: str,
        ) -> str:
            raise RuntimeError("model unavailable")

        result = (
            await ResearchAgent(fetch, summarize).run(
                _task(("https://a.test",))
            )
        ).output

        self.assertIn("model unavailable", result.sources[0].error)

    async def test_no_urls_skips_fetch_and_summarize(self) -> None:
        async def fetch(url: str) -> FetchedPage:
            raise AssertionError("fetch should not be called")

        async def summarize(
            task: ArticleTask,
            url: str,
            title: str,
            content: str,
        ) -> str:
            raise AssertionError("summarize should not be called")

        result = (await ResearchAgent(fetch, summarize).run(_task())).output

        self.assertEqual(result.sources, ())

    async def test_content_is_truncated_before_summarization(self) -> None:
        captured: list[str] = []

        async def fetch(url: str) -> FetchedPage:
            return FetchedPage(url=url, title="Title", content="abcdefghij")

        async def summarize(
            task: ArticleTask,
            url: str,
            title: str,
            content: str,
        ) -> str:
            captured.append(content)
            return "Summary."

        await ResearchAgent(fetch, summarize, max_chars=4).run(
            _task(("https://a.test",))
        )

        self.assertTrue(captured[0].startswith("abcd"))
        self.assertIn("[Source truncated after 4 characters.]", captured[0])


if __name__ == "__main__":
    unittest.main()
