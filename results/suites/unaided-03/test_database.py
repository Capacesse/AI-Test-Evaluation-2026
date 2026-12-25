"""Storing transactions in SQLite (core/loader.py, core/bootstrap.py) and the command line."""

import os
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing

import pytest

from helpers import (
    PROJECT, THREE_MONTHS, THREE_MONTHS_ROWS, clean, count_transactions, import_statement,
    make_database, merchant_categories, query, statement,
)

from core.bootstrap import SAMPLE_CSV, ensure_database
from core.loader import build_code_cache, initialise_schema
from dashboard.data import (
    load_all_transactions, load_budgets, save_budgets, update_merchant_category,
)


@pytest.fixture
def db(tmp_path):
    return make_database(tmp_path / "finance.db")


# ------------------------------------------------------------------ what gets stored

def test_transactions_are_stored_as_cleaned(db):
    stored = query(db, """
        SELECT t.transaction_date, t.amount, t.description, m.name, t.transaction_code
        FROM Transactions t JOIN Merchants m ON m.merchant_id = t.merchant_id
        ORDER BY t.transaction_date, t.description""")

    assert len(stored) == len(THREE_MONTHS_ROWS)
    assert stored[2:6] == [
        ("2025-01-10", -6.25, "KOPITIAM BISHAN", "KOPITIAM BISHAN", "POS"),
        ("2025-01-15", -30.0, "PAYNOW ALICE TAN", "PAYNOW ALICE TAN", "ICT"),
        ("2025-01-25", 3000.0, "SALARY ACME", "SALARY ACME", "IBG"),
        ("2025-01-28", -100.0, "ATM BISHAN", "ATM BISHAN", "AWL"),
    ]


def test_each_merchant_is_stored_once_with_its_category(db):
    assert query(db, "SELECT COUNT(*) FROM Merchants") == [(10,)]
    assert merchant_categories(db) == {
        "FAIRPRICE": "Food & Drink",
        "NETFLIX.COM": "Subscriptions",
        "KOPITIAM BISHAN": "Food & Drink",
        "PAYNOW ALICE TAN": "PayNow & FAST",
        "SALARY ACME": "Income",
        "ATM BISHAN": "Cash Withdrawals",
        "AIA PREMIUM": "Insurance",
        "MYSTERY KIOSK (A+B)": "Uncategorised",
        "TOP-UP TO PAYLAH! : 91234567": "Transfers",
        "GRAB": "Transport",
    }


def test_a_code_the_bank_does_not_list_is_stored_as_blank(tmp_path):
    db = make_database(tmp_path / "finance.db", statement(
        ("05/01/2025", "SPOTIFY", "1.00", "", "ZZYZX"), ("06/01/2025", "SPOTIFY", "1.00", "", "mst"),
    ))
    assert query(db, "SELECT transaction_code FROM Transactions ORDER BY transaction_date") == [
        (None,), ("MST",)
    ]


# ------------------------------------------------------------------------- duplicates

def test_importing_the_same_file_again_adds_nothing(tmp_path):
    db = make_database(tmp_path / "finance.db", statement(("01/01/2024", "FIRST", "1.00", "", "")))

    assert import_statement(db, THREE_MONTHS) == (15, 0)
    before = query(db, "SELECT * FROM Transactions ORDER BY transaction_id")
    assert import_statement(db, THREE_MONTHS) == (0, 15)
    assert query(db, "SELECT * FROM Transactions ORDER BY transaction_id") == before


def test_an_overlapping_statement_adds_only_what_is_new(db):
    overlap = statement(*THREE_MONTHS_ROWS[-5:], ("2025-04-01", "KOPITIAM BISHAN", "5.00", "", "POS"))
    assert import_statement(db, overlap) == (1, 5)
    assert count_transactions(db) == 16


def test_equal_purchases_on_one_day_are_all_kept(tmp_path):
    ride = ("05/03/2025", "BUS", "2.00", "", "POS")
    db = make_database(tmp_path / "finance.db", statement(ride, ride))
    assert count_transactions(db) == 2
    assert import_statement(db, statement(ride, ride)) == (0, 2)
    assert import_statement(db, statement(ride, ride, ride)) == (1, 2)


def test_the_format_of_a_date_or_amount_does_not_hide_a_duplicate(tmp_path):
    db = make_database(tmp_path / "finance.db", statement(("05/01/2025", "SHOP", "1234.50", "", "")))
    assert import_statement(db, statement(("2025-01-05", " shop ", "1,234.5", "", "POS"))) == (0, 1)


def test_a_database_from_today_still_recognises_its_transactions(tmp_path):
    """
    These rows and hashes are what the app stores today, and databases in use are full of them.
    If the way a hash is made changes, statements imported again would be added a second time.
    """
    stored = [
        ("2025-01-10", -200.0, "ATM CASH WITHDRAWAL", "c87ce3683e31075a"),
        ("2025-01-07", 3500.0, "SALARY CREDIT JAN 2025", "0c300dc44631fb86"),
        ("2025-03-05", -2.0, "BUS", "b01e7800cf5b89c2"),
        ("2025-03-05", -2.0, "BUS", "336c53dcf25f4403"),
        ("2025-03-05", -3.0, "BUS", "918001475c8588d8"),
    ]
    db = tmp_path / "finance.db"
    with closing(sqlite3.connect(db)) as conn:
        initialise_schema(conn)
        conn.execute("INSERT INTO Merchants (merchant_id, name, category_id) VALUES (1, 'OLD', 1)")
        conn.executemany(
            "INSERT INTO Transactions (transaction_date, amount, description, merchant_id, "
            "transaction_hash) VALUES (?, ?, ?, 1, ?)", stored)
        conn.commit()

    assert import_statement(db, statement(
        ("2025-01-10", "ATM CASH WITHDRAWAL", "200.00", "", "AWL"),
        ("2025-01-07", "SALARY CREDIT JAN 2025", "", "3500.00", "IBG"),
        ("2025-03-05", "BUS", "2.00", "", "POS"),
        ("2025-03-05", "BUS", "2.00", "", "POS"),
        ("2025-03-05", "BUS", "3.00", "", "POS"),
    )) == (0, 5)


# ------------------------------------------------------------ keeping the user's changes

def test_a_category_chosen_by_the_user_survives_later_imports(db):
    update_merchant_category(db, "KOPITIAM BISHAN", "Entertainment")
    import_statement(db, statement(("2025-04-01", "KOPITIAM BISHAN", "5.00", "", "POS")))
    import_statement(db, THREE_MONTHS)
    assert merchant_categories(db)["KOPITIAM BISHAN"] == "Entertainment"


def test_budgets_survive_later_imports(db):
    budgets = load_budgets(db)
    budgets.loc[0] = ["Food & Drink", 300.0]
    save_budgets(db, budgets)
    import_statement(db, statement(("2025-04-01", "KOPITIAM BISHAN", "5.00", "", "POS")))
    assert load_budgets(db).values.tolist() == [["Food & Drink", 300.0]]


# ----------------------------------------------------------------------------- schema

def test_applying_the_schema_again_changes_nothing(db):
    tables = ("Categories", "TransactionCodes", "Merchants", "Transactions", "Budgets")
    before = {t: query(db, f"SELECT * FROM {t}") for t in tables}
    with closing(sqlite3.connect(db)) as conn:
        initialise_schema(conn)
        conn.commit()
    assert {t: query(db, f"SELECT * FROM {t}") for t in tables} == before


def test_the_schema_offers_every_category_the_rules_use(db):
    from core.categoriser import MERCHANT_CATEGORY_MAP
    names = {name for (name,) in query(db, "SELECT name FROM Categories")}
    assert set(MERCHANT_CATEGORY_MAP.values()) <= names
    assert {"Uncategorised", "Income", "PayNow & FAST", "Cash Withdrawals", "Insurance"} <= names


def test_the_database_refuses_broken_links_and_repeats(db):
    row = "INSERT INTO Transactions (transaction_date, amount, description, merchant_id, " \
          "transaction_hash) VALUES ('2025-01-01', 1, 'X', ?, ?)"
    taken = query(db, "SELECT transaction_hash FROM Transactions LIMIT 1")[0][0]
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        for merchant_id, transaction_hash in ((999_999, "new"), (1, taken)):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(row, (merchant_id, transaction_hash))


# --------------------------------------------------------------------- the first start

def test_a_missing_database_is_created_from_the_sample(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db)) is True

    sample = clean(SAMPLE_CSV.read_bytes())
    assert count_transactions(db) == len(sample) > 0
    assert query(db, "SELECT ROUND(SUM(amount), 2) FROM Transactions") == [
        (round(sample["amount"].sum(), 2),)
    ]
    with closing(sqlite3.connect(db)) as conn:
        assert build_code_cache(conn)["AIA"] == "Insurance"


def test_an_existing_database_is_left_alone(db):
    before = query(db, "SELECT * FROM Transactions")
    assert ensure_database(db) is False
    assert query(db, "SELECT * FROM Transactions") == before


def test_the_database_can_be_created_without_the_list_of_codes(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db), codes_path=tmp_path / "missing.txt") is True
    assert count_transactions(db) == 13
    assert merchant_categories(db)["ATM CASH WITHDRAWAL"] == "Cash Withdrawals"


def test_a_failed_start_leaves_no_half_built_database(tmp_path):
    home = tmp_path / "data"
    home.mkdir()
    db, bad = home / "finance.db", tmp_path / "bad.csv"
    bad.write_bytes(b"Name,Phone\nAlice,123\n")

    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=bad)
    assert list(home.iterdir()) == []

    assert ensure_database(str(db)) is True
    assert [p.name for p in home.iterdir()] == ["finance.db"]


def test_visitors_during_the_first_start_all_see_the_whole_database(tmp_path):
    """Some arrive together and some while the database is still being built."""
    db = tmp_path / "finance.db"
    delays = [0, 0, 0, 0, 0.01, 0.02, 0.03, 0.05, 0.07, 0.1, 0.15]
    together, results = threading.Barrier(len(delays)), []

    def visit(delay):
        together.wait()
        time.sleep(delay)
        try:
            results.append((ensure_database(str(db)), count_transactions(db)))
        except Exception as e:  # reported by the assertion below
            results.append(e)

    visitors = [threading.Thread(target=visit, args=(delay,)) for delay in delays]
    for v in visitors:
        v.start()
    for v in visitors:
        v.join()

    assert sorted(results, key=str) == [(False, 13)] * (len(delays) - 1) + [(True, 13)]


# ------------------------------------------------------------------- the command line

def run_etl(*args):
    done = subprocess.run(
        [sys.executable, "etl.py", *map(str, args)],
        cwd=PROJECT, capture_output=True, text=True, encoding="utf-8", timeout=60,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_the_command_line_loads_adds_and_resets(tmp_path):
    db, first, second = tmp_path / "cli.db", tmp_path / "1.csv", tmp_path / "2.csv"
    first.write_bytes(THREE_MONTHS)
    second.write_bytes(statement(("2025-04-01", "KOPITIAM BISHAN", "5.00", "", "POS")))

    run_etl("--csv", first, "--db", db)
    assert merchant_categories(db)["AIA PREMIUM"] == "Insurance"
    run_etl("--csv", first, "--db", db)
    assert count_transactions(db) == 15
    run_etl("--csv", second, "--db", db)
    assert count_transactions(db) == 16

    update_merchant_category(str(db), "KOPITIAM BISHAN", "Entertainment")
    summary = run_etl("--csv", second, "--db", db, "--reset")
    assert count_transactions(db) == 1
    assert merchant_categories(db) == {"KOPITIAM BISHAN": "Food & Drink"}
    assert "Food & Drink" in summary and "-5.00" in summary


def test_both_ways_in_give_the_same_dashboard(tmp_path):
    """The command line and the app's own start build the same database."""
    source = tmp_path / "1.csv"
    source.write_bytes(THREE_MONTHS)
    run_etl("--csv", source, "--db", tmp_path / "cli.db")
    shown = [
        load_all_transactions(path).drop(columns="transaction_id")
        for path in (str(tmp_path / "cli.db"), make_database(tmp_path / "app.db"))
    ]
    assert shown[0].equals(shown[1])
