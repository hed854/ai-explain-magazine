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


def _write_request(prompt: str) -> WriteRequest:
    return WriteRequest(
        task=ArticleTask(
            position=1,
            topic="Topic",
            keywords=("alpha",),
            author_name="it-teacher",
            format_name="terminology",
            prompt=prompt,
        )
    )


class _FakeAgent:
    async def run(self, prompt: str) -> SimpleNamespace:
        return SimpleNamespace(
            output=(
                "## Interview of a Topic Expert\n\n"
                "Dr. Maya Chen is a researcher.\n\n"
                "**Journalist:** Q?\n\n"
                "**Dr. Maya Chen:** A."
            )
        )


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
