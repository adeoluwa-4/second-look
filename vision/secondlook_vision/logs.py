"""Logging setup for the vision worker container (#172).

Modal runs the worker with no logging configuration, so Python's last-resort handler shows
only warnings and every INFO line from ``secondlook_vision`` (such as "loaded room
references ...") was dropped. ``configure_logging`` gives the package logger one handler at
INFO. It never changes warnings, and the messages themselves stay as they are.
"""

import logging
import sys
from typing import TextIO

LOGGER_NAME = "secondlook_vision"
_FORMAT = "%(levelname)s %(asctime)s [%(name)s] %(message)s"


def configure_logging(stream: TextIO | None = None) -> logging.Logger:
    """Send ``secondlook_vision`` INFO and above to ``stream`` (stderr by default).

    Safe to call more than once: it adds a handler only if the logger has none, and it sets
    the level to INFO only if no level was set, so an explicit level is kept.
    """
    logger = logging.getLogger(LOGGER_NAME)
    if logger.level == logging.NOTSET:
        logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
        handler.setFormatter(logging.Formatter(_FORMAT))
        logger.addHandler(handler)
    return logger
