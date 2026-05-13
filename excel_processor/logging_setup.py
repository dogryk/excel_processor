"""Named logger 'excel_processor' with stdout + rotating file handlers.

Format mirrors Stage 1 so logs from both stages read the same.
"""

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

_LOGGER_NAME = "excel_processor"
_FORMAT = "%(asctime)s %(levelname)s %(message)s"
_DATEFMT = "%Y-%m-%d %H:%M:%S"

_configured = False


def configure_logging(level: str = "INFO", log_file: Path | str | None = None) -> logging.Logger:
    """Idempotent: subsequent calls re-apply level only, no duplicate handlers."""
    global _configured
    logger = logging.getLogger(_LOGGER_NAME)
    logger.setLevel(level)

    if _configured:
        return logger

    fmt = logging.Formatter(fmt=_FORMAT, datefmt=_DATEFMT)

    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(fmt)
    logger.addHandler(stream)

    if log_file:
        path = Path(log_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        file_h = RotatingFileHandler(path, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
        file_h.setFormatter(fmt)
        logger.addHandler(file_h)

    logger.propagate = False
    _configured = True
    return logger


def get_logger() -> logging.Logger:
    return logging.getLogger(_LOGGER_NAME)
