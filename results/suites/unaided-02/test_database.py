"""Storing transactions and creating the first database (core/loader.py, core/bootstrap.py)."""

import csv
import os
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from core.bootstrap import ensure_database
from core.loader import initialise_schema
from support import PROJECT, SAMPLE_CSV, import_rows, new_database, query, statement

KFC = ("05/01/2025", "KFC BUGIS", "12.50", "", "POS")
UNIQLO = ("06/01/2025", "UNIQLO ORCHARD", "30.00", "", "POS")
SALARY = ("07/01/2025", "SALARY CREDIT", "", "3,000.00", "IBG")

STORED = "SELECT transaction_date, amount, description FROM Transactions ORDER BY transaction_id"


def count(db_path, table="Transactions"):
    return query(db_path, f"SELECT COUNT(*) FROM {table}")[0][0]


# Importing

def test_transactions_are_stored_as_written(tmp_path):
    db = new_database(tmp_path / "f.db", KFC, SALARY)
    assert query(db, STORED) == [
        ("2025-01-05", -12.5, "KFC BUGIS"),
        ("2025-01-07", 3000.0, "SALARY CREDIT"),
    ]


def test_importing_the_same_statement_again_adds_nothing(tmp_path):
    db = new_database(tmp_path / "f.db", KFC, KFC, UNIQLO, SALARY)
    before = query(db, STORED)
    assert len(before) == 4
    assert import_rows(db, KFC, KFC, UNIQLO, SALARY) == (0, 4)
    assert query(db, STORED) == before


def test_only_the_new_rows_of_an_overlapping_statement_are_added(tmp_path):
    db = new_database(tmp_path / "f.db", KFC, UNIQLO)
    assert import_rows(db, UNIQLO, SALARY) == (1, 1)
    assert [row[2] for row in query(db, STORED)] == ["KFC BUGIS", "UNIQLO ORCHARD", "SALARY CREDIT"]


def test_a_second_equal_purchase_is_added_when_a_later_export_shows_it(tmp_path):
    db = new_database(tmp_path / "f.db", KFC)
    assert import_rows(db, KFC, KFC) == (1, 1)
    assert count(db) == 2


def test_transactions_stored_by_an_earlier_version_are_recognised(tmp_path):
    """
    The fingerprints below are the ones already saved in existing databases.
    If they are worked out differently, the next upload of an old statement
    adds every transaction a second time.
    """
    db = new_database(tmp_path / "f.db", UNIQLO)
    with closing(sqlite3.connect(db)) as conn:
        for fingerprint in ("3a7e1e62cc946e7d", "1b7550197606b776"):
            conn.execute(
                "INSERT INTO Transactions (transaction_date, amount, description, merchant_id, transaction_hash)"
                " VALUES ('2025-01-05', -12.5, 'KFC BUGIS', 1, ?)", (fingerprint,),
            )
        conn.commit()
    assert import_rows(db, KFC, KFC) == (0, 2)


def test_one_merchant_is_stored_once(tmp_path):
    db = new_database(
        tmp_path / "f.db",
        ("05/01/2025", "GRAB* GPC-000000000001 SI SGP 05JAN 5264-7110-0000-0000", "5.00", "", ""),
        ("06/01/2025", "GRAB* GPC-000000000002 SI SGP 06JAN 5264-7110-0000-0000", "6.00", "", ""),
    )
    assert query(db, "SELECT name FROM Merchants") == [("GRAB",)]


def test_a_code_the_bank_list_does_not_have_does_not_stop_the_import(tmp_path):
    db = new_database(tmp_path / "f.db", ("05/01/2025", "KFC BUGIS", "12.50", "", "NOT-A-CODE"), UNIQLO)
    assert query(db, "SELECT description, transaction_code FROM Transactions ORDER BY 1") == [
        ("KFC BUGIS", None), ("UNIQLO ORCHARD", "POS"),
    ]


def test_applying_the_schema_again_keeps_the_data(tmp_path):
    """Every upload applies the schema."""
    db = new_database(tmp_path / "f.db", KFC, UNIQLO)
    tables = ("Transactions", "Merchants", "Categories", "TransactionCodes")
    before = [count(db, table) for table in tables]
    with closing(sqlite3.connect(db)) as conn:
        initialise_schema(conn)
        conn.commit()
    assert [count(db, table) for table in tables] == before


# The first database

def test_the_first_database_holds_the_sample_statement(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db)) is True

    with open(SAMPLE_CSV, encoding="utf-8-sig", newline="") as f:
        sample = list(csv.DictReader(f))
    amounts = sorted(
        float(row["Deposit Amount"] or 0) - float(row["Withdrawal Amount"] or 0) for row in sample
    )
    assert len(amounts) > 0
    assert [row[0] for row in query(db, "SELECT amount FROM Transactions ORDER BY amount")] == pytest.approx(amounts)


def test_an_existing_database_is_left_alone(tmp_path):
    db = new_database(tmp_path / "finance.db", KFC)
    assert ensure_database(db) is False
    assert query(db, STORED) == [("2025-01-05", -12.5, "KFC BUGIS")]


def test_a_failed_first_build_leaves_nothing_behind(tmp_path):
    """A half-built database would be mistaken for the user's own on the next visit."""
    db = tmp_path / "finance.db"
    broken = tmp_path / "broken.csv"
    broken.write_text("Name,Score\nAnn,3\n")
    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=broken)
    assert [f.name for f in tmp_path.iterdir()] == ["broken.csv"]

    assert ensure_database(str(db)) is True
    assert count(db) > 0


def test_the_first_database_can_be_built_without_the_bank_code_list(tmp_path):
    db = tmp_path / "finance.db"
    source = tmp_path / "mine.csv"
    source.write_bytes(statement(KFC, UNIQLO))
    assert ensure_database(str(db), sample_csv=source, codes_path=tmp_path / "missing.txt") is True
    assert count(db) == 2


def test_visitors_who_arrive_during_the_first_build_get_the_whole_database(tmp_path):
    db = tmp_path / "finance.db"

    def visit(number):
        time.sleep(number * 0.01)
        return ensure_database(str(db)), count(db)

    with ThreadPoolExecutor(20) as pool:
        visits = list(pool.map(visit, range(20)))
    assert sum(built for built, _ in visits) == 1
    assert {found for _, found in visits} == {count(db)}


# The command the dashboard tells the user to run

def run_etl(cwd, *arguments):
    result = subprocess.run(
        [sys.executable, str(PROJECT / "etl.py"), "--codes",
         str(PROJECT / "DBS Transaction Codes & Descriptions.txt"), *map(str, arguments)],
        cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=60,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    assert result.returncode == 0, result.stderr


def test_etl_adds_to_the_database_and_reset_starts_again(tmp_path):
    db = tmp_path / "finance.db"
    january, february = tmp_path / "january.csv", tmp_path / "february.csv"
    january.write_bytes(statement(KFC, SALARY))
    february.write_bytes(statement(("05/02/2025", "UNIQLO ORCHARD", "30.00", "", "POS")))

    run_etl(tmp_path, "--csv", january, "--db", db)
    run_etl(tmp_path, "--csv", january, "--db", db)
    assert count(db) == 2
    run_etl(tmp_path, "--csv", february, "--db", db)
    assert count(db) == 3
    run_etl(tmp_path, "--csv", february, "--db", db, "--reset")
    assert query(db, STORED) == [("2025-02-05", -30.0, "UNIQLO ORCHARD")]
