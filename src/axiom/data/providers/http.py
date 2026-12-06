"""Polite HTTP fetching: timeouts, bounded retries with backoff, per-host rate limiting.

No credentials are ever sent by this module. The HTTP library's own default User-Agent
(``python-requests/<version>``) is sent: it truthfully identifies the client and carries no
personal data. (Some providers time out or refuse custom User-Agent strings.)
Responses that look like bot-verification/JavaScript challenges are rejected rather than
circumvented (reference/AXIOM_ORIGINAL.md §5: never evade provider controls).
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from urllib.parse import urlparse

import requests

USER_AGENT = requests.utils.default_user_agent()


class FetchError(RuntimeError):
    pass


class ProviderControlError(FetchError):
    """Provider served an access control (captcha / JS challenge). Do not circumvent."""


@dataclass(frozen=True)
class FetchResult:
    url: str
    status: int
    content: bytes
    content_type: str | None
    last_modified: str | None
    etag: str | None


class _RateLimiter:
    def __init__(self, min_interval_s: float) -> None:
        self.min_interval_s = min_interval_s
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def wait(self, host: str) -> None:
        with self._lock:
            now = time.monotonic()
            last = self._last.get(host, 0.0)
            delay = self.min_interval_s - (now - last)
            if delay > 0:
                time.sleep(delay)
            self._last[host] = time.monotonic()


_LIMITER = _RateLimiter(min_interval_s=1.0)

_CHALLENGE_MARKERS = (
    b"requires JavaScript to verify your browser",
    b"cf-challenge",
    b"captcha",
)


def fetch(
    url: str,
    *,
    timeout_s: float = 60.0,
    max_retries: int = 3,
    backoff_s: float = 2.0,
    expect_binary: bool = False,
    session: requests.Session | None = None,
) -> FetchResult:
    host = urlparse(url).netloc
    sess = session or requests.Session()
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        _LIMITER.wait(host)
        try:
            resp = sess.get(url, timeout=timeout_s, headers={"User-Agent": USER_AGENT})
        except requests.RequestException as exc:  # network error: retry
            last_exc = exc
        else:
            if resp.status_code == 200:
                body = resp.content
                head = body[:4096].lower()
                if not expect_binary and any(m.lower() in head for m in _CHALLENGE_MARKERS):
                    raise ProviderControlError(
                        f"{host} served a bot-verification challenge; refusing to circumvent"
                    )
                return FetchResult(
                    url=url,
                    status=resp.status_code,
                    content=body,
                    content_type=resp.headers.get("Content-Type"),
                    last_modified=resp.headers.get("Last-Modified"),
                    etag=resp.headers.get("ETag"),
                )
            if resp.status_code in (401, 403, 404, 410):
                raise FetchError(f"HTTP {resp.status_code} for {url} (not retried)")
            last_exc = FetchError(f"HTTP {resp.status_code} for {url}")
        if attempt < max_retries:
            time.sleep(backoff_s * (2**attempt))
    raise FetchError(f"failed after {max_retries + 1} attempts: {url}: {last_exc}")
