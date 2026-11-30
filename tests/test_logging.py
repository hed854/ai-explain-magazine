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
from aem.logging_setup import close_logging, configure_logging


class _FakeAgent:
    async def run(self, prompt: str) -> SimpleNamespace:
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
        writer = object.__new__(PydanticWriter)
        writer._agent = _FakeAgent()
        logger = configure_logging(None, console, level=logging.INFO)
        try:
            asyncio.run(writer.write("WRITER PROMPT"))
        finally:
            close_logging(logger)

        output = stream.getvalue()
        self.assertIn("Writer prompt", output)
        self.assertIn("WRITER PROMPT", output)

    def test_interviewer_prompt_is_logged_at_info(self) -> None:
        stream = io.StringIO()
        console = Console(file=stream, force_terminal=False, width=120)
        interviewer = object.__new__(PydanticInterviewer)
        interviewer._agent = _FakeAgent()
        logger = configure_logging(None, console, level=logging.INFO)
        try:
            asyncio.run(interviewer.write("INTERVIEWER PROMPT"))
        finally:
            close_logging(logger)

        output = stream.getvalue()
        self.assertIn("Interviewer prompt", output)
        self.assertIn("INTERVIEWER PROMPT", output)


if __name__ == "__main__":
    unittest.main()
