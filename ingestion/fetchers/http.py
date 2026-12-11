"""The only way fetchers touch the network: a polite, rule-following HTTP client.

Every portal fetcher goes through this, so the rules live in one place:
- identify honestly (User-Agent with a contact URL), never pose as a browser
- obey robots.txt (RFC 9309 semantics)
- at most one request per `min_interval` seconds per host
- retry only transient failures (429/5xx/network), with backoff
- stop hard on 401/403 or a CAPTCHA: we never try to get past access controls
"""

import asyncio
import logging
import re
import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

log = logging.getLogger(__name__)


class FetchError(RuntimeError):
    pass


class AccessDeniedError(FetchError):
    """Login, CAPTCHA, robots.txt disallow or 401/403. Never retried or worked around."""


_CAPTCHA = re.compile(r"g-recaptcha|h-captcha|hcaptcha|<input[^>]+captcha", re.IGNORECASE)
_RETRY_STATUS = {429, 500, 502, 503, 504}


class PoliteHttpClient:
    def __init__(
        self,
        user_agent: str,
        min_interval_s: float = 2.0,
        max_retries: int = 3,
        backoff_s: float = 2.0,
        transport: httpx.AsyncBaseTransport | None = None,  # tests: httpx.MockTransport
    ) -> None:
        self._client = httpx.AsyncClient(
            headers={"User-Agent": user_agent},
            timeout=httpx.Timeout(30.0),
            follow_redirects=True,
            transport=transport,
        )
        self._ua = user_agent
        self._min_interval = min_interval_s
        self._max_retries = max_retries
        self._backoff = backoff_s
        # Per origin: parsed rules, or True/False for "allow all" / "disallow all".
        self._robots: dict[str, RobotFileParser | bool] = {}
        self._last_request: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def __aenter__(self) -> "PoliteHttpClient":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._client.aclose()

    async def get(self, url: str, **kwargs: object) -> httpx.Response:
        return await self.request("GET", url, **kwargs)

    async def post(self, url: str, **kwargs: object) -> httpx.Response:
        return await self.request("POST", url, **kwargs)

    async def request(self, method: str, url: str, **kwargs: object) -> httpx.Response:
        if not await self._allowed(url):
            raise AccessDeniedError(f"robots.txt disallows {url}")
        for attempt in range(self._max_retries + 1):
            await self._wait_turn(url)
            try:
                resp = await self._client.request(method, url, **kwargs)  # type: ignore[arg-type]
            except httpx.TransportError as exc:
                if attempt == self._max_retries:
                    raise FetchError(f"{method} {url}: {exc!r}") from exc
                await asyncio.sleep(self._backoff * 2**attempt)
                continue

            if resp.status_code in (401, 403):
                raise AccessDeniedError(f"{method} {url} -> {resp.status_code}")
            if resp.status_code in _RETRY_STATUS and attempt < self._max_retries:
                retry_after = resp.headers.get("Retry-After", "")
                delay = float(retry_after) if retry_after.isdigit() else self._backoff * 2**attempt
                log.warning("retrying %s %s after %s (%.0fs)", method, url, resp.status_code, delay)
                await asyncio.sleep(delay)
                continue
            if resp.status_code >= 400:
                raise FetchError(f"{method} {url} -> {resp.status_code}")
            if "html" in resp.headers.get("content-type", "") and _CAPTCHA.search(resp.text):
                raise AccessDeniedError(f"{url} returned a CAPTCHA page")
            return resp
        raise FetchError(f"{method} {url}: retries exhausted")  # pragma: no cover

    async def _wait_turn(self, url: str) -> None:
        host = urlsplit(url).netloc
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            wait = self._last_request.get(host, 0.0) + self._min_interval - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_request[host] = time.monotonic()

    async def _allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            self._robots[origin] = await self._load_robots(origin, url)
        rules = self._robots[origin]
        return rules if isinstance(rules, bool) else rules.can_fetch(self._ua, url)

    async def _load_robots(self, origin: str, url: str) -> RobotFileParser | bool:
        try:
            await self._wait_turn(url)
            resp = await self._client.get(f"{origin}/robots.txt")
        except httpx.TransportError:
            return False  # can't check the rules -> don't crawl
        # RFC 9309: 4xx = no rules (allow all); 5xx = treat as full disallow.
        if resp.status_code >= 500:
            return False
        if resp.status_code >= 400:
            return True
        parser = RobotFileParser()
        parser.parse(resp.text.splitlines())
        return parser
