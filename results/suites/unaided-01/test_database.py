"""Storing transactions and creating the database (core/loader.py, core/bootstrap.py, etl.py)."""

import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing

import pytest

from helpers import (
    CODES_TXT,
    PROJECT,
    SAMPLE_CSV,
    build_database,
    count_transactions,
    import_statement,
    merchant_categories,
    query,
    statement,
)

from core.bootstrap import ensure_database
from core.loader import initialise_schema

COFFEE = ("05/01/2025", "COFFEE BAR", "1.80", "", "POS")
BOOKS = ("06/01/2025", "BOOK CORNER", "1,020.00", "", "POS")
FRIEND_PAYS = ("07/01/2025", "JANE LIM", "", "20.00", "ICT")
PAY_FRIEND = ("08/01/2025", "JANE LIM", "30.00", "", "ICT")


@pytest.fixture
def db(tmp_path):
    """A database that holds one statement with three transactions."""
    path = tmp_path / "finance.db"
    build_database(path, statement(COFFEE, BOOKS, FRIEND_PAYS))
    return path


# ---------------------------------------------------------------- importing

def test_transactions_are_stored_as_they_were_read(db):
    rows = query(db, """
        SELECT transaction_date, amount, description, merchant, category,
               transaction_code, code_description
        FROM v_transactions_full ORDER BY transaction_date
    """)

    assert rows == [
        ("2025-01-05", -1.80, "COFFEE BAR", "COFFEE BAR", "Food & Drink",
         "POS", "Point-of-Sale Transaction or Proceeds"),
        ("2025-01-06", -1020.00, "BOOK CORNER", "BOOK CORNER", "Shopping",
         "POS", "Point-of-Sale Transaction or Proceeds"),
        ("2025-01-07", 20.00, "JANE LIM", "JANE LIM", "Income",
         "ICT", "FAST or PayNow Payment / Receipt"),
    ]


def test_importing_the_same_file_again_adds_nothing(db):
    before = query(db, "SELECT * FROM Transactions")

    assert import_statement(db, statement(COFFEE, BOOKS, FRIEND_PAYS)) == (0, 3)
    assert import_statement(db, statement(COFFEE, BOOKS, FRIEND_PAYS)) == (0, 3)

    assert query(db, "SELECT * FROM Transactions") == before


def test_only_the_new_rows_of_an_overlapping_file_are_added(db):
    assert import_statement(db, statement(BOOKS, FRIEND_PAYS, PAY_FRIEND)) == (1, 2)

    assert query(db, "SELECT amount FROM Transactions ORDER BY transaction_date") == [
        (-1.80,), (-1020.00,), (20.00,), (-30.00,),
    ]


def test_two_identical_purchases_are_both_stored_once(db):
    # The first export held one coffee. The full day's export holds two.
    assert import_statement(db, statement(COFFEE, COFFEE)) == (1, 1)
    assert import_statement(db, statement(COFFEE, COFFEE)) == (0, 2)

    assert count_transactions(db) == 4


def test_a_database_made_by_the_current_version_still_recognises_its_rows(db):
    """These hashes are already in people's databases.

    If the hash is ever calculated in another way, importing an old statement again would add
    every row a second time. Then the stored hashes need to be converted as well.
    """
    stored = dict(query(db, "SELECT description, transaction_hash FROM Transactions"))

    assert stored == {
        "COFFEE BAR": "7fa3e54b3725f36f",
        "BOOK CORNER": "47a560ccf1a7d512",
        "JANE LIM": "2839ff734a544f99",
    }


def test_a_transaction_with_an_unknown_code_is_stored_without_the_code(db):
    assert import_statement(db, statement(
        ("09/01/2025", "SPOTIFY", "9.99", "", "NOT-A-CODE"),
        ("10/01/2025", "SPOTIFY", "9.99", "", ""),
    )) == (2, 0)

    assert query(db, """
        SELECT transaction_code, category FROM v_transactions_full WHERE merchant = 'SPOTIFY'
    """) == [(None, "Subscriptions")] * 2


def test_a_merchant_is_stored_once(db):
    import_statement(db, statement(
        ("09/01/2025", "GRAB* GPC-111111111111 SI SGP 09JAN 5264-7110-0000-0000", "5.00", "", ""),
        ("10/01/2025", "GRAB* GPC-222222222222 SI SGP 10JAN 5264-7110-0000-0000", "6.00", "", ""),
    ))

    assert query(db, "SELECT COUNT(*) FROM Merchants WHERE name = 'GRAB'") == [(1,)]
    assert query(db, """
        SELECT SUM(amount) FROM v_transactions_full WHERE merchant = 'GRAB'
    """) == [(-11.00,)]


def test_a_category_that_the_user_chose_survives_later_imports(db):
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("""
            UPDATE Merchants SET category_id =
                (SELECT category_id FROM Categories WHERE name = 'Education')
            WHERE name = 'BOOK CORNER'
        """)
        conn.commit()

    import_statement(db, statement(BOOKS, ("09/02/2025", "BOOK CORNER", "15.00", "", "POS")))

    assert merchant_categories(db)["BOOK CORNER"] == "Education"


# ---------------------------------------------------------------- the tables

def test_the_schema_has_every_category():
    with closing(sqlite3.connect(":memory:")) as conn:
        initialise_schema(conn)
        names = {name for name, in conn.execute("SELECT name FROM Categories")}

    assert names >= {
        "Food & Drink", "Transport", "Subscriptions", "Health & Wellness", "Shopping",
        "Utilities", "Entertainment", "Transfers", "PayNow & FAST", "Cash Withdrawals",
        "Internal Transfers", "Income", "Banking Fees", "Investments", "Education",
        "Insurance", "Donations", "Loans & Mortgage", "Government & CPF", "Uncategorised",
    }


def test_applying_the_schema_again_keeps_all_data(db):
    """Every upload applies the schema again."""
    def everything():
        return [query(db, f"SELECT * FROM {table}") for table in
                ("Categories", "TransactionCodes", "Merchants", "Transactions", "Budgets")]

    with closing(sqlite3.connect(db)) as conn:
        conn.execute("INSERT INTO Budgets VALUES ('Shopping', 250)")
        conn.commit()
    before = everything()

    with closing(sqlite3.connect(db)) as conn:
        initialise_schema(conn)
        conn.commit()

    assert everything() == before


# ---------------------------------------------------------------- the first start

def test_a_missing_database_is_created_from_the_sample_file(tmp_path):
    db = tmp_path / "finance.db"

    assert ensure_database(str(db)) is True

    assert count_transactions(db) == 13
    assert merchant_categories(db) == {
        "FAIRPRICE": "Food & Drink",
        "SPOTIFY P1D2E3F4": "Subscriptions",
        "COMFORT DELGRO TAXI": "Transport",
        "GRAB": "Transport",
        "TOP-UP TO PAYLAH! : 91234567 TF000000000": "Transfers",
        "SALARY CREDIT JAN 2025": "Income",
        "WATSONS": "Health & Wellness",
        "NETFLIX.COM": "Subscriptions",
        "ATM CASH WITHDRAWAL": "Cash Withdrawals",
        "YOUTUBE PREMIUM": "Subscriptions",
        "SINGAPORE POWER SERVICES": "Utilities",
        "FOOD PANDA": "Food & Drink",
        "INTEREST CREDIT": "Income",
    }
    assert query(db, "SELECT COUNT(*) FROM TransactionCodes")[0][0] > 900


def test_an_existing_database_is_never_replaced(db):
    before = db.read_bytes()

    assert ensure_database(str(db)) is False

    assert db.read_bytes() == before
    assert count_transactions(db) == 3


def test_a_failed_first_start_leaves_no_half_built_database(tmp_path):
    db = tmp_path / "finance.db"
    broken = tmp_path / "broken.csv"
    broken.write_text("this is not a statement\n", encoding="utf-8")

    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=broken)
    assert not db.exists()

    # The next start is a clean one.
    assert ensure_database(str(db)) is True
    assert count_transactions(db) == 13
    leftovers = {p.name for p in tmp_path.iterdir()} - {
        "broken.csv", "finance.db", "finance.db-wal", "finance.db-shm"}
    assert leftovers == set()


def test_the_database_can_be_created_without_the_code_file(tmp_path):
    db = tmp_path / "finance.db"

    assert ensure_database(str(db), codes_path=tmp_path / "not there.txt") is True

    assert count_transactions(db) == 13


def test_visitors_during_the_first_start_never_see_a_half_built_database(tmp_path):
    db = tmp_path / "finance.db"
    results = []

    def visit():
        try:
            results.append((ensure_database(str(db)), count_transactions(db)))
        except Exception as error:  # noqa: BLE001 - reported by the assert below
            results.append(error)

    visitors = [threading.Thread(target=visit) for _ in range(20)]
    for number, visitor in enumerate(visitors):
        visitor.start()
        if number > 3:              # some arrive together, the others a little later
            time.sleep(0.01)
    for visitor in visitors:
        visitor.join()

    # One of them builds it, and all of them can use it.
    assert sorted(results, key=str) == [(False, 13)] * 19 + [(True, 13)]


# ---------------------------------------------------------------- the command line import

def run_etl(folder, *options):
    """Run etl.py as the user does, on files in a temporary folder."""
    result = subprocess.run(
        [sys.executable, str(PROJECT / "etl.py"), "--csv", "export.csv", "--db", "etl.db",
         "--codes", str(CODES_TXT), *options],
        cwd=folder, capture_output=True, text=True, encoding="utf-8", timeout=120,
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"},
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_the_command_line_import(tmp_path):
    db = tmp_path / "etl.db"
    shutil.copy(SAMPLE_CSV, tmp_path / "export.csv")

    run_etl(tmp_path)
    assert count_transactions(db) == 13

    # Each run is a new process, so this also shows that rows are recognised between runs.
    run_etl(tmp_path)
    assert count_transactions(db) == 13

    (tmp_path / "export.csv").write_text(statement(COFFEE, BOOKS), encoding="utf-8")
    run_etl(tmp_path)
    assert count_transactions(db) == 15

    summary = run_etl(tmp_path, "--reset")
    assert count_transactions(db) == 2
    assert "Food & Drink" in summary and "-1020.00" in summary
