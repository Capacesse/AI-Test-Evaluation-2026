"""Storing transactions (core/loader.py) and creating the database (core/bootstrap.py)."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from helpers import PROJECT, SAMPLE, THREE_MONTHS, build_database, import_statement, query, statement
from core.bootstrap import ensure_database
from dashboard.data import update_merchant_category

STORED = "SELECT transaction_date, amount, merchant, category, transaction_code FROM v_transactions_full"


@pytest.fixture
def db(tmp_path):
    return build_database(tmp_path / "finance.db", THREE_MONTHS)


def count(db) -> int:
    return query(db, "SELECT COUNT(*) FROM Transactions")[0][0]


def rows_in_sample() -> int:
    return len(SAMPLE.read_text(encoding="utf-8").splitlines()) - 1


# --- Importing ----------------------------------------------------------------

def test_transactions_are_stored_with_merchant_category_and_code(db):
    assert sorted(query(db, STORED + " WHERE transaction_date < '2025-02-01'")) == [
        ("2025-01-05", -100.0, "FAIRPRICE", "Food & Drink", "POS"),
        ("2025-01-10", -10.0, "YOUTUBE PREMIUM", "Subscriptions", "MST"),
        ("2025-01-15", 3000.0, "SALARY CREDIT JAN 2025", "Income", "IBG"),
        ("2025-01-20", -200.0, "ATM WOODLANDS", "Cash Withdrawals", "AWL"),
    ]


def test_the_description_is_stored_in_full(db):
    assert query(db, "SELECT description FROM v_transactions_full WHERE merchant = 'GRAB'") == [
        ("GRAB* GPC-000000000000 SI SGP 05FEB 5264-7110-0000-0000",)
    ]


def test_importing_the_same_file_again_adds_nothing(db):
    before = query(db, "SELECT * FROM Transactions")
    assert import_statement(db, THREE_MONTHS) == (0, 10)
    assert query(db, "SELECT * FROM Transactions") == before


def test_an_overlapping_statement_adds_only_the_new_rows(db):
    overlap = statement(
        ("2025-03-04", "Mystery Place", "15.00", "", ""),  # stored already, written differently
        ("05/03/2025", "MYSTERY PLACE", "15.00", "", ""),
        ("06/03/2025", "BRAND NEW", "1.00", "", "POS"),
    )
    assert import_statement(db, overlap) == (2, 1)
    assert count(db) == 12


def test_equal_transactions_are_all_stored_but_only_once(db):
    coffee = ("06/03/2025", "KOPITIAM", "1.80", "", "POS")
    assert import_statement(db, statement(coffee, coffee)) == (2, 0)
    assert import_statement(db, statement(coffee, coffee)) == (0, 2)
    assert import_statement(db, statement(coffee, coffee, coffee)) == (1, 2)


def test_purchases_at_one_place_on_one_day_are_told_apart_by_amount(db):
    kopi, laksa = ("06/03/2025", "KOPITIAM", "1.80", "", "POS"), ("06/03/2025", "KOPITIAM", "6.50", "", "POS")
    assert import_statement(db, statement(kopi, laksa)) == (2, 0)
    # A later statement that starts in the middle of that day.
    assert import_statement(db, statement(laksa)) == (0, 1)


def test_a_code_the_bank_does_not_list_is_stored_as_blank(db):
    import_statement(db, statement(("06/03/2025", "SPOTIFY", "9.99", "", "ZZZZ")))
    assert query(db, STORED + " WHERE transaction_date = '2025-03-06'") == [
        ("2025-03-06", -9.99, "SPOTIFY", "Subscriptions", None)
    ]


def test_an_import_keeps_a_category_the_user_chose(db):
    update_merchant_category(db, "FAIRPRICE", "Shopping")
    import_statement(db, statement(("06/03/2025", "FAIRPRICE XTRA", "9.00", "", "POS")))
    assert query(
        db, "SELECT amount, category FROM v_transactions_full WHERE merchant = 'FAIRPRICE' ORDER BY amount"
    ) == [(-100.0, "Shopping"), (-50.0, "Shopping"), (-9.0, "Shopping")]


# --- Creating the database ----------------------------------------------------

def test_a_missing_database_is_created_from_the_sample_statement(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db)) is True

    assert count(db) == rows_in_sample() > 0
    # The bank's codes are loaded too.
    assert query(
        db,
        "SELECT name FROM TransactionCodes JOIN Categories USING (category_id) WHERE code = 'AIA'",
    ) == [("Insurance",)]
    # No half-built file is left behind.
    assert [f.name for f in tmp_path.glob("*building*")] == []


def test_an_existing_database_is_left_alone(db):
    before = query(db, STORED)
    assert ensure_database(db) is False
    assert query(db, STORED) == before


def test_visitors_arriving_together_build_it_once(tmp_path):
    db = str(tmp_path / "finance.db")
    with ThreadPoolExecutor(4) as pool:
        built = list(pool.map(ensure_database, [db] * 4))
    assert sorted(built) == [False, False, False, True]
    assert count(db) == rows_in_sample()


def test_a_failed_build_leaves_nothing_and_can_be_tried_again(tmp_path):
    db = tmp_path / "finance.db"
    bad = tmp_path / "bad.csv"
    bad.write_text("Name,Score\nAnn,3\n", encoding="utf-8")
    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=bad)
    assert [f.name for f in tmp_path.iterdir()] == ["bad.csv"]

    assert ensure_database(str(db)) is True
    assert count(db) > 0


def test_a_database_can_be_built_without_the_code_list(tmp_path):
    source = tmp_path / "source.csv"
    source.write_text(THREE_MONTHS, encoding="utf-8")
    db = tmp_path / "finance.db"
    ensure_database(str(db), sample_csv=source, codes_path=tmp_path / "missing.txt")
    assert count(db) == 10


# --- The command line ---------------------------------------------------------

def test_the_command_line_imports_a_statement_and_can_start_over(tmp_path):
    source = tmp_path / "statement.csv"
    source.write_text(THREE_MONTHS, encoding="utf-8")
    db = tmp_path / "finance.db"

    def etl(csv_file, *options):
        subprocess.run(
            [sys.executable, "etl.py", "--csv", str(csv_file), "--db", str(db), *options],
            cwd=PROJECT, env={**os.environ, "PYTHONUTF8": "1"}, check=True, capture_output=True, timeout=120,
        )

    etl(source)
    assert count(db) == 10
    etl(source)
    assert count(db) == 10
    etl(SAMPLE, "--reset")
    assert count(db) == rows_in_sample()
