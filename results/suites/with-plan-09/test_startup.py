"""Building the first database, the bank's code list and the command line import."""

import sqlite3
import subprocess
import sys

import pytest
from support import (
    PROJECT, THREE_MONTHS, build_database, ensure_database, import_statement, query, snapshot,
    statement, stored,
)

from transaction_codes_loader import parse_codes_file, seed_transaction_codes

SAMPLE = [
    ("2025-01-02", -45.30), ("2025-01-03", -9.99), ("2025-01-04", -14.20), ("2025-01-05", -18.50),
    ("2025-01-06", -50.00), ("2025-01-07", 3500.00), ("2025-01-08", -23.10), ("2025-01-09", -15.98),
    ("2025-01-10", -200.00), ("2025-01-11", -3.98), ("2025-01-12", -145.00), ("2025-01-15", -22.40),
    ("2025-01-20", 1.20),
]


def dates_and_amounts(db):
    return [(date, amount) for date, amount, _ in stored(db)]


# -- first start ------------------------------------------------------------

def test_first_start_builds_the_sample_data(tmp_path):
    db = tmp_path / "finance.db"

    assert ensure_database(str(db)) is True
    assert dates_and_amounts(db) == SAMPLE
    assert [f.name for f in tmp_path.iterdir()] == ["finance.db"]


def test_existing_database_is_left_alone(tmp_path):
    db = build_database(tmp_path / "finance.db", THREE_MONTHS)
    before = snapshot(db)

    assert ensure_database(db) is False
    assert snapshot(db) == before


def test_failed_first_start_can_be_tried_again(tmp_path):
    db, broken = tmp_path / "finance.db", tmp_path / "broken.csv"
    broken.write_text("not a statement", encoding="utf-8")

    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=broken)
    assert not db.exists()

    assert ensure_database(str(db)) is True
    assert dates_and_amounts(db) == SAMPLE


# -- the bank's code list ---------------------------------------------------

def test_code_list_is_read_in_pairs(tmp_path):
    listing = tmp_path / "codes.txt"
    listing.write_text(
        "Transaction Codes/Descriptions\nExplanation\nAIA\nBill Payment to AIA\n\n"
        "UMC / UMC-S\nDebit Card Transaction\n", encoding="utf-8")

    assert parse_codes_file(str(listing)) == {
        "AIA": "Bill Payment to AIA", "UMC": "Debit Card Transaction",
        "UMC-S": "Debit Card Transaction"}


def test_adding_the_code_list_again_keeps_what_is_there(tmp_path):
    db = build_database(tmp_path / "finance.db")
    before = snapshot(db)
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    seed_transaction_codes(conn, {"AIA": "Changed", "aia": "Changed"})
    conn.commit()
    conn.close()

    assert snapshot(db) == before


# -- python etl.py ----------------------------------------------------------

def test_command_line_import_adds_once_and_resets(tmp_path):
    db, csv = tmp_path / "etl.db", tmp_path / "bank.csv"

    def etl(content, *options):
        csv.write_text(content, encoding="utf-8")
        done = subprocess.run(
            [sys.executable, "etl.py", "--csv", str(csv), "--db", str(db), *options],
            cwd=PROJECT, capture_output=True, text=True, encoding="utf-8", timeout=120,
            env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"},
        )
        assert done.returncode == 0, done.stderr

    july = statement(("05/07/2025", "KFC", "5.00", "", "POS"), ("06/07/2025", "BOB", "", "6.00", "ICT"))
    august = statement(("05/08/2025", "KFC", "7.00", "", "POS"))

    etl(july)
    etl(july)
    etl(august)
    assert dates_and_amounts(db) == [("2025-07-05", -5.0), ("2025-07-06", 6.0), ("2025-08-05", -7.0)]
    assert query(db, "SELECT category FROM v_transactions_full WHERE merchant = 'BOB'") == [("Income",)]
    # The dashboard's own import sees the same transactions as already there.
    assert import_statement(db, july) == (0, 2)

    etl(august, "--reset")
    assert dates_and_amounts(db) == [("2025-08-05", -7.0)]
