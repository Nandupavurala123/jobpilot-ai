"""utils/logger.py - structured logging with a daily rotating log file.

- Console: coloured via `colorlog` when installed, plain otherwise.
- File:    logs/agent.log, rotated at midnight, 30 days kept
           (old files become agent.log.YYYY-MM-DD).
"""
import logging
import sys
from logging.handlers import TimedRotatingFileHandler

import config

_FMT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_configured = False


def _setup() -> None:
    global _configured
    if _configured:
        return
    root = logging.getLogger("job_agent")
    root.setLevel(logging.INFO)
    root.propagate = False

    file_handler = TimedRotatingFileHandler(
        config.LOG_DIR / "agent.log", when="midnight", backupCount=30, encoding="utf-8"
    )
    file_handler.suffix = "%Y-%m-%d"
    file_handler.setFormatter(logging.Formatter(_FMT))
    root.addHandler(file_handler)

    console = logging.StreamHandler(sys.stdout)
    try:  # optional dependency
        import colorlog

        console.setFormatter(colorlog.ColoredFormatter("%(log_color)s" + _FMT))
    except ImportError:
        console.setFormatter(logging.Formatter(_FMT))
    root.addHandler(console)
    _configured = True


def get_logger(name: str) -> logging.Logger:
    _setup()
    return logging.getLogger(f"job_agent.{name}")
