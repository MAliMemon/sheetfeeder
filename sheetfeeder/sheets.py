"""Upsert output into Google Sheets, or fall back to CSV files in out/
when no service-account credentials are configured."""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from rich.console import Console

console = Console()

OUT_DIR = Path(__file__).resolve().parent.parent / "out"
META_COLUMNS = [
    "source",
    "sheet_tab",
    "last_run_at",
    "rows_scraped",
    "rows_added",
    "rows_updated",
    "rows_rejected",
    "duplicates_in_batch",
    "status",
]

INTERNAL_COLUMNS = ("_key_hash",)


def _drop_internal_columns(df: pd.DataFrame) -> pd.DataFrame:
    return df.drop(columns=[c for c in INTERNAL_COLUMNS if c in df.columns], errors="ignore")


def upsert_dataframe(
    existing_df: pd.DataFrame, new_df: pd.DataFrame, natural_key: list[str]
) -> tuple[pd.DataFrame, int, int]:
    """Merge new_df into existing_df: rows whose natural_key already exists
    are updated in place, everything else is appended. Returns
    (merged_df, added_count, updated_count)."""
    new_df = _drop_internal_columns(new_df)
    if existing_df is None or existing_df.empty:
        return new_df.reset_index(drop=True), len(new_df), 0

    existing_df = _drop_internal_columns(existing_df).copy().reset_index(drop=True)
    all_cols = list(dict.fromkeys(list(existing_df.columns) + list(new_df.columns)))
    existing_df = existing_df.reindex(columns=all_cols)
    new_df = new_df.reindex(columns=all_cols)

    def make_key(df: pd.DataFrame) -> pd.Series:
        return df[natural_key].astype(str).agg("||".join, axis=1)

    key_to_idx = {k: i for i, k in enumerate(make_key(existing_df))}
    new_keys = make_key(new_df)

    added, updated = 0, 0
    append_rows = []
    for i, key in enumerate(new_keys):
        row = new_df.iloc[i]
        if key in key_to_idx:
            existing_df.iloc[key_to_idx[key]] = row
            updated += 1
        else:
            append_rows.append(row)
            added += 1

    merged = (
        pd.concat([existing_df, pd.DataFrame(append_rows)], ignore_index=True)
        if append_rows
        else existing_df
    )
    return merged, added, updated


class SheetsWriter(ABC):
    @abstractmethod
    def upsert(self, sheet_tab: str, new_df: pd.DataFrame, natural_key: list[str]) -> tuple[int, int]:
        """Write new_df into the given tab/table, return (added, updated)."""

    @abstractmethod
    def write_meta(self, row: dict) -> None:
        """Upsert one row (keyed by 'source') into the _meta tab/table."""

    def close(self) -> None:
        pass


class CSVWriter(SheetsWriter):
    """Zero-setup fallback: writes out/<sheet_tab>.csv and out/_meta.csv."""

    def __init__(self, out_dir: Path = OUT_DIR):
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def _path_for(self, sheet_tab: str) -> Path:
        return self.out_dir / f"{sheet_tab}.csv"

    def upsert(self, sheet_tab: str, new_df: pd.DataFrame, natural_key: list[str]) -> tuple[int, int]:
        path = self._path_for(sheet_tab)
        existing_df = pd.read_csv(path) if path.exists() else pd.DataFrame()
        merged, added, updated = upsert_dataframe(existing_df, new_df, natural_key)
        merged.to_csv(path, index=False)
        console.log(f"[green]CSV[/green]: wrote {len(merged)} rows -> {path}")
        return added, updated

    def write_meta(self, row: dict) -> None:
        path = self.out_dir / "_meta.csv"
        existing_df = pd.read_csv(path) if path.exists() else pd.DataFrame(columns=META_COLUMNS)
        existing_df = existing_df[existing_df["source"] != row["source"]] if not existing_df.empty else existing_df
        merged = pd.concat([existing_df, pd.DataFrame([row])], ignore_index=True)
        merged = merged[META_COLUMNS]
        merged.to_csv(path, index=False)


class GoogleSheetsWriter(SheetsWriter):
    """Real Google Sheets output via gspread + a service account."""

    def __init__(self, spreadsheet_id: str, credentials_json: str):
        import gspread

        if os.path.isfile(credentials_json):
            self._client = gspread.service_account(filename=credentials_json)
        else:
            import json

            from google.oauth2.service_account import Credentials

            info = json.loads(credentials_json)
            scopes = [
                "https://www.googleapis.com/auth/spreadsheets",
                "https://www.googleapis.com/auth/drive",
            ]
            creds = Credentials.from_service_account_info(info, scopes=scopes)
            self._client = gspread.authorize(creds)

        self._spreadsheet = self._client.open_by_key(spreadsheet_id)

    def _get_or_create_worksheet(self, tab_name: str, cols: int = 26):
        try:
            return self._spreadsheet.worksheet(tab_name)
        except Exception:
            return self._spreadsheet.add_worksheet(title=tab_name, rows=1000, cols=cols)

    def upsert(self, sheet_tab: str, new_df: pd.DataFrame, natural_key: list[str]) -> tuple[int, int]:
        ws = self._get_or_create_worksheet(sheet_tab, cols=max(26, len(new_df.columns)))
        records = ws.get_all_records()
        existing_df = pd.DataFrame(records) if records else pd.DataFrame()

        merged, added, updated = upsert_dataframe(existing_df, new_df, natural_key)
        merged = merged.fillna("")

        ws.clear()
        ws.update([merged.columns.tolist()] + merged.values.tolist())
        self._format_header(ws, len(merged.columns))
        console.log(f"[green]Sheets[/green]: wrote {len(merged)} rows -> tab '{sheet_tab}'")
        return added, updated

    def write_meta(self, row: dict) -> None:
        ws = self._get_or_create_worksheet("_meta", cols=len(META_COLUMNS))
        records = ws.get_all_records()
        existing_df = pd.DataFrame(records) if records else pd.DataFrame(columns=META_COLUMNS)
        if not existing_df.empty:
            existing_df = existing_df[existing_df["source"] != row["source"]]
        merged = pd.concat([existing_df, pd.DataFrame([row])], ignore_index=True)
        merged = merged.reindex(columns=META_COLUMNS).fillna("")
        ws.clear()
        ws.update([merged.columns.tolist()] + merged.values.tolist())
        self._format_header(ws, len(merged.columns))

    @staticmethod
    def _format_header(ws, num_cols: int) -> None:
        """Bold + shade the header row, freeze it, and auto-size columns so
        the sheet reads like a business-ready table instead of a raw dump."""
        ws.format("1:1", {
            "textFormat": {"bold": True},
            "backgroundColor": {"red": 0.90, "green": 0.93, "blue": 0.98},
        })
        ws.freeze(rows=1)
        ws.columns_auto_resize(0, max(num_cols - 1, 0))


def get_writer(out_dir: Path = OUT_DIR) -> SheetsWriter:
    sheet_id = os.environ.get("GOOGLE_SHEET_ID")
    creds = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")

    if sheet_id and creds:
        try:
            return GoogleSheetsWriter(sheet_id, creds)
        except Exception as exc:  # noqa: BLE001
            console.log(
                f"[yellow]Could not initialize Google Sheets ({exc}); "
                f"falling back to CSV output in {out_dir}[/yellow]"
            )
            return CSVWriter(out_dir)

    console.log(
        f"[dim]No GOOGLE_SHEET_ID / GOOGLE_SERVICE_ACCOUNT_JSON configured — "
        f"writing CSV output to {out_dir}[/dim]"
    )
    return CSVWriter(out_dir)


def meta_row(
    source_name: str, sheet_tab: str, stats: dict, added: int, updated: int, status: str
) -> dict:
    return {
        "source": source_name,
        "sheet_tab": sheet_tab,
        "last_run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "rows_scraped": stats.get("scraped", 0),
        "rows_added": added,
        "rows_updated": updated,
        "rows_rejected": stats.get("rejected", 0),
        "duplicates_in_batch": stats.get("duplicates_in_batch", 0),
        "status": status,
    }
