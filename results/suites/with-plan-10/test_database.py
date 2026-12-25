"""
Test plan 5 and 7: changing a merchant's category, and creating the database
on first start (the data code; no browser).
"""

import sqlite3
import subprocess
import sys
import threading

import pandas as pd
import pytest

# helpers comes first: it makes the app's own code importable.
from helpers import (
    PROJECT, SAMPLE_CSV, categories_of, contents, import_statement, new_database,
    query, statement, stored,
)
from core.bootstrap import ensure_database
from dashboard.data import (
    load_all_transactions, load_budgets, save_budgets, update_merchant_category,
)

# ── changing a merchant's category ────────────────────────────────────────────

VISITS = statement(
    "05/01/2025,KOPITIAM,4.00,,POS", "06/02/2025,KOPITIAM,5.00,,MST",
    "07/02/2025,KOPITIAM BUGIS,6.00,,POS", "08/02/2025,MCDONALD'S,7.00,,POS",
)


@pytest.fixture
def db(tmp_path):
    return new_database(tmp_path, VISITS)


def test_a_change_moves_every_transaction_of_that_merchant_and_no_other(db):
    update_merchant_category(db, "KOPITIAM", "Entertainment")
    assert categories_of(db) == {
        "KOPITIAM": ["Entertainment", "Entertainment"],
        "KOPITIAM BUGIS": ["Food & Drink"], "MCDONALD'S": ["Food & Drink"],
    }


def test_a_change_shows_at_once(db):
    # The first read is remembered for a minute. A change must not wait for that.
    assert "Entertainment" not in set(load_all_transactions(db)["category"])
    update_merchant_category(db, "KOPITIAM", "Entertainment")
    assert "Entertainment" in set(load_all_transactions(db)["category"])


def test_a_change_leaves_dates_and_amounts_alone(db):
    before = contents(db)["transactions"]
    update_merchant_category(db, "KOPITIAM", "Entertainment")
    assert contents(db)["transactions"] == before


def test_a_name_with_an_apostrophe_can_be_changed(db):
    update_merchant_category(db, "MCDONALD'S", "Entertainment")
    assert categories_of(db)["MCDONALD'S"] == ["Entertainment"]


@pytest.mark.parametrize(
    "merchant, category", [("KOPITIAM", "No Such Category"), ("NOBODY", "Shopping")]
)
def test_an_unknown_category_or_merchant_changes_nothing(db, merchant, category):
    before = contents(db)
    update_merchant_category(db, merchant, category)
    assert contents(db) == before


def test_a_later_import_keeps_the_chosen_category(db):
    update_merchant_category(db, "KOPITIAM", "Entertainment")
    import_statement(db, statement("09/03/2025,KOPITIAM,8.00,,POS"))
    assert categories_of(db)["KOPITIAM"] == ["Entertainment"] * 3


def test_a_person_can_be_given_a_category_of_their_own(tmp_path):
    db = new_database(tmp_path, statement(
        "05/01/2025,PETER TAN,20.00,,ICT", "06/01/2025,JANE LIM,30.00,,ICT",
    ))
    update_merchant_category(db, "PETER TAN", "Food & Drink")
    assert categories_of(db) == {
        "PETER TAN": ["Food & Drink"], "JANE LIM": ["PayNow & FAST"],
    }


# ── first start ───────────────────────────────────────────────────────────────

SAMPLE_ROWS = [
    ("2025-01-02", -45.30), ("2025-01-03", -9.99), ("2025-01-04", -14.20),
    ("2025-01-05", -18.50), ("2025-01-06", -50.00), ("2025-01-07", 3500.00),
    ("2025-01-08", -23.10), ("2025-01-09", -15.98), ("2025-01-10", -200.00),
    ("2025-01-11", -3.98), ("2025-01-12", -145.00), ("2025-01-15", -22.40),
    ("2025-01-20", 1.20),
]


def test_the_first_start_creates_the_database_from_the_sample_file(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db)) is True
    assert [(date, amount) for date, amount, _ in stored(db)] == SAMPLE_ROWS
    assert load_budgets(str(db)).empty


def test_the_sample_transactions_are_in_the_right_categories(tmp_path):
    db = tmp_path / "finance.db"
    ensure_database(str(db))
    # Worked out from the rules in ABOUT.md, in the order of the sample file.
    frame = load_all_transactions(str(db)).sort_values("transaction_date")
    assert list(frame["category"]) == [
        "Food & Drink", "Subscriptions", "Transport", "Transport", "Transfers",
        "Income", "Health & Wellness", "Subscriptions", "Cash Withdrawals",
        "Subscriptions", "Utilities", "Food & Drink", "Income",
    ]


def test_starting_again_changes_nothing(tmp_path):
    db = new_database(tmp_path, VISITS)
    update_merchant_category(db, "KOPITIAM", "Entertainment")
    save_budgets(db, pd.DataFrame({"category": ["Transport"], "monthly_limit": [12.5]}))
    before = contents(db)
    assert ensure_database(db) is False
    assert ensure_database(db, sample_csv=SAMPLE_CSV) is False
    assert contents(db) == before


def test_a_failed_first_start_can_be_tried_again(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("this is not a statement\n", encoding="utf-8")
    db = tmp_path / "finance.db"
    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=bad)
    # No half-made database may be left, or the next start would use it.
    assert not db.exists()
    assert ensure_database(str(db)) is True
    assert len(stored(db)) == 13


def test_two_people_opening_the_app_at_once_create_one_database(tmp_path):
    db = tmp_path / "finance.db"
    created, together = [], threading.Barrier(4)

    def start():
        together.wait()
        created.append(ensure_database(str(db)))

    threads = [threading.Thread(target=start) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(created) == [False, False, False, True]
    assert len(stored(db)) == 13


def test_the_database_refuses_the_same_transaction_twice(tmp_path):
    db = new_database(tmp_path, VISITS)
    with pytest.raises(sqlite3.IntegrityError):
        with sqlite3.connect(db) as conn:
            conn.execute(
                "INSERT INTO Transactions (transaction_date, amount, description,"
                " merchant_id, transaction_hash) SELECT transaction_date, amount,"
                " description, merchant_id, transaction_hash FROM Transactions LIMIT 1"
            )
    conn.close()


# ── the command line import, which the app tells people to run ────────────────

def test_the_command_line_import(tmp_path):
    source, db = tmp_path / "bank.csv", tmp_path / "cli.db"

    def run(*options):
        subprocess.run(
            [sys.executable, "etl.py", "--csv", str(source), "--db", str(db), *options],
            cwd=PROJECT, check=True, capture_output=True, timeout=60,
        )

    source.write_text(VISITS, encoding="utf-8")
    run()
    assert len(stored(db)) == 4
    run()
    assert len(stored(db)) == 4
    source.write_text(statement("01/03/2025,GRAB,9.00,,"), encoding="utf-8")
    run()
    assert len(stored(db)) == 5
    run("--reset")
    assert stored(db) == [("2025-03-01", -9.00, "GRAB")]
    assert query(db, "SELECT COUNT(*) > 500 FROM TransactionCodes") == [(1,)]
