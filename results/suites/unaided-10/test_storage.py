"""Storing transactions: no duplicates, nothing lost, and a first database from the sample."""

import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pandas as pd
import pytest

from helpers import (
    PROJECT, SAMPLE_CSV, TWO_MONTHS, import_statement, make_db, statement, stored,
)

from core.bootstrap import ensure_database
from dashboard.data import load_budgets, save_budgets, update_merchant_category

COFFEE = "05/01/2025,STARBUCKS,6.50,,MST"


def contents(db):
    """What is stored, in an order that does not depend on row ids."""
    df = stored(db)
    return sorted(
        zip(df["transaction_date"].dt.strftime("%Y-%m-%d"), df["amount"], df["description"], df["category"])
    )


# --- Importing more than once ------------------------------------------------


def test_importing_the_same_file_again_adds_nothing(tmp_path):
    db = make_db(tmp_path / "finance.db", TWO_MONTHS)
    before = contents(db)
    assert len(before) == 11
    assert import_statement(db, TWO_MONTHS) == (0, 11)
    assert contents(db) == before


def test_same_file_again_adds_nothing_when_dates_and_amounts_are_written_differently(tmp_path):
    db = make_db(tmp_path / "finance.db", statement('05/01/2025,RENT,"1,200.00",,POS'))
    assert import_statement(db, statement("2025-01-05,RENT,1200,,POS")) == (0, 1)


def test_an_overlapping_statement_adds_only_what_is_new(tmp_path):
    db = make_db(tmp_path / "finance.db", statement(COFFEE, "06/01/2025,GRAB,20.00,,MST"))
    later = statement("06/01/2025,GRAB,20.00,,MST", "07/01/2025,GRAB,21.00,,MST")
    assert import_statement(db, later) == (1, 1)
    assert [row[0] for row in contents(db)] == ["2025-01-05", "2025-01-06", "2025-01-07"]


def test_two_identical_purchases_in_one_file_are_both_kept(tmp_path):
    twice = statement(COFFEE, COFFEE)
    db = make_db(tmp_path / "finance.db", twice)
    assert stored(db)["amount"].tolist() == [-6.5, -6.5]
    assert import_statement(db, twice) == (0, 2)


@pytest.mark.parametrize(
    "other",
    [
        "06/01/2025,STARBUCKS,6.50,,MST",  # another day
        "05/01/2025,STARBUCKS,6.51,,MST",  # another amount
        "05/01/2025,STARBUCKS,,6.50,MST",  # a refund
        "05/01/2025,STARBUCKS BUGIS,6.50,,MST",  # another description
    ],
)
def test_transactions_that_differ_are_not_taken_for_duplicates(tmp_path, other):
    db = make_db(tmp_path / "finance.db", statement(COFFEE))
    assert import_statement(db, statement(other)) == (1, 0)
    assert len(stored(db)) == 2


def test_details_are_stored_as_they_were_read(tmp_path):
    db = make_db(tmp_path / "finance.db", statement('05/01/2025,STARBUCKS #12,"1,234.56",,MST'))
    row = stored(db).iloc[0]
    assert row["transaction_date"].strftime("%Y-%m-%d") == "2025-01-05"
    assert row["amount"] == pytest.approx(-1234.56)
    assert row["description"] == "STARBUCKS #12"
    assert row["merchant"] == "STARBUCKS"
    assert row["transaction_code"] == "MST"


def test_a_code_the_bank_list_does_not_have_does_not_block_the_import(tmp_path):
    db = make_db(tmp_path / "finance.db", statement(COFFEE))
    assert import_statement(db, statement("06/01/2025,STARBUCKS,6.50,,NEWCODE")) == (1, 0)


def test_a_category_chosen_by_the_owner_survives_the_next_import(tmp_path):
    db = make_db(tmp_path / "finance.db", statement(COFFEE))
    update_merchant_category(db, "STARBUCKS", "Entertainment")
    import_statement(db, statement(COFFEE, "09/01/2025,STARBUCKS,7.00,,MST"))
    assert stored(db)["category"].tolist() == ["Entertainment", "Entertainment"]


def test_an_import_keeps_the_budgets(tmp_path):
    db = make_db(tmp_path / "finance.db", statement(COFFEE))
    save_budgets(db, pd.DataFrame({"category": ["Transport"], "monthly_limit": [80.0]}))
    import_statement(db, statement("09/01/2025,STARBUCKS,7.00,,MST"))
    assert load_budgets(db).values.tolist() == [["Transport", 80.0]]


# --- The first database ------------------------------------------------------


def test_first_start_builds_a_database_from_the_sample(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db)) is True
    df = stored(db).sort_values("transaction_date")
    assert dict(zip(df["transaction_date"].dt.strftime("%m-%d"), df["category"])) == {
        "01-02": "Food & Drink",
        "01-03": "Subscriptions",
        "01-04": "Transport",
        "01-05": "Transport",
        "01-06": "Transfers",
        "01-07": "Income",
        "01-08": "Health & Wellness",
        "01-09": "Subscriptions",
        "01-10": "Cash Withdrawals",
        "01-11": "Subscriptions",
        "01-12": "Utilities",
        "01-15": "Food & Drink",
        "01-20": "Income",
    }
    assert df["amount"].sum() == pytest.approx(2952.75)


def test_an_existing_database_is_left_alone(tmp_path):
    db = make_db(tmp_path / "finance.db", statement(COFFEE))
    before = contents(db)
    assert ensure_database(db) is False
    assert contents(db) == before


def test_a_failed_first_build_leaves_nothing_behind(tmp_path):
    db = tmp_path / "finance.db"
    broken = tmp_path / "broken.csv"
    broken.write_text("Name,Colour\nApple,Red\n")
    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=broken)
    assert not db.exists()
    assert ensure_database(str(db)) is True
    assert len(stored(db)) == 13


def test_pages_opened_during_the_first_build_all_see_the_whole_sample(tmp_path):
    db = tmp_path / "finance.db"

    def open_page(n):
        time.sleep(n * 0.01)  # spread over the time that a build takes
        built = ensure_database(str(db))
        with closing(sqlite3.connect(db)) as conn:
            return built, conn.execute("SELECT COUNT(*) FROM Transactions").fetchone()[0]

    with ThreadPoolExecutor(16) as pages:
        results = list(pages.map(open_page, range(16)))
    assert [count for _, count in results] == [13] * 16
    assert [built for built, _ in results].count(True) == 1


# --- The command line --------------------------------------------------------


def run_etl(db, csv, *options):
    result = subprocess.run(
        [sys.executable, "etl.py", "--csv", str(csv), "--db", str(db), *options],
        cwd=PROJECT, capture_output=True, text=True, encoding="utf-8",
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_etl_imports_a_file_once_and_reset_starts_again(tmp_path):
    db, first, second = (tmp_path / name for name in ("finance.db", "first.csv", "second.csv"))
    first.write_text(SAMPLE_CSV.read_text())
    second.write_text(statement(COFFEE))

    run_etl(db, first)
    run_etl(db, first)
    assert len(stored(db)) == 13

    run_etl(db, second)
    assert len(stored(db)) == 14

    run_etl(db, second, "--reset")
    assert [row[2:] for row in contents(db)] == [("STARBUCKS", "Food & Drink")]
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
