"""Shared polite-scraping mechanics: robots.txt checks, rate limiting,
and retry-with-backoff. Concrete engines (static/playwright) only need to
implement the raw page fetch."""

from __future__ import annotations

import time
import urllib.robotparser
from abc import ABC, abstractmethod
from urllib.parse import urlparse

from rich.console import Console

console = Console()


class RobotsBlocked(Exception):
    """Raised when robots.txt disallows fetching a URL."""


class PoliteFetcher:
    """Owns robots.txt checks and per-domain rate limiting.

    The pipeline runs single-threaded and sequential by design, which is
    what gives us a hard per-domain concurrency limit of 1: we never issue
    a second request to the same host before the previous one (plus its
    configured delay) has completed.
    """

    def __init__(self, respect_robots: bool = True, user_agent: str = "SheetFeederBot/1.0"):
        self.respect_robots = respect_robots
        self.user_agent = user_agent
        self._robot_parsers: dict[str, urllib.robotparser.RobotFileParser] = {}
        self._last_request_at: dict[str, float] = {}

    def _robots_for(self, url: str) -> urllib.robotparser.RobotFileParser:
        domain = urlparse(url).netloc
        if domain not in self._robot_parsers:
            rp = urllib.robotparser.RobotFileParser()
            robots_url = f"{urlparse(url).scheme}://{domain}/robots.txt"
            try:
                rp.set_url(robots_url)
                rp.read()
            except Exception:
                # If robots.txt is unreachable, fail open (treat as allow-all)
                # rather than blocking a legitimate scrape on a network hiccup.
                rp.parse([])
            self._robot_parsers[domain] = rp
        return self._robot_parsers[domain]

    def check_allowed(self, url: str) -> None:
        if not self.respect_robots:
            return
        rp = self._robots_for(url)
        if not rp.can_fetch(self.user_agent, url):
            raise RobotsBlocked(f"robots.txt disallows fetching {url} for UA '{self.user_agent}'")

    def throttle(self, url: str, delay: float) -> None:
        domain = urlparse(url).netloc
        last = self._last_request_at.get(domain)
        if last is not None:
            elapsed = time.monotonic() - last
            remaining = delay - elapsed
            if remaining > 0:
                time.sleep(remaining)
        self._last_request_at[domain] = time.monotonic()


class Engine(ABC):
    """Base class for page-fetching engines (static / playwright)."""

    def __init__(self, source):
        self.source = source
        self.fetcher = PoliteFetcher(
            respect_robots=source.respect_robots, user_agent=source.user_agent
        )

    @abstractmethod
    def _fetch_raw(self, url: str) -> str:
        """Fetch a URL and return its rendered HTML. Raises on failure."""

    def fetch(self, url: str) -> str:
        self.fetcher.check_allowed(url)
        self.fetcher.throttle(url, self.source.rate_limit_delay)

        attempt = 0
        last_exc: Exception | None = None
        while attempt < self.source.max_retries:
            try:
                return self._fetch_raw(url)
            except Exception as exc:  # noqa: BLE001 - broad by design, retried below
                last_exc = exc
                attempt += 1
                if attempt >= self.source.max_retries:
                    break
                backoff = self.source.backoff_factor**attempt
                console.log(
                    f"[yellow]Fetch failed ({exc}) for {url}, "
                    f"retrying in {backoff:.1f}s (attempt {attempt}/{self.source.max_retries})[/yellow]"
                )
                time.sleep(backoff)
        raise RuntimeError(f"Failed to fetch {url} after {self.source.max_retries} attempts") from last_exc

    def close(self) -> None:
        """Override to release engine resources (browser, http client)."""
