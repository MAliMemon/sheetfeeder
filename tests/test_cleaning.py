"""Cleaning-layer tests: type coercion, normalization, validation, dedupe."""

from pathlib import Path

from sheetfeeder.cleaning import clean_and_validate, natural_key_hash, normalize_text, parse_price
from sheetfeeder.config import load_source

SOURCES_DIR = Path(__file__).parent.parent / "sources"


def test_parse_price():
    assert parse_price("£51.77") == 51.77
    assert parse_price("$1,234.50") == 1234.50
    assert parse_price(None) is None
    assert parse_price("not a price") is None


def test_normalize_text_collapses_whitespace_and_unicode():
    assert normalize_text("  A   Light in the\nAttic  ") == "A Light in the Attic"
    assert normalize_text(None) is None
    assert normalize_text(42) == 42


def test_natural_key_hash_is_case_and_whitespace_insensitive():
    h1 = natural_key_hash({"title": " Foo Bar "}, ["title"])
    h2 = natural_key_hash({"title": "foo bar"}, ["title"])
    assert h1 == h2


def test_clean_and_validate_books_types_and_rating_map():
    source = load_source("books_toscrape", SOURCES_DIR)
    raw_rows = [
        {
            "title": "  A Light in the Attic ",
            "price": "£51.77",
            "rating": "star-rating Three",
            "availability": " In stock ",
            "category": "Travel",
        },
        {
            # Missing required price -> should be rejected.
            "title": "No Price Book",
            "price": None,
            "rating": "star-rating One",
            "availability": "In stock",
            "category": "Travel",
        },
    ]
    result = clean_and_validate(raw_rows, source)

    assert len(result.valid_df) == 1
    row = result.valid_df.iloc[0]
    assert row["title"] == "A Light in the Attic"
    assert row["price"] == 51.77
    assert row["rating"] == 3

    assert len(result.rejected_df) == 1
    assert "price" in result.rejected_df.iloc[0]["_reject_reason"]


def test_clean_and_validate_dedupes_within_batch():
    source = load_source("quotes_toscrape", SOURCES_DIR)
    raw_rows = [
        {"quote": "Same quote", "author": "Author A", "tags": "a, b"},
        {"quote": "Same quote", "author": "Author A", "tags": "a, b"},
        {"quote": "Different quote", "author": "Author B", "tags": "c"},
    ]
    result = clean_and_validate(raw_rows, source)

    assert len(result.valid_df) == 2
    assert result.duplicates_in_batch == 1


def test_clean_and_validate_null_handling():
    source = load_source("quotes_toscrape", SOURCES_DIR)
    raw_rows = [{"quote": "Has empty tags", "author": "Someone", "tags": "   "}]
    result = clean_and_validate(raw_rows, source)

    assert len(result.valid_df) == 1
    assert result.valid_df.iloc[0]["tags"] is None
