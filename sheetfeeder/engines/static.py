"""Static-page engine: httpx for transport, BeautifulSoup for parsing."""

from __future__ import annotations

import httpx

from sheetfeeder.engines.base import Engine


class StaticEngine(Engine):
    def __init__(self, source):
        super().__init__(source)
        self._client = httpx.Client(
            headers={"User-Agent": source.user_agent},
            follow_redirects=True,
            timeout=20.0,
        )

    def _fetch_raw(self, url: str) -> str:
        resp = self._client.get(url)
        resp.raise_for_status()
        return resp.text

    def close(self) -> None:
        self._client.close()
