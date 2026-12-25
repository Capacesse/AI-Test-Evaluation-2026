"""Storing transactions: core/loader.py, core/bootstrap.py, core/schema.sql and etl.py."""

import csv
import os
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from io import BytesIO
from pathlib import Path

import pytest

from core.bootstrap import ensure_database
from core.loader import build_code_cache, initialise_schema, load_transactions
from core.transformer import extract, transform
from dashboard.data import load_all_transactions, load_budgets, save_budgets, update_merchant_category

PROJECT = Path(__file__).resolve().parent.parent
SAMPLE = PROJECT / "bank_export_sample.csv"
HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"


def import_rows(db: str, *rows: str) -> tuple[int, int]:
    """Import a statement as the upload button does. Returns (inserted, skipped)."""
    table = transform(extract(BytesIO("\n".join([HEADING, *rows]).encode())))
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        initialise_schema(conn)
        counts = load_transactions(conn, table, build_code_cache(conn))
        conn.commit()
    return counts


def query(db: str, sql: str) -> list[tuple]:
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute(sql).fetchall()


def stored(db: str) -> list[tuple]:
    """(date, amount, merchant, category) of each transaction, in the order imported."""
    return query(
        db,
        """SELECT t.transaction_date, t.amount, m.name, c.name
           FROM Transactions t JOIN Merchants m USING (merchant_id) JOIN Categories c USING (category_id)
           ORDER BY t.transaction_id""",
    )


@pytest.fixture
def db(tmp_path) -> str:
    """A database with the bank's code list and no transactions."""
    path = str(tmp_path / "finance.db")
    ensure_database(path)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("DELETE FROM Transactions")
        conn.execute("DELETE FROM Merchants")
        conn.commit()
    return path


# --- the first start ---------------------------------------------------------


def test_the_first_start_loads_every_row_of_the_sample(tmp_path):
    db = str(tmp_path / "finance.db")
    assert ensure_database(db) is True

    with open(SAMPLE, newline="", encoding="utf-8") as f:
        expected = [
            (r["Transaction Date"], float(r["Deposit Amount"] or 0) - float(r["Withdrawal Amount"] or 0))
            for r in csv.DictReader(f)
        ]
    assert expected, "the sample statement is empty"
    assert [(date, amount) for date, amount, _, _ in stored(db)] == expected


def test_the_sample_is_sorted_into_the_right_categories(tmp_path):
    db = str(tmp_path / "finance.db")
    ensure_database(db)
    assert {merchant: category for _, _, merchant, category in stored(db)} == {
        "FAIRPRICE": "Food & Drink",
        "FOOD PANDA": "Food & Drink",
        "SPOTIFY P1D2E3F4": "Subscriptions",
        "NETFLIX.COM": "Subscriptions",
        "YOUTUBE PREMIUM": "Subscriptions",
        "COMFORT DELGRO TAXI": "Transport",
        "GRAB": "Transport",
        "WATSONS": "Health & Wellness",
        "SINGAPORE POWER SERVICES": "Utilities",
        "ATM CASH WITHDRAWAL": "Cash Withdrawals",
        "TOP-UP TO PAYLAH! : 91234567 TF000000000": "Transfers",
        "SALARY CREDIT JAN 2025": "Income",
        "INTEREST CREDIT": "Income",
    }


def test_an_existing_database_is_left_alone(tmp_path):
    db = str(tmp_path / "finance.db")
    ensure_database(db)
    import_rows(db, "05/03/2025,CORNER SHOP,5.00,,POS")
    before = stored(db)
    assert ensure_database(db) is False
    assert stored(db) == before


def test_a_failed_first_start_leaves_nothing_behind_and_can_be_repeated(tmp_path):
    db = str(tmp_path / "finance.db")
    broken = tmp_path / "broken.csv"
    broken.write_text("name,age\nAnn,30\n")
    with pytest.raises(ValueError):
        ensure_database(db, sample_csv=broken)
    assert [p.name for p in tmp_path.iterdir()] == ["broken.csv"]

    assert ensure_database(db) is True
    assert stored(db)


def test_the_app_starts_without_the_bank_code_list(tmp_path):
    db = str(tmp_path / "finance.db")
    ensure_database(db, codes_path=tmp_path / "missing.txt")
    categories = {merchant: category for _, _, merchant, category in stored(db)}
    assert categories["NETFLIX.COM"] == "Subscriptions"
    assert categories["ATM CASH WITHDRAWAL"] == "Cash Withdrawals"


def test_visitors_who_arrive_together_share_one_first_start(tmp_path):
    db = str(tmp_path / "finance.db")
    together, results = threading.Barrier(6), []

    def visit():
        together.wait()
        try:
            results.append(ensure_database(db))
        except Exception as error:  # reported by the assertion below
            results.append(error)

    visitors = [threading.Thread(target=visit) for _ in range(6)]
    for v in visitors:
        v.start()
    for v in visitors:
        v.join()

    assert sorted(map(str, results)) == ["False"] * 5 + ["True"]
    assert [p.name for p in tmp_path.iterdir()] == ["finance.db"]
    assert len(stored(db)) == len(transform(extract(str(SAMPLE))))


# --- importing ---------------------------------------------------------------


def test_imported_transactions_keep_their_details(db):
    assert import_rows(
        db,
        "05/01/2025,FAIRPRICE XTRA JURONG SI SGP 02JAN 5264-7110-0000-0000,45.30,,POS",
        '07/01/2025,SALARY CREDIT,,"3,500.00",IBG',
    ) == (2, 0)
    assert stored(db) == [
        ("2025-01-05", -45.30, "FAIRPRICE", "Food & Drink"),
        ("2025-01-07", 3500.00, "SALARY CREDIT", "Income"),
    ]
    assert query(db, "SELECT description, transaction_code FROM Transactions ORDER BY 1") == [
        ("FAIRPRICE XTRA JURONG SI SGP 02JAN 5264-7110-0000-0000", "POS"),
        ("SALARY CREDIT", "IBG"),
    ]


def test_importing_the_same_file_again_adds_nothing(db):
    rows = ["05/01/2025,FAIRPRICE,45.30,,POS", "06/01/2025,GRAB,18.50,,", "07/01/2025,PAY,,3500.00,IBG"]
    assert import_rows(db, *rows) == (3, 0)
    before = stored(db)
    assert import_rows(db, *rows) == (0, 3)
    assert stored(db) == before


def test_an_overlapping_statement_adds_only_its_new_transactions(db):
    import_rows(db, "05/01/2025,FAIRPRICE,45.30,,POS", "06/01/2025,GRAB,18.50,,")
    assert import_rows(db, "06/01/2025,GRAB,18.50,,", "08/01/2025,GRAB,12.00,,") == (1, 1)
    assert [amount for _, amount, _, _ in stored(db)] == [-45.30, -18.50, -12.00]


def test_two_identical_purchases_on_one_day_are_both_kept(db):
    coffee = "05/01/2025,KOPITIAM,3.50,,POS"
    assert import_rows(db, coffee, coffee) == (2, 0)
    assert import_rows(db, coffee, coffee) == (0, 2)
    assert import_rows(db, coffee, coffee, coffee) == (1, 2)
    assert len(stored(db)) == 3


def test_statements_imported_by_earlier_versions_are_still_recognised(db):
    """A stored fingerprint decides whether a transaction is already there. If the way it is
    worked out ever changes, old statements are added a second time to existing databases."""
    import_rows(db, "05/01/2025,SHOP,1.00,,POS", "05/01/2025,SHOP,1.00,,POS", "06/01/2025,SALARY CREDIT,,3000.00,")
    assert query(db, "SELECT transaction_hash FROM Transactions ORDER BY transaction_id") == [
        ("474577e89a8295b1",), ("292d88f2523ff88f",), ("d31e586af6f2992f",),
    ]


def test_a_code_the_bank_list_lacks_does_not_stop_the_import(db):
    assert import_rows(db, "05/01/2025,SPOTIFY,9.90,,ZZZ9", "05/01/2025,QWERTY TRADING,5.00,,ZZZ9") == (2, 0)
    assert [(m, c) for _, _, m, c in stored(db)] == [
        ("SPOTIFY", "Subscriptions"),
        ("QWERTY TRADING", "Uncategorised"),
    ]


def test_a_category_chosen_by_the_user_applies_to_later_imports(db):
    import_rows(db, "05/01/2025,SPOTIFY,9.90,,MST")
    update_merchant_category(db, "SPOTIFY", "Entertainment")
    import_rows(db, "05/02/2025,SPOTIFY,9.90,,MST")
    assert [c for _, _, _, c in stored(db)] == ["Entertainment", "Entertainment"]


def test_an_import_keeps_saved_budgets(db):
    budgets = load_budgets(db)
    budgets.loc[0] = ["Food & Drink", 400.0]
    save_budgets(db, budgets)
    import_rows(db, "05/01/2025,FAIRPRICE,45.30,,POS")
    assert load_budgets(db).to_dict("records") == [{"category": "Food & Drink", "monthly_limit": 400.0}]


def test_the_full_view_in_the_schema_lists_every_transaction(db):
    """SQLite does not notice a broken view until somebody reads it."""
    import_rows(db, "05/01/2025,SPOTIFY,9.90,,MST", "06/01/2025,GRAB,18.50,,")
    assert query(
        db,
        """SELECT transaction_date, amount, merchant, category, transaction_code, code_description
           FROM v_transactions_full ORDER BY transaction_date""",
    ) == [
        ("2025-01-05", -9.90, "SPOTIFY", "Subscriptions", "MST", "Debit Card Transaction"),
        ("2025-01-06", -18.50, "GRAB", "Transport", None, None),
    ]


# --- python etl.py -----------------------------------------------------------


def run_etl(*args) -> None:
    done = subprocess.run(
        [sys.executable, "etl.py", *map(str, args)],
        cwd=PROJECT, env={**os.environ, "PYTHONUTF8": "1"},
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert done.returncode == 0, done.stderr


def test_the_command_line_import_adds_once_and_reset_starts_over(tmp_path):
    db, export = tmp_path / "finance.db", tmp_path / "export.csv"
    export.write_text(f"{HEADING}\n05/01/2025,BILL,80.00,,AIA\n06/01/2025,CORNER SHOP,5.00,,POS\n")
    mine = [("2025-01-05", -80.00, "BILL", "Insurance"), ("2025-01-06", -5.00, "CORNER SHOP", "Shopping")]

    run_etl("--csv", SAMPLE, "--db", db)
    sample = stored(db)
    run_etl("--csv", export, "--db", db)
    run_etl("--csv", export, "--db", db)
    assert stored(db) == sample + mine

    run_etl("--csv", export, "--db", db, "--reset")
    assert stored(db) == mine
    assert len(load_all_transactions(str(db))) == 2
