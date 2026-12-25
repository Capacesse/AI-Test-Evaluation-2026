"""
In-app upload: a bad file changes nothing, and a good one leaves no copy behind.
Tested here directly, without the browser, so a failure points at the
ingestion code rather than at the page.
"""

import sqlite3

import pytest

from dashboard.filters import _ingest_upload
from tests.conftest import make_csv

def row_count(db_path: str) -> int:
    conn = sqlite3.connect(db_path)
    n = conn.execute("SELECT COUNT(*) FROM Transactions").fetchone()[0]
    conn.close()
    return n

def test_rejected_file_leaves_the_database_unchanged(loaded_db):
    before = row_count(loaded_db)
    bad_file = make_csv("Alex,alex@example.com,90", header="Name,Email,Score")

    with pytest.raises(ValueError, match="Unsupported CSV format"):
        _ingest_upload(bad_file, loaded_db)

    assert row_count(loaded_db) == before


def test_uploaded_statement_is_not_left_on_disk(loaded_db, tmp_path, monkeypatch):
    """A bank statement is private, so the app must not keep a copy of it."""
    app_folder = tmp_path / "app-folder"
    app_folder.mkdir()
    monkeypatch.chdir(app_folder)

    inserted, _, _ = _ingest_upload(
        make_csv("2025-02-03,STARBUCKS VIVOCITY,7.80,,POS"), loaded_db
    )

    assert inserted == 1
    assert list(app_folder.iterdir()) == []


def test_upload_reports_the_lines_it_left_out(loaded_db):
    statement = make_csv(
        '2025-02-03,LAPTOP,"1,234.50",,POS',
        "2025-02-04,FAIRPRICE,12.3.4,,POS",
        "not a date,SPOTIFY,9.99,,MST",
    )
    assert _ingest_upload(statement, loaded_db) == (1, 0, [3, 4])


def test_corrected_statement_adds_only_the_rows_left_out_before(loaded_db):
    """The app tells the user to fix the file and upload it again, so that must be safe."""
    bus = "2025-02-03,BUS/MRT,1.09,,MST"  # two identical rides on one day
    unreadable = "2025-02-04,LAPTOP,12.3.4,,POS"
    corrected = '2025-02-04,LAPTOP,"1,234.50",,POS'

    assert _ingest_upload(make_csv(bus, bus, unreadable), loaded_db) == (2, 0, [4])
    assert _ingest_upload(make_csv(bus, bus, corrected), loaded_db) == (1, 2, [])
