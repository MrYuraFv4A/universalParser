from __future__ import annotations

import logging
import os


def configure_logging(level: str | None = None) -> None:
    level_name = level or os.environ.get("UNIVERSAL_PARSER_LOG", "WARNING")
    logging.basicConfig(
        level=getattr(logging, level_name.upper(), logging.WARNING),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
