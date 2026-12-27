"""Log output for ``kernvix run``. Importing the SDK never configures logging."""

from __future__ import annotations

import json
import logging
import sys

from kernvix.errors import _printable

# The only record attributes written out: identifiers and numbers, never payloads or answers.
_FIELDS = (
    "run_id",
    "app",
    "app_version",
    "outcome",
    "error_type",
    "latency_ms",
    "models",
    "provider",
    "http_status",
    "usage",
    "input_tokens",
    "output_tokens",
    "cost_usd",
)


def _fields(record: logging.LogRecord) -> dict[str, object]:
    values = {name: getattr(record, name, None) for name in _FIELDS}
    return {name: value for name, value in values.items() if value is not None}


class _Text(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        parts = [f"{name}={value}" for name, value in _fields(record).items()]
        return _printable(" ".join([record.levelname, record.getMessage(), *parts]))


class _Json(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": self.formatTime(record),
            "level": record.levelname.lower(),
            "message": record.getMessage(),
            **_fields(record),
        }
        return json.dumps(entry, allow_nan=False)


def configure(level: str, style: str) -> None:
    """Send SDK records to stderr, unless the application has already set logging up."""
    logger = logging.getLogger("kernvix")
    ours = [h for h in logger.handlers if not isinstance(h, logging.NullHandler)]
    if ours or logging.getLogger().handlers:
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(_Json() if style == "json" else _Text())
    logger.addHandler(handler)
    logger.setLevel(level.upper())
