from __future__ import annotations

import io
import logging
import unittest

from rich.console import Console

from aem.logging_setup import close_logging, configure_logging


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


if __name__ == "__main__":
    unittest.main()
