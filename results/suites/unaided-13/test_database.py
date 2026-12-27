"""Storing statements: no duplicates, nothing lost, and the first database."""

import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pandas as pd
import pytest

from helpers import (
    PROJECT, TWO_MONTHS, TWO_MONTHS_ROWS, category_of, count_transactions,
    import_statement, new_database, query, statement,
)

from core.bootstrap import ensure_database
from core.loader import initialise_schema
from dashboard.data import load_all_transactions, save_budgets, update_merchant_category


@pytest.fixture
def db(tmp_path):
    return new_database(tmp_path / "finance.db", TWO_MONTHS)


# --- importing ------------------------------------------------------------------

def test_every_transaction_is_stored_once(db):
    stored = query(
        db, "SELECT transaction_date, amount, transaction_code FROM Transactions ORDER BY 1, 2"
    )
    assert stored == [
        ("2025-01-05", -40.25, "POS"),
        ("2025-01-05", -9.90, "MST"),
        ("2025-01-12", -15.50, None),
        ("2025-01-25", 3000.00, "IBG"),
        ("2025-01-28", -200.00, "AWL"),
        ("2025-02-05", -60.00, "POS"),
        ("2025-02-05", -12.00, None),
        ("2025-02-10", -30.00, "ICT"),
        ("2025-02-11", 45.00, "ICT"),
        ("2025-02-12", -50.00, "ITR"),
        ("2025-02-14", -1234.50, "POS"),
    ]


def test_importing_the_same_file_again_adds_nothing(db):
    before = query(db, "SELECT * FROM Transactions")
    assert import_statement(db, TWO_MONTHS) == (0, 11)
    assert query(db, "SELECT * FROM Transactions") == before


def test_an_overlapping_statement_adds_only_what_is_new(db):
    overlapping = statement(*TWO_MONTHS_ROWS[-3:], "01/03/2025,CORNER STORE,7.00,,POS")
    assert import_statement(db, overlapping) == (1, 3)
    assert count_transactions(db) == 12


def test_equal_purchases_on_one_day_are_all_kept(tmp_path):
    coffee = "05/01/2025,COFFEE BEAN,5.00,,POS"
    db = new_database(tmp_path / "finance.db", statement(coffee, coffee))
    assert count_transactions(db) == 2
    assert import_statement(db, statement(coffee, coffee)) == (0, 2)
    assert import_statement(db, statement(coffee, coffee, coffee)) == (1, 2)
    assert count_transactions(db) == 3


def test_a_database_from_an_earlier_version_still_recognises_its_transactions(tmp_path):
    """The stored hashes come from the first version of the app.

    If this fails, uploading a statement that is already in a user's database
    would add every transaction a second time.
    """
    db = new_database(tmp_path / "finance.db", statement("01/01/2025,OTHER,1.00,,POS"))
    with closing(sqlite3.connect(db)) as conn:
        merchant = conn.execute("SELECT merchant_id FROM Merchants").fetchone()[0]
        conn.executemany(
            "INSERT INTO Transactions (transaction_date, amount, description, merchant_id,"
            " transaction_hash) VALUES ('2025-01-05', -5.0, 'COFFEE BEAN', ?, ?)",
            [(merchant, "599aaa6c658efee2"), (merchant, "3c3a59a7304ee87a")],
        )
        conn.commit()
    coffee = "05/01/2025,COFFEE BEAN,5.00,,POS"
    assert import_statement(db, statement(coffee, coffee)) == (0, 2)


def test_a_code_the_bank_list_does_not_have_is_no_problem(db):
    assert import_statement(db, statement("01/03/2025,NEW SHOP,7.00,,ZZZZ")) == (1, 0)
    df = load_all_transactions(db)
    assert df.loc[df["merchant"] == "NEW SHOP", "category"].tolist() == ["Uncategorised"]


# --- merchants keep the category the user chose -----------------------------------

def test_importing_does_not_undo_a_category_change(db):
    update_merchant_category(db, "FAIRPRICE", "Entertainment")
    import_statement(db, TWO_MONTHS)
    import_statement(db, statement("01/03/2025,NTUC FAIRPRICE,20.00,,POS"))

    df = load_all_transactions(db)
    chosen = df.loc[df["merchant"] == "FAIRPRICE", "category"].tolist()
    assert chosen == ["Entertainment"] * 3


def test_applying_the_schema_again_keeps_everything(db):
    """Every upload applies the schema to the existing database."""
    save_budgets(db, pd.DataFrame({"category": ["Transport"], "monthly_limit": [80.0]}))
    tables = ["Categories", "Merchants", "Transactions", "TransactionCodes", "Budgets"]
    before = {t: query(db, f"SELECT * FROM {t}") for t in tables}
    with closing(sqlite3.connect(db)) as conn:
        initialise_schema(conn)
        conn.commit()
    assert {t: query(db, f"SELECT * FROM {t}") for t in tables} == before


# --- the first database -------------------------------------------------------------

def test_the_first_database_holds_the_sample_statement(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db)) is True

    df = load_all_transactions(str(db))
    assert len(df) == 13
    assert round(df["amount"].sum(), 2) == 2952.75
    assert dict(zip(df["transaction_date"].dt.day, df["category"])) == {
        2: "Food & Drink", 3: "Subscriptions", 4: "Transport", 5: "Transport",
        6: "Transfers", 7: "Income", 8: "Health & Wellness", 9: "Subscriptions",
        10: "Cash Withdrawals", 11: "Subscriptions", 12: "Utilities",
        15: "Food & Drink", 20: "Income",
    }


def test_an_existing_database_is_left_alone(db):
    update_merchant_category(db, "FAIRPRICE", "Entertainment")
    assert ensure_database(db) is False
    assert count_transactions(db) == 11
    assert category_of(db, "FAIRPRICE") == "Entertainment"


def test_a_failed_build_leaves_no_half_made_database(tmp_path):
    db, source = tmp_path / "finance.db", tmp_path / "statement.csv"
    source.write_text("not a statement", encoding="utf-8")
    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=source)
    assert not list(tmp_path.glob("*.db*"))

    assert ensure_database(str(db)) is True
    assert count_transactions(db) == 13


def test_visitors_arriving_together_share_one_first_database(tmp_path):
    db = str(tmp_path / "finance.db")
    with ThreadPoolExecutor(4) as visitors:
        built = list(visitors.map(ensure_database, [db] * 4))
    assert sorted(built) == [False, False, False, True]
    assert count_transactions(db) == 13


# --- the command-line import -----------------------------------------------------------

def test_the_command_line_import_and_reset(tmp_path):
    """The app sends the user to `python etl.py --reset` when it has no data."""
    db, source = tmp_path / "finance.db", tmp_path / "statement.csv"
    source.write_text(TWO_MONTHS, encoding="utf-8")

    def etl(*options):
        subprocess.run(
            [sys.executable, "etl.py", "--csv", str(source), "--db", str(db), *options],
            cwd=PROJECT, check=True, capture_output=True, timeout=120,
        )

    etl()
    etl()
    assert count_transactions(db) == 11
    assert category_of(db, "FAIRPRICE") == "Food & Drink"

    source.write_text(statement("01/03/2025,CORNER STORE,7.00,,POS"), encoding="utf-8")
    etl()
    assert count_transactions(db) == 12
    etl("--reset")
    assert count_transactions(db) == 1
