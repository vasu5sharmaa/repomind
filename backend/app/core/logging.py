"""Structured logging setup for RepoMind."""

import logging
import sys


def configure_logging(level: str = "INFO") -> None:
    """Configure root logging with a consistent developer-friendly format."""
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        level=numeric_level,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
        force=True,
    )
