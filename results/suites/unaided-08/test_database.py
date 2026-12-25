"""
Storing transactions: core/loader.py, core/bootstrap.py and the etl.py command.
"""

import os
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
from pathlib import Path

import pytest

from core.bootstrap import ensure_database
from core.loader import build_code_cache, initialise_schema, load_transactions
from core.transformer import extract, transform

PROJECT = Path(__file__).resolve().parent.parent
HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"

# What bank_export_sample.csv holds: date, amount, merchant, code, category.
# Code BP is not in the bank's list, so it is not stored.
SAMPLE = [
    ("2025-01-02", -45.30, "FAIRPRICE", "POS", "Food & Drink"),
    ("2025-01-03", -9.99, "SPOTIFY P1D2E3F4", "MST", "Subscriptions"),
    ("2025-01-04", -14.20, "COMFORT DELGRO TAXI", "BAT", "Transport"),
    ("2025-01-05", -18.50, "GRAB", None, "Transport"),
    ("2025-01-06", -50.00, "TOP-UP TO PAYLAH! : 91234567 TF000000000", "ITR", "Transfers"),
    ("2025-01-07", 3500.00, "SALARY CREDIT JAN 2025", "IBG", "Income"),
    ("2025-01-08", -23.10, "WATSONS", "POS", "Health & Wellness"),
    ("2025-01-09", -15.98, "NETFLIX.COM", "MST", "Subscriptions"),
    ("2025-01-10", -200.00, "ATM CASH WITHDRAWAL", "AWL", "Cash Withdrawals"),
    ("2025-01-11", -3.98, "YOUTUBE PREMIUM", None, "Subscriptions"),
    ("2025-01-12", -145.00, "SINGAPORE POWER SERVICES", None, "Utilities"),
    ("2025-01-15", -22.40, "FOOD PANDA", None, "Food & Drink"),
    ("2025-01-20", 1.20, "INTEREST CREDIT", "INT", "Income"),
]


def query(path, sql):
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute(sql).fetchall()


def stored(path):
    """Every stored transaction, oldest first."""
    return query(
        path,
        """
        SELECT t.transaction_date, t.amount, m.name, t.transaction_code, c.name
        FROM Transactions t JOIN Merchants m USING (merchant_id) JOIN Categories c USING (category_id)
        ORDER BY t.transaction_date, t.transaction_id
        """,
    )


@pytest.fixture
def db(tmp_path):
    """A database with the categories and bank codes, and no transactions."""
    path = tmp_path / "finance.db"
    ensure_database(str(path))
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("DELETE FROM Transactions")
        conn.execute("DELETE FROM Merchants")
        conn.commit()
    return path


def load(path, *lines):
    """Import a statement with these lines. Returns how many were added and skipped."""
    text = "\n".join([HEADING, *lines]) + "\n"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        initialise_schema(conn)
        counts = load_transactions(
            conn, transform(extract(BytesIO(text.encode()))), build_code_cache(conn)
        )
        conn.commit()
    return counts


# ── Importing ────────────────────────────────────────────────────────────────


def test_transactions_are_stored_as_they_were_read(db):
    description = "GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000"
    counts = load(db, f"25/03/2025,{description},18.50,,MST", "26/03/2025,Mystery,,7.25,")
    assert counts == (2, 0)
    assert stored(db) == [
        ("2025-03-25", -18.50, "GRAB", "MST", "Transport"),
        ("2025-03-26", 7.25, "MYSTERY", None, "Uncategorised"),
    ]
    assert query(db, "SELECT description FROM Transactions ORDER BY transaction_date") == [
        (description,), ("MYSTERY",),
    ]


def test_importing_the_same_statement_again_adds_nothing(db):
    lines = [
        "05/01/2025,Kopitiam,4.50,,POS",
        "05/01/2025,Kopitiam,4.50,,POS",    # A real second purchase, not a duplicate
        "06/01/2025,John Tan,,20.00,ICT",
    ]
    assert load(db, *lines) == (3, 0)
    before = stored(db)
    assert len(before) == 3
    assert load(db, *lines) == (0, 3)
    assert stored(db) == before


def test_overlapping_statement_adds_only_what_is_new(db):
    load(db, "05/01/2025,Kopitiam,4.50,,POS", "06/01/2025,Watsons,9.00,,POS")
    counts = load(db, "07/01/2025,Ikea,80.00,,POS", "06/01/2025,Watsons,9.00,,POS")
    assert counts == (1, 1)
    assert [row[2] for row in stored(db)] == ["KOPITIAM", "WATSONS", "IKEA"]


def test_unknown_bank_code_does_not_stop_the_import(db):
    assert load(db, "05/01/2025,Kopitiam,4.50,,NOT-A-CODE") == (1, 0)
    assert stored(db) == [("2025-01-05", -4.50, "KOPITIAM", None, "Food & Drink")]


def test_one_merchant_is_stored_once(db):
    load(db, "05/01/2025,NTUC Fairprice,4.50,,POS", "06/01/2025,Fairprice Xtra,5.50,,POS")
    load(db, "07/01/2025,Fairprice Finest,6.50,,POS")
    assert query(db, "SELECT name FROM Merchants") == [("FAIRPRICE",)]
    assert len(stored(db)) == 3


def test_import_keeps_a_category_that_the_user_changed(db):
    load(db, "05/01/2025,Kopitiam,4.50,,POS")
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(
            "UPDATE Merchants SET category_id = "
            "(SELECT category_id FROM Categories WHERE name = 'Entertainment')"
        )
        conn.commit()
    load(db, "06/01/2025,Kopitiam,5.50,,POS")
    assert [row[4] for row in stored(db)] == ["Entertainment", "Entertainment"]


def test_import_keeps_the_budgets(db):
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("INSERT INTO Budgets VALUES ('Transport', 120.0)")
        conn.commit()
    load(db, "05/01/2025,Kopitiam,4.50,,POS")
    assert query(db, "SELECT * FROM Budgets") == [("Transport", 120.0)]


# ── Creating the database ────────────────────────────────────────────────────


def test_new_database_holds_the_sample_statement(tmp_path):
    path = tmp_path / "finance.db"
    assert ensure_database(str(path)) is True
    assert stored(path) == SAMPLE


def test_existing_database_is_left_alone(db):
    load(db, "05/01/2025,Kopitiam,4.50,,POS")
    before = stored(db)
    assert ensure_database(str(db)) is False
    assert stored(db) == before


def test_two_visitors_at_the_first_start_build_one_database(tmp_path):
    path = tmp_path / "finance.db"
    start = threading.Barrier(4)

    def visit(_):
        start.wait()
        return ensure_database(str(path))

    with ThreadPoolExecutor(4) as visitors:
        assert sorted(visitors.map(visit, range(4))) == [False, False, False, True]
    assert stored(path) == SAMPLE


def test_database_appears_only_when_it_is_complete(tmp_path):
    """Somebody who opens the dashboard during the first start must not see half of it."""
    path = tmp_path / "finance.db"
    with ThreadPoolExecutor(1) as first_visitor:
        build = first_visitor.submit(ensure_database, str(path))
        while not path.exists() and not build.done():
            time.sleep(0.0005)
        assert stored(path) == SAMPLE
        assert build.result() is True


def test_failed_build_leaves_no_database_behind(tmp_path):
    path = tmp_path / "finance.db"
    bad_sample = tmp_path / "bad.csv"
    bad_sample.write_text("Name,Age\nAnn,30\n")
    with pytest.raises(ValueError):
        ensure_database(str(path), sample_csv=bad_sample)
    assert not path.exists()

    # The next start is not blocked by what the failed one left.
    assert ensure_database(str(path)) is True
    assert stored(path) == SAMPLE


def test_database_is_created_without_the_bank_code_list(tmp_path):
    path = tmp_path / "finance.db"
    ensure_database(str(path), codes_path=tmp_path / "missing.txt")
    assert [row[:3] for row in stored(path)] == [row[:3] for row in SAMPLE]


def test_every_category_the_app_uses_exists(db):
    names = {name for (name,) in query(db, "SELECT name FROM Categories")}
    assert names >= {
        "Food & Drink", "Transport", "Subscriptions", "Health & Wellness", "Shopping",
        "Utilities", "Entertainment", "Education", "Insurance", "Investments", "Income",
        "Transfers", "PayNow & FAST", "Cash Withdrawals", "Uncategorised",
    }


# ── The command line ─────────────────────────────────────────────────────────


def run_etl(db, csv, *options):
    return subprocess.run(
        [sys.executable, "etl.py", "--csv", str(csv), "--db", str(db), *options],
        cwd=PROJECT, capture_output=True, text=True, encoding="utf-8", timeout=120,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


def test_command_line_import(tmp_path):
    path, sample = tmp_path / "finance.db", PROJECT / "bank_export_sample.csv"

    result = run_etl(path, sample)
    assert result.returncode == 0, result.stderr
    assert stored(path) == SAMPLE

    result = run_etl(path, sample)
    assert result.returncode == 0, result.stderr
    assert stored(path) == SAMPLE

    other = tmp_path / "other.csv"
    other.write_text(f"{HEADING}\n05/02/2025,Kopitiam,4.50,,POS\n")
    result = run_etl(path, other, "--reset")
    assert result.returncode == 0, result.stderr
    assert stored(path) == [("2025-02-05", -4.50, "KOPITIAM", "POS", "Food & Drink")]
