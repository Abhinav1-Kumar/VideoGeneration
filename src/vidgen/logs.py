"""Logging setup for the entry points (web server, `vg`, `vg-eval`); the library itself only logs.

Console: one timestamped line per step (HTTP request, event, agent call, generation) at `console_level`.
File (`settings.log_file`): the same at `settings.log_level`; at DEBUG it also holds the full JSON every agent and
judge receives and returns, every generation prompt and its parameters, and HTTP request bodies.
"""

from __future__ import annotations

import logging
import sys

from vidgen.config import Settings

FORMAT = "%(asctime)s.%(msecs)03d %(levelname)-7s %(name)s: %(message)s"
DATEFMT = "%Y-%m-%d %H:%M:%S"
QUIET = ("sqlalchemy", "httpx", "httpcore", "anthropic", "asyncio", "multipart", "watchfiles")


def configure_logging(settings: Settings, console_level: str = "INFO") -> None:
    root = logging.getLogger()
    if getattr(root, "_vidgen_configured", False):
        return
    formatter = logging.Formatter(FORMAT, DATEFMT)
    console = logging.StreamHandler(sys.stderr)
    console.setLevel(console_level.upper())
    console.setFormatter(formatter)
    root.addHandler(console)
    levels = [logging.getLevelName(console_level.upper())]
    if settings.log_file:
        settings.log_file.parent.mkdir(parents=True, exist_ok=True)
        file = logging.FileHandler(settings.log_file, encoding="utf-8")
        file.setLevel(settings.log_level.upper())
        file.setFormatter(formatter)
        root.addHandler(file)
        levels.append(logging.getLevelName(settings.log_level.upper()))
    root.setLevel(min(levels))
    for name in QUIET:
        logging.getLogger(name).setLevel(logging.WARNING)
    root._vidgen_configured = True  # type: ignore[attr-defined]
    if settings.log_file:
        logging.getLogger(__name__).info("logging to %s at %s", settings.log_file.resolve(), settings.log_level)
