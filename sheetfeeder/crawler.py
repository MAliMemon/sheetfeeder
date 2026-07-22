"""Turns a SourceConfig + Engine into a list of raw scraped row dicts.

Parsing logic (selector application, link discovery, pagination) lives here
and is engine-agnostic: it operates on HTML strings regardless of whether
they came from httpx or a rendered Playwright page, which is what lets
`test_selectors.py` exercise it against static fixture files.
"""

from __future__ import annotations

from urllib.parse import urljoin

from bs4 import BeautifulSoup
from rich.console import Console

from sheetfeeder.config import FieldSpec, SourceConfig
from sheetfeeder.engines.base import Engine

console = Console()


def _attr_value(node, attr: str) -> str | None:
    value = node.get(attr)
    # BeautifulSoup returns multi-valued attrs (e.g. class) as a list.
    if isinstance(value, list):
        return " ".join(value)
    return value


def _extract_value(el, spec: FieldSpec) -> str | None:
    node = el.select_one(spec.selector)
    if node is None:
        return None
    if spec.value_from == "attr":
        return _attr_value(node, spec.attr)
    return node.get_text(strip=True)


def _extract_multi_value(el, spec: FieldSpec) -> str | None:
    nodes = el.select(spec.selector)
    if not nodes:
        return None
    if spec.value_from == "attr":
        values = [_attr_value(n, spec.attr) for n in nodes]
        values = [v for v in values if v]
    else:
        values = [n.get_text(strip=True) for n in nodes]
    return spec.join_with.join(v for v in values if v)


def extract_items(html: str, source: SourceConfig, extra_context: dict | None = None) -> list[dict]:
    """Parse one page of HTML into a list of raw row dicts."""
    soup = BeautifulSoup(html, "html.parser")
    rows = []
    for el in soup.select(source.item_selector):
        row: dict = dict(extra_context or {})
        for field_name, spec in source.fields.items():
            if spec.multiple:
                row[field_name] = _extract_multi_value(el, spec)
            else:
                row[field_name] = _extract_value(el, spec)
        rows.append(row)
    return rows


def find_next_page(html: str, base_url: str, next_selector: str | None) -> str | None:
    if not next_selector:
        return None
    soup = BeautifulSoup(html, "html.parser")
    node = soup.select_one(next_selector)
    if node is None or not node.get("href"):
        return None
    return urljoin(base_url, node["href"])


def discover_seeds(html: str, base_url: str, source: SourceConfig) -> list[tuple[str, dict]]:
    """Return [(seed_url, extra_context), ...] using the link_discovery
    config, or just the configured start_urls with no extra context."""
    if not source.link_discovery:
        return [(url, {}) for url in source.start_urls]

    ld = source.link_discovery
    soup = BeautifulSoup(html, "html.parser")
    seeds = []
    for node in soup.select(ld.selector):
        href = node.get("href")
        if not href:
            continue
        value = node.get(ld.attr) if ld.value_from == "attr" else node.get_text(strip=True)
        if not value:
            continue
        seeds.append((urljoin(base_url, href), {ld.field: value}))
    return seeds


def crawl_source(engine: Engine, source: SourceConfig) -> list[dict]:
    """Run a full crawl for a source: discover seeds, paginate each,
    extract items, respecting the configured page cap."""
    all_rows: list[dict] = []

    discovery_html = None
    if source.link_discovery:
        discovery_html = engine.fetch(source.start_urls[0])
        seeds = discover_seeds(discovery_html, source.start_urls[0], source)
    else:
        seeds = [(url, {}) for url in source.start_urls]

    for seed_url, context in seeds:
        url = seed_url
        pages_visited = 0
        while url and pages_visited < source.pagination.max_pages:
            html = engine.fetch(url)
            rows = extract_items(html, source, extra_context=context)
            all_rows.extend(rows)
            console.log(f"[cyan]{source.name}[/cyan]: {len(rows)} items from {url}")
            pages_visited += 1
            url = find_next_page(html, url, source.pagination.next_selector)

    return all_rows
