from __future__ import annotations

import asyncio
import io
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from rich.console import Console

from aem.agents import PydanticInterviewer, PydanticWriter
from aem.config import Settings
from aem.logging_setup import close_logging, configure_logging
from aem.models import ArticleTask, WriteRequest


def _settings() -> Settings:
    return Settings(
        data_dir=Path("data"),
        library_dir=Path("library"),
        authors_dir=Path("authors"),
        formats_dir=Path("formats"),
        db_path=Path("aem.db"),
        base_url="http://localhost:1234/v1",
        api_key="lm-studio",
        interviewer_model="interviewer",
        writer_model="writer",
    )


def _write_request(prompt: str, research: str = "") -> WriteRequest:
    return WriteRequest(
        task=ArticleTask(
            position=1,
            topic="Topic",
            keywords=("alpha",),
            author_name="it-teacher",
            format_name="terminology",
            prompt=prompt,
        ),
        research=research,
    )


class _FakeAgent:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def run(self, prompt: str) -> SimpleNamespace:
        self.prompts.append(prompt)
        return SimpleNamespace(output="## Article\n\nBody.")


class LoggingTests(unittest.TestCase):
    def test_configured_level_filters_console_messages(self) -> None:
        stream = io.StringIO()
        console = Console(file=stream, force_terminal=False, width=120)
        logger = configure_logging(None, console, level=logging.WARNING)
        try:
            logger.info("info message")
            logger.warning("warning message")
            logger.error("error message")
        finally:
            close_logging(logger)

        output = stream.getvalue()
        self.assertNotIn("info message", output)
        self.assertIn("warning message", output)
        self.assertIn("error message", output)

    def test_debug_level_shows_debug(self) -> None:
        stream = io.StringIO()
        console = Console(file=stream, force_terminal=False, width=120)
        logger = configure_logging(None, console, level=logging.DEBUG)
        try:
            logger.debug("debug message")
        finally:
            close_logging(logger)

        self.assertIn("debug message", stream.getvalue())

    def test_log_file_is_recreated_for_each_generation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            log_path = Path(temporary) / "generation.log"
            log_path.write_text("OLD GENERATION\n", encoding="utf-8")
            console = Console(
                file=io.StringIO(), force_terminal=False, width=120
            )
            logger = configure_logging(
                log_path, console, level=logging.INFO
            )
            try:
                logger.info("new generation")
            finally:
                close_logging(logger)

            content = log_path.read_text(encoding="utf-8")
            self.assertNotIn("OLD GENERATION", content)
            self.assertIn("generation started", content)
            self.assertIn("new generation", content)

    def test_writer_prompt_is_logged_at_info(self) -> None:
        stream = io.StringIO()
        console = Console(file=stream, force_terminal=False, width=120)
        writer = PydanticWriter(_settings())
        writer._agent = _FakeAgent()
        logger = configure_logging(None, console, level=logging.INFO)
        try:
            asyncio.run(writer.run(_write_request("WRITER PROMPT")))
        finally:
            close_logging(logger)

        output = stream.getvalue()
        self.assertIn("Writer prompt", output)
        self.assertIn("WRITER PROMPT", output)

    def test_writer_info_log_abbreviates_research_notes(self) -> None:
        stream = io.StringIO()
        console = Console(file=stream, force_terminal=False, width=120)
        writer = PydanticWriter(_settings())
        fake_agent = _FakeAgent()
        writer._agent = fake_agent
        research = (
            "# Research notes - Article 01\n\n"
            "## Source 1 - https://example.com\n\n"
            "SECRET RESEARCH BODY"
        )
        logger = configure_logging(None, console, level=logging.INFO)
        try:
            asyncio.run(
                writer.run(
                    _write_request("WRITER PROMPT", research=research)
                )
            )
        finally:
            close_logging(logger)

        output = stream.getvalue()
        self.assertIn("Writer prompt", output)
        self.assertIn("WRITER PROMPT", output)
        self.assertIn("Research notes: 1 source(s)", output)
        self.assertIn("research-01.md", output)
        self.assertNotIn("SECRET RESEARCH BODY", output)
        self.assertIn("SECRET RESEARCH BODY", fake_agent.prompts[0])

    def test_writer_debug_log_keeps_the_full_prompt(self) -> None:
        stream = io.StringIO()
        console = Console(file=stream, force_terminal=False, width=120)
        writer = PydanticWriter(_settings())
        writer._agent = _FakeAgent()
        research = (
            "# Research notes - Article 01\n\n"
            "## Source 1 - https://example.com\n\n"
            "SECRET RESEARCH BODY"
        )
        logger = configure_logging(None, console, level=logging.DEBUG)
        try:
            asyncio.run(
                writer.run(
                    _write_request("WRITER PROMPT", research=research)
                )
            )
        finally:
            close_logging(logger)

        output = stream.getvalue()
        self.assertIn("Writer full prompt", output)
        self.assertIn("SECRET RESEARCH BODY", output)

    def test_interviewer_prompt_is_logged_at_info(self) -> None:
        stream = io.StringIO()
        console = Console(file=stream, force_terminal=False, width=120)
        interviewer = PydanticInterviewer(_settings())
        interviewer._agent = _FakeAgent()
        logger = configure_logging(None, console, level=logging.INFO)
        try:
            asyncio.run(interviewer.run(_write_request("INTERVIEWER PROMPT")))
        finally:
            close_logging(logger)

        output = stream.getvalue()
        self.assertIn("Interviewer prompt", output)
        self.assertIn("INTERVIEWER PROMPT", output)


if __name__ == "__main__":
    unittest.main()
