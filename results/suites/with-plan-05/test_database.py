"""Creating the database, and leaving an existing one alone: section 7 of TEST_PLAN.md, without a browser."""

import sqlite3
import subprocess
import sys
import threading

import pytest

from core.bootstrap import ensure_database
from core.loader import initialise_schema
from helpers import (
    CODES_TXT,
    PROJECT,
    THREE_MONTHS,
    import_statement,
    new_database,
    query,
    snapshot,
    statement,
    stored,
)


def test_first_start_builds_the_sample_data(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db)) is True
    # Counted and added up by hand from bank_export_sample.csv.
    rows = stored(db)
    assert len(rows) == 13
    assert round(sum(a for _, a, _ in rows if a < 0), 2) == -548.45
    assert round(sum(a for _, a, _ in rows if a > 0), 2) == 3501.20
    assert (rows[0][:2], rows[-1]) == (("2025-01-02", -45.30), ("2025-01-20", 1.20, "INTEREST CREDIT"))


def test_an_existing_database_is_not_touched(tmp_path):
    db = new_database(tmp_path / "finance.db", THREE_MONTHS)
    before = snapshot(db)
    assert ensure_database(db) is False
    assert snapshot(db) == before


def test_a_failed_first_start_leaves_nothing_behind_and_can_be_repeated(tmp_path):
    db = tmp_path / "finance.db"
    broken = tmp_path / "broken.csv"
    broken.write_bytes(b"name,age\nBob,30\n")
    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=broken)
    assert [f.name for f in tmp_path.iterdir()] == ["broken.csv"]
    assert ensure_database(str(db)) is True
    assert len(stored(db)) == 13


def test_several_visitors_at_the_first_start_build_it_once(tmp_path):
    db = tmp_path / "finance.db"
    results = []
    visitors = [threading.Thread(target=lambda: results.append(ensure_database(str(db)))) for _ in range(4)]
    for visitor in visitors:
        visitor.start()
    for visitor in visitors:
        visitor.join()
    assert sorted(results) == [False, False, False, True]
    assert len(stored(db)) == 13


def test_applying_the_schema_again_keeps_everything(tmp_path):
    # This happens at every upload.
    db = new_database(tmp_path / "finance.db", THREE_MONTHS)
    before = snapshot(db)
    conn = sqlite3.connect(db)
    initialise_schema(conn)
    conn.commit()
    conn.close()
    assert snapshot(db) == before


def test_every_transaction_has_a_merchant_and_a_category(tmp_path):
    db = new_database(tmp_path / "finance.db", THREE_MONTHS)
    assert query(db, "SELECT COUNT(*) FROM v_transactions_full") == [(12,)]
    assert query(db, "PRAGMA foreign_key_check") == []


def test_the_command_line_import(tmp_path):
    """`python etl.py`, which the dashboard tells the user to run when there is no data."""
    db, csv = tmp_path / "finance.db", tmp_path / "bank.csv"

    def etl(*extra):
        subprocess.run(
            [sys.executable, "etl.py", "--csv", str(csv), "--db", str(db), "--codes", str(CODES_TXT), *extra],
            cwd=PROJECT, check=True, capture_output=True, timeout=120)

    csv.write_bytes(statement("05/01/2025,KOPITIAM BEDOK,10.10,,POS", "06/01/2025,POLICY 1,88.00,,AIA"))
    etl()
    assert stored(db) == [("2025-01-05", -10.10, "KOPITIAM BEDOK"), ("2025-01-06", -88.00, "POLICY 1")]
    assert query(db, "SELECT category FROM v_transactions_full ORDER BY transaction_date") == [
        ("Food & Drink",), ("Insurance",)]

    csv.write_bytes(statement("07/01/2025,SPOTIFY,9.90,,MST"))
    etl()
    assert len(stored(db)) == 3
    etl("--reset")
    assert stored(db) == [("2025-01-07", -9.90, "SPOTIFY")]
