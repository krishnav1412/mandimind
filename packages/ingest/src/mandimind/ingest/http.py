"""A polite HTTP client: identifies itself, spaces requests per host, retries, honours robots.txt.

Each source declares how often it may be called (``min_interval_s``). Documented APIs that are
meant to be called by programs (data.gov.in, Open-Meteo, GDELT) are used under their published
terms. Pages that are not an API (notification listings, PDFs, news articles) are fetched only if
the host's robots.txt allows our user agent; see ADR 0011.
"""

from __future__ import annotations

import asyncio
import time
import urllib.robotparser
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from mandimind.common.logging import get_logger

log = get_logger(__name__)

RETRY_STATUS = frozenset({429, 500, 502, 503, 504})


class FetchError(RuntimeError):
    """A request failed after retries, or was not allowed."""


class RobotsDisallowedError(FetchError):
    """robots.txt does not allow this URL for our user agent."""


@dataclass(frozen=True, slots=True)
class HostPolicy:
    min_interval_s: float = 1.0
    respect_robots: bool = True


class PoliteClient:
    """Async client shared by all connectors in one run."""

    def __init__(
        self,
        user_agent: str,
        *,
        policies: dict[str, HostPolicy] | None = None,
        default_policy: HostPolicy | None = None,
        timeout_s: float = 60.0,
        max_retries: int = 4,
        backoff_s: float = 2.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.user_agent = user_agent
        self._policies = policies or {}
        self._default = default_policy or HostPolicy()
        self._max_retries = max_retries
        self._backoff_s = backoff_s
        self._last_call: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._client = httpx.AsyncClient(
            headers={"User-Agent": user_agent},
            timeout=timeout_s,
            follow_redirects=True,
            transport=transport,
        )

    async def __aenter__(self) -> PoliteClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    def policy(self, host: str) -> HostPolicy:
        return self._policies.get(host, self._default)

    async def _wait_turn(self, host: str) -> None:
        interval = self.policy(host).min_interval_s
        last = self._last_call.get(host)
        if last is not None:
            delay = interval - (time.monotonic() - last)
            if delay > 0:
                await asyncio.sleep(delay)
        self._last_call[host] = time.monotonic()

    async def _robots_allows(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            try:
                resp: httpx.Response | None = await self._client.get(f"{origin}/robots.txt")
            except httpx.HTTPError:
                resp = None
            parser: urllib.robotparser.RobotFileParser | None = None
            if resp is not None and resp.status_code < 500:  # unreachable: disallowed, never guess
                parser = urllib.robotparser.RobotFileParser()
                # No robots.txt (4xx) means everything is allowed (RFC 9309 section 2.3.1.3).
                parser.parse([] if resp.status_code >= 400 else resp.text.splitlines())
            self._robots[origin] = parser
        rp = self._robots[origin]
        return rp is not None and rp.can_fetch(self.user_agent, url)

    async def get(self, url: str, *, params: dict[str, str] | None = None) -> httpx.Response:
        host = urlsplit(url).netloc
        if self.policy(host).respect_robots and not await self._robots_allows(url):
            raise RobotsDisallowedError(f"robots.txt disallows {url}")
        lock = self._locks.setdefault(host, asyncio.Lock())
        attempt = 0
        while True:
            async with lock:
                await self._wait_turn(host)
                try:
                    resp = await self._client.get(url, params=params)
                except httpx.TransportError as exc:
                    error, retry_after = type(exc).__name__, ""
                else:
                    if resp.status_code not in RETRY_STATUS:
                        if resp.status_code >= 400:
                            raise FetchError(f"{url}: HTTP {resp.status_code}")
                        return resp
                    error, retry_after = (
                        f"HTTP {resp.status_code}",
                        resp.headers.get("retry-after", ""),
                    )
            attempt += 1
            if attempt > self._max_retries:
                raise FetchError(f"{url}: {error} after {self._max_retries} retries")
            wait = self._backoff_s * 2 ** (attempt - 1)
            if retry_after.isdigit():
                wait = max(wait, float(retry_after))
            log.warning("http.retry", host=host, error=error, attempt=attempt, wait_s=wait)
            await asyncio.sleep(wait)
