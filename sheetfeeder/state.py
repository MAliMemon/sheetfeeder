"""SQLite-backed local state: dedupe history and run log.

Deliberately dependency-light: stdlib sqlite3 only, no ORM.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "state.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS seen_items (
    source TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    natural_key_repr TEXT,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    PRIMARY KEY (source, key_hash)
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    rows_scraped INTEGER DEFAULT 0,
    rows_added INTEGER DEFAULT 0,
    rows_updated INTEGER DEFAULT 0,
    rows_rejected INTEGER DEFAULT 0,
    duplicates_in_batch INTEGER DEFAULT 0,
    output_target TEXT,
    status TEXT NOT NULL,
    error TEXT
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class DedupeResult:
    added_hashes: set[str]
    updated_hashes: set[str]


class StateDB:
    def __init__(self, db_path: Path = DEFAULT_DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    @contextmanager
    def _cursor(self):
        cur = self._conn.cursor()
        try:
            yield cur
            self._conn.commit()
        finally:
            cur.close()

    def classify_and_record(self, source_name: str, key_hashes: list[tuple[str, str]]) -> DedupeResult:
        """Given [(key_hash, natural_key_repr), ...] for a run's valid rows,
        determine which are brand new vs already-seen, and upsert them into
        the history table. This drives the Sheets append-vs-update split."""
        added, updated = set(), set()
        now = _now()
        with self._cursor() as cur:
            for key_hash, natural_key_repr in key_hashes:
                cur.execute(
                    "SELECT 1 FROM seen_items WHERE source = ? AND key_hash = ?",
                    (source_name, key_hash),
                )
                exists = cur.fetchone() is not None
                if exists:
                    updated.add(key_hash)
                    cur.execute(
                        "UPDATE seen_items SET last_seen = ? WHERE source = ? AND key_hash = ?",
                        (now, source_name, key_hash),
                    )
                else:
                    added.add(key_hash)
                    cur.execute(
                        "INSERT INTO seen_items (source, key_hash, natural_key_repr, first_seen, last_seen) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (source_name, key_hash, natural_key_repr, now, now),
                    )
        return DedupeResult(added_hashes=added, updated_hashes=updated)

    def start_run(self, source_name: str) -> int:
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO runs (source, started_at, status) VALUES (?, ?, ?)",
                (source_name, _now(), "running"),
            )
            return cur.lastrowid

    def finish_run(
        self,
        run_id: int,
        *,
        rows_scraped: int,
        rows_added: int,
        rows_updated: int,
        rows_rejected: int,
        duplicates_in_batch: int,
        output_target: str,
        status: str,
        error: str | None = None,
    ) -> None:
        with self._cursor() as cur:
            cur.execute(
                """UPDATE runs SET finished_at = ?, rows_scraped = ?, rows_added = ?,
                   rows_updated = ?, rows_rejected = ?, duplicates_in_batch = ?,
                   output_target = ?, status = ?, error = ? WHERE id = ?""",
                (
                    _now(),
                    rows_scraped,
                    rows_added,
                    rows_updated,
                    rows_rejected,
                    duplicates_in_batch,
                    output_target,
                    status,
                    error,
                    run_id,
                ),
            )

    def get_history(self, limit: int = 20) -> list[sqlite3.Row]:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,))
            return cur.fetchall()

    def close(self) -> None:
        self._conn.close()
