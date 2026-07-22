"""Config-loading tests for the demo source YAML files."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from sheetfeeder.config import SourceConfig, load_all_sources

SOURCES_DIR = Path(__file__).parent.parent / "sources"


def test_all_demo_sources_load():
    configs = load_all_sources(SOURCES_DIR)
    assert set(configs) == {"books_toscrape", "quotes_toscrape", "quotes_toscrape_js"}


def test_books_source_uses_static_engine_and_link_discovery():
    configs = load_all_sources(SOURCES_DIR)
    books = configs["books_toscrape"]
    assert books.engine == "static"
    assert books.link_discovery is not None
    assert books.link_discovery.field == "category"


def test_quotes_js_source_uses_playwright_engine():
    configs = load_all_sources(SOURCES_DIR)
    quotes_js = configs["quotes_toscrape_js"]
    assert quotes_js.engine == "playwright"
    assert quotes_js.sheet_tab == "QuotesJS"


def test_missing_natural_key_is_rejected():
    with pytest.raises(ValidationError):
        SourceConfig.model_validate(
            {
                "name": "bad_source",
                "engine": "static",
                "start_urls": ["https://example.com"],
                "item_selector": ".item",
                "fields": {"title": {"selector": "h1"}},
                "natural_key": [],
                "sheet_tab": "Bad",
            }
        )


def test_attr_field_without_attr_name_is_rejected():
    with pytest.raises(ValidationError):
        SourceConfig.model_validate(
            {
                "name": "bad_source",
                "engine": "static",
                "start_urls": ["https://example.com"],
                "item_selector": ".item",
                "fields": {"title": {"selector": "h1", "value_from": "attr"}},
                "natural_key": ["title"],
                "sheet_tab": "Bad",
            }
        )
