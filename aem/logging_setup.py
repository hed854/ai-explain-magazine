"""Logging setup: Rich console output plus a per-issue log file."""

from __future__ import annotations

import logging
from pathlib import Path

from rich.console import Console
from rich.logging import RichHandler

from .db import utc_now

LOGGER_NAME = "aem"


def configure_logging(
    log_path: Path | None,
    console: Console,
    console_level: int = logging.INFO,
) -> logging.Logger:
    """Configure the ``aem`` logger, replacing any previous handlers."""
    logger = logging.getLogger(LOGGER_NAME)
    close_logging(logger)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    console_handler = RichHandler(
        console=console,
        show_time=True,
        show_path=False,
        show_level=True,
        markup=False,
        rich_tracebacks=True,
    )
    console_handler.setLevel(console_level)
    logger.addHandler(console_handler)

    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(f"\n===== generation started {utc_now()} =====\n")
        file_handler = logging.FileHandler(log_path, encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)-8s %(name)s: %(message)s"
            )
        )
        logger.addHandler(file_handler)

    return logger


def close_logging(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
