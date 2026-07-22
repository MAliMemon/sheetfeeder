"""Dedupe / run-history tests against a throwaway SQLite file."""

from sheetfeeder.state import StateDB


def test_classify_and_record_marks_new_then_existing(tmp_path):
    db = StateDB(tmp_path / "state.db")
    try:
        first = db.classify_and_record("books_toscrape", [("hash1", "Book A"), ("hash2", "Book B")])
        assert first.added_hashes == {"hash1", "hash2"}
        assert first.updated_hashes == set()

        second = db.classify_and_record("books_toscrape", [("hash1", "Book A"), ("hash3", "Book C")])
        assert second.added_hashes == {"hash3"}
        assert second.updated_hashes == {"hash1"}
    finally:
        db.close()


def test_dedupe_is_scoped_per_source(tmp_path):
    db = StateDB(tmp_path / "state.db")
    try:
        db.classify_and_record("source_a", [("shared_hash", "X")])
        result = db.classify_and_record("source_b", [("shared_hash", "X")])
        # Same hash under a different source name should count as new.
        assert result.added_hashes == {"shared_hash"}
    finally:
        db.close()


def test_run_lifecycle_recorded_in_history(tmp_path):
    db = StateDB(tmp_path / "state.db")
    try:
        run_id = db.start_run("quotes_toscrape")
        db.finish_run(
            run_id,
            rows_scraped=10,
            rows_added=8,
            rows_updated=2,
            rows_rejected=0,
            duplicates_in_batch=0,
            output_target="Quotes",
            status="success",
        )
        history = db.get_history(limit=5)
        assert len(history) == 1
        assert history[0]["source"] == "quotes_toscrape"
        assert history[0]["status"] == "success"
        assert history[0]["rows_added"] == 8
    finally:
        db.close()
