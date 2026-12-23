"""Tiny stdlib HTTP layer with retries. No third-party dependencies."""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

log = logging.getLogger(__name__)

# Browser-like UA: Google News serves different (or no) markup to obvious bots.
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
RETRY_STATUSES = {429, 500, 502, 503, 504}


class HttpError(Exception):
    def __init__(self, status: int, body: str, url: str):
        super().__init__(f"HTTP {status} from {url.split('?')[0]}: {body[:300]}")
        self.status = status
        self.body = body


@dataclass
class Response:
    status: int
    body: bytes
    url: str

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def json(self):
        return json.loads(self.body)


def request(url: str, *, method: str = "GET", data: bytes | str | None = None,
            headers: dict | None = None, timeout: float = 20) -> Response:
    h = {"User-Agent": USER_AGENT, "Accept-Language": "en"}
    h.update(headers or {})
    if isinstance(data, str):
        data = data.encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return Response(r.status, r.read(), r.geturl())
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        raise HttpError(e.code, body, url) from None


def request_with_retries(url: str, *, attempts: int = 3, base_delay: float = 2.0, **kw) -> Response:
    """Retry on network errors and 429/5xx with exponential backoff. Other 4xx fail fast."""
    last: Exception | None = None
    for i in range(attempts):
        try:
            return request(url, **kw)
        except HttpError as e:
            if e.status not in RETRY_STATUSES:
                raise
            last = e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = e
        if i < attempts - 1:
            delay = base_delay * (2 ** i)
            log.warning("request failed (%s); retrying in %.0fs", last, delay)
            time.sleep(delay)
    assert last is not None
    raise last


def post_json(url: str, payload: dict, *, headers: dict | None = None,
              timeout: float = 60, attempts: int = 3) -> Response:
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    return request_with_retries(url, method="POST", data=json.dumps(payload),
                                headers=h, timeout=timeout, attempts=attempts)
