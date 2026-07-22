"""JS-rendering engine backed by Playwright (sync API), for pages whose
content is populated client-side."""

from __future__ import annotations

from sheetfeeder.engines.base import Engine


class PlaywrightEngine(Engine):
    def __init__(self, source):
        super().__init__(source)
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:  # pragma: no cover - exercised only without the extra installed
            raise ImportError(
                "The 'playwright' engine requires the playwright package and browsers. "
                "Install with: pip install playwright && playwright install chromium"
            ) from exc

        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch(headless=True)
        self._context = self._browser.new_context(user_agent=source.user_agent)

    def _fetch_raw(self, url: str) -> str:
        page = self._context.new_page()
        try:
            page.goto(url, wait_until="networkidle", timeout=30000)
            return page.content()
        finally:
            page.close()

    def close(self) -> None:
        self._context.close()
        self._browser.close()
        self._playwright.stop()
