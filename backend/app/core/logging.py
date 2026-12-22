"""Logging configuration."""

from __future__ import annotations

import logging


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=level.upper(),
        format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
    )
    # Third-party libraries are noisy at INFO.
    for noisy in ("httpx", "httpx2", "pymongo", "ultralytics", "ppocr", "PIL"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
