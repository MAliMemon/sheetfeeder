"""pandas-based cleaning: type coercion, normalization, validation and
dedupe-against-history for raw scraped rows."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field

import pandas as pd
from pydantic import ValidationError

from sheetfeeder.config import SourceConfig
from sheetfeeder.models import build_row_model

_PRICE_RE = re.compile(r"[-+]?\d[\d,]*\.?\d*")


def normalize_text(value) -> object:
    if not isinstance(value, str):
        return value
    normalized = unicodedata.normalize("NFKC", value)
    return re.sub(r"\s+", " ", normalized).strip()


def parse_price(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = _PRICE_RE.search(str(value))
    if not match:
        return None
    return float(match.group(0).replace(",", ""))


def natural_key_hash(row: dict, natural_key: list[str]) -> str:
    parts = [str(row.get(k, "")).strip().lower() for k in natural_key]
    return hashlib.sha256("||".join(parts).encode("utf-8")).hexdigest()


@dataclass
class CleanResult:
    valid_df: pd.DataFrame
    rejected_df: pd.DataFrame
    duplicates_in_batch: int = 0
    stats: dict = field(default_factory=dict)


def clean_and_validate(raw_rows: list[dict], source: SourceConfig) -> CleanResult:
    """Apply whitespace/unicode normalization, type coercion, per-source
    pydantic validation, and in-batch dedupe. Does NOT touch SQLite/Sheets
    state; that's the caller's job (state.py / sheets.py)."""

    row_model = build_row_model(source)

    if not raw_rows:
        empty = pd.DataFrame()
        return CleanResult(valid_df=empty, rejected_df=empty, stats={"scraped": 0})

    df = pd.DataFrame(raw_rows)

    # Whitespace / unicode normalization on every string cell.
    for col in df.columns:
        df[col] = df[col].map(normalize_text)

    # Configured price fields -> float.
    for col in source.cleaning.price_fields:
        if col in df.columns:
            df[col] = df[col].map(parse_price)

    # Configured rating map (e.g. "Three" -> 3) applied before generic type coercion.
    if source.cleaning.rating_field and source.cleaning.rating_map:
        col = source.cleaning.rating_field
        if col in df.columns:
            df[col] = df[col].map(lambda v: _extract_rating(v, source.cleaning.rating_map))

    # Extra whitespace strip pass for fields explicitly listed (covers
    # values reconstructed from attrs, e.g. class="star-rating Three").
    for col in source.cleaning.strip_fields:
        if col in df.columns:
            df[col] = df[col].map(normalize_text)

    # Null handling: turn empty strings and NaN into real None so downstream
    # validation and Sheets output don't see stray "" or float('nan'). The
    # astype(object) cast matters: on a float64 column, .where(..., None)
    # silently re-casts None back to NaN unless the column is object dtype.
    df = df.replace(r"^\s*$", None, regex=True)
    df = df.astype(object).where(pd.notnull(df), None)

    valid_records: list[dict] = []
    rejected_records: list[dict] = []
    seen_hashes: set[str] = set()
    duplicates_in_batch = 0

    for record in df.to_dict(orient="records"):
        key_hash = natural_key_hash(record, source.natural_key)
        if key_hash in seen_hashes:
            duplicates_in_batch += 1
            continue
        try:
            validated = row_model(**record)
            clean_record = validated.model_dump()
            clean_record["_key_hash"] = key_hash
            valid_records.append(clean_record)
            seen_hashes.add(key_hash)
        except ValidationError as exc:
            rejected_records.append({**record, "_reject_reason": _format_error(exc)})

    valid_df = pd.DataFrame(valid_records)
    rejected_df = pd.DataFrame(rejected_records)

    stats = {
        "scraped": len(raw_rows),
        "valid": len(valid_df),
        "rejected": len(rejected_df),
        "duplicates_in_batch": duplicates_in_batch,
    }
    return CleanResult(
        valid_df=valid_df, rejected_df=rejected_df, duplicates_in_batch=duplicates_in_batch, stats=stats
    )


def _extract_rating(value, rating_map: dict[str, int]):
    if value is None:
        return None
    text = str(value)
    for word, num in rating_map.items():
        if word in text.split():
            return num
    return None


def _format_error(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"])
        parts.append(f"{loc}: {err['msg']}")
    return "; ".join(parts)
