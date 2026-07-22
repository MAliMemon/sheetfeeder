"""Selector parsing tests, run entirely offline against saved HTML fixtures."""

from pathlib import Path

from sheetfeeder.config import load_source
from sheetfeeder.crawler import crawl_source, discover_seeds, extract_items, find_next_page
from sheetfeeder.engines.base import Engine

FIXTURES = Path(__file__).parent / "fixtures"
SOURCES_DIR = Path(__file__).parent.parent / "sources"


def read_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class FakeEngine(Engine):
    """An Engine that serves fixture files instead of hitting the network,
    so crawl_source() can be exercised end to end offline."""

    def __init__(self, source, url_to_fixture: dict[str, str]):
        super().__init__(source)
        self.url_to_fixture = url_to_fixture
        self.fetcher.respect_robots = False  # fixtures aren't real hosts

    def _fetch_raw(self, url: str) -> str:
        # Longest (most specific) suffix wins, so e.g. "travel_2/index.html"
        # is matched before the generic "index.html" entry.
        for suffix, fixture in sorted(self.url_to_fixture.items(), key=lambda kv: -len(kv[0])):
            if url.endswith(suffix):
                return read_fixture(fixture)
        raise AssertionError(f"No fixture mapped for {url}")


def test_extract_items_books():
    source = load_source("books_toscrape", SOURCES_DIR)
    html = read_fixture("books_category_page1.html")
    rows = extract_items(html, source, extra_context={"category": "Travel"})

    assert len(rows) == 2
    assert rows[0]["title"] == "A Light in the Attic"
    assert rows[0]["price"] == "£51.77"
    assert rows[0]["rating"] == "star-rating Three"
    assert rows[0]["availability"] == "In stock"
    assert rows[0]["category"] == "Travel"
    assert rows[1]["title"] == "Tipping the Velvet"


def test_extract_items_quotes_multivalue_tags():
    source = load_source("quotes_toscrape", SOURCES_DIR)
    html = read_fixture("quotes_page1.html")
    rows = extract_items(html, source)

    assert len(rows) == 2
    assert rows[0]["author"] == "Albert Einstein"
    assert rows[0]["tags"] == "change, deep-thoughts, thinking, world"
    assert "our thinking" in rows[0]["quote"]


def test_find_next_page():
    source = load_source("quotes_toscrape", SOURCES_DIR)
    html = read_fixture("quotes_page1.html")
    next_url = find_next_page(html, "https://quotes.toscrape.com/", source.pagination.next_selector)
    assert next_url == "https://quotes.toscrape.com/page/2/"

    html2 = read_fixture("quotes_page2.html")
    assert find_next_page(html2, "https://quotes.toscrape.com/page/2/", source.pagination.next_selector) is None


def test_discover_seeds_books():
    source = load_source("books_toscrape", SOURCES_DIR)
    html = read_fixture("books_home.html")
    seeds = discover_seeds(html, "https://books.toscrape.com/index.html", source)

    assert len(seeds) == 3
    urls = [s[0] for s in seeds]
    contexts = [s[1] for s in seeds]
    assert any("travel_2" in u for u in urls)
    assert {"category": "Travel"} in contexts
    assert {"category": "Mystery"} in contexts


def test_crawl_source_books_paginates_and_tags_category():
    source = load_source("books_toscrape", SOURCES_DIR)
    engine = FakeEngine(
        source,
        {
            "index.html": "books_home.html",
            "travel_2/index.html": "books_category_page1.html",
            "page-2.html": "books_category_page2.html",
            "mystery_3/index.html": "books_category_page1.html",
            "historical-fiction_4/index.html": "books_category_page1.html",
        },
    )
    rows = crawl_source(engine, source)

    travel_rows = [r for r in rows if r["category"] == "Travel"]
    # page1 (2 books) + page2 (1 book, no further next link) for the Travel seed
    assert len(travel_rows) == 3
    assert {r["title"] for r in travel_rows} == {"A Light in the Attic", "Tipping the Velvet", "Soumission"}


def test_crawl_source_quotes_paginates():
    source = load_source("quotes_toscrape", SOURCES_DIR)
    engine = FakeEngine(
        source,
        {
            "quotes.toscrape.com/": "quotes_page1.html",
            "/page/2/": "quotes_page2.html",
        },
    )
    rows = crawl_source(engine, source)
    assert len(rows) == 3
    assert "Try not to become a man of success" in rows[-1]["quote"]
