"""Cache headers and redacted logs for the Foldmark API.

Cache rules (browsers and CloudFront follow them; see docs/CLOUD.md):

- ``/v1/...``: ``no-store``. Private portfolio responses never enter a shared or browser cache.
- ``/_expo/static/...`` with status 200: content-hashed web bundles, cacheable for a year.
- anything else the web build serves (``/``, ``index.html``, ``favicon.ico``, errors): ``no-cache``,
  so a new deployment is seen at the next load.

Logs: the access log records the method, the path (never the query string), the status and the
duration. Request and response bodies are never logged. A formatter redacts e-mail addresses,
bearer tokens and ``code``, ``ticket``, ``token``, ``secret``, ``password`` and API key values
from every ``foldmark`` log line, including exception text.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import TextIO

PRIVATE = "no-store"
IMMUTABLE = "public, max-age=31536000, immutable"
REVALIDATE = "no-cache"

ACCESS_FIELDS = ("method", "path", "status", "ms")

_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer [redacted]"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[email]"),
    (
        re.compile(
            r"(?i)\b(code|ticket|token|secret|password|api[_-]?key)"
            r"([\"']?\s*[=:]\s*[\"']?)[^\s&\"',;}]+"
        ),
        r"\1\2[redacted]",
    ),
)


def cache_control(path: str, status: int) -> str:
    """The Cache-Control value for a response to ``path``."""
    if path == "/v1" or path.startswith("/v1/"):
        return PRIVATE
    if path.startswith("/_expo/static/") and status == 200:
        return IMMUTABLE
    return REVALIDATE


def redact(text: str) -> str:
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


class RedactingFormatter(logging.Formatter):
    """Plain text or one JSON object per line; every string that leaves is redacted."""

    def __init__(self, json_lines: bool = False) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s %(message)s")
        self.json_lines = json_lines

    def format(self, record: logging.LogRecord) -> str:
        if not self.json_lines:
            return redact(super().format(record))
        out: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": redact(record.getMessage()),
        }
        for field in ACCESS_FIELDS:
            if field in record.__dict__:
                value = record.__dict__[field]
                out[field] = redact(value) if isinstance(value, str) else value
        if record.exc_info:
            out["exception"] = redact(self.formatException(record.exc_info))
        return json.dumps(out, separators=(",", ":"), ensure_ascii=False)


def configure(json_lines: bool = False, stream: TextIO | None = None) -> logging.Logger:
    """Send every ``foldmark.*`` logger to one redacting handler (stdout by default)."""
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(RedactingFormatter(json_lines))
    root = logging.getLogger("foldmark")
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    root.propagate = False
    return root
