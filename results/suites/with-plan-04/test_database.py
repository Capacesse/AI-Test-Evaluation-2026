"""
Test plan 5 and 7: creating the database, reading it, and changing a category
(the data code).
"""

import sqlite3
from contextlib import closing

import pytest

from core.bootstrap import ensure_database
from core.loader import initialise_schema
from dashboard.data import (
    load_all_transactions, load_budgets, load_category_names, save_budgets, update_merchant_category,
)
from helpers import (
    THREE_MONTHS, categories_by_merchant, everything_in, import_statement, load, new_database, query,
    statement, stored,
)
from transaction_codes_loader import parse_codes_file


@pytest.fixture
def db(tmp_path):
    path = new_database(tmp_path / "test.db")
    import_statement(path, statement(*THREE_MONTHS))
    return path


# First start and later starts

def test_first_start_creates_the_sample_data(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db)) is True

    # Typed from bank_export_sample.csv.
    assert [(date, amount) for date, amount, _ in stored(db)] == [
        ("2025-01-02", -45.30), ("2025-01-03", -9.99), ("2025-01-04", -14.20), ("2025-01-05", -18.50),
        ("2025-01-06", -50.00), ("2025-01-07", 3500.00), ("2025-01-08", -23.10), ("2025-01-09", -15.98),
        ("2025-01-10", -200.00), ("2025-01-11", -3.98), ("2025-01-12", -145.00), ("2025-01-15", -22.40),
        ("2025-01-20", 1.20),
    ]
    assert categories_by_merchant(db) == {
        "FAIRPRICE": "Food & Drink", "FOOD PANDA": "Food & Drink",
        "SPOTIFY P1D2E3F4": "Subscriptions", "NETFLIX.COM": "Subscriptions", "YOUTUBE PREMIUM": "Subscriptions",
        "COMFORT DELGRO TAXI": "Transport", "GRAB": "Transport",
        "WATSONS": "Health & Wellness", "SINGAPORE POWER SERVICES": "Utilities",
        "TOP-UP TO PAYLAH! : 91234567 TF000000000": "Transfers", "ATM CASH WITHDRAWAL": "Cash Withdrawals",
        "SALARY CREDIT JAN 2025": "Income", "INTEREST CREDIT": "Income",
    }
    assert [p.name for p in tmp_path.iterdir()] == ["finance.db"]


def test_later_start_changes_nothing(db):
    update_merchant_category(db, "GRAB", "Entertainment")
    before = everything_in(db)
    assert ensure_database(db) is False
    assert everything_in(db) == before


def test_failed_first_start_leaves_nothing_behind(tmp_path):
    """A half-built database would be taken for a finished one next time."""
    folder = tmp_path / "data"
    folder.mkdir()
    broken = tmp_path / "broken.csv"
    broken.write_text("Name,Age\nAlice,30\n")
    with pytest.raises(ValueError):
        ensure_database(str(folder / "finance.db"), sample_csv=broken)
    assert list(folder.iterdir()) == []

    assert ensure_database(str(folder / "finance.db")) is True
    assert len(stored(folder / "finance.db")) == 13


def test_first_start_recovers_from_an_interrupted_one(tmp_path):
    (tmp_path / "finance.building.db").write_bytes(b"half a database")
    assert ensure_database(str(tmp_path / "finance.db")) is True
    assert len(stored(tmp_path / "finance.db")) == 13


def test_first_start_works_without_the_bank_code_list(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db), codes_path=tmp_path / "missing.txt") is True
    assert len(stored(db)) == 13


def test_preparing_the_tables_again_keeps_the_data(db):
    before = everything_in(db)
    with closing(sqlite3.connect(db)) as conn:
        initialise_schema(conn)
        conn.commit()
    assert everything_in(db) == before


# The bank's code list

def test_code_list_is_read_in_pairs(tmp_path):
    path = tmp_path / "codes.txt"
    path.write_text(
        "Transaction Codes/Descriptions\nExplanation\n"
        "AIA\nBill Payment to AIA\n\nALEX / ALX\nBill Payment to Alexandra Hospital\n", encoding="utf-8")
    assert parse_codes_file(str(path)) == {
        "AIA": "Bill Payment to AIA",
        "ALEX": "Bill Payment to Alexandra Hospital",
        "ALX": "Bill Payment to Alexandra Hospital",
    }


# Reading transactions

def test_transactions_are_loaded_with_their_details(db):
    df = load(db)
    assert len(df) == 12
    assert df["transaction_date"].is_monotonic_decreasing

    atm = df[df["merchant"] == "ATM CASH WITHDRAWAL"].iloc[0]
    assert (atm["month"], atm["day"], atm["amount"], bool(atm["is_expense"])) == ("2025-01", 31, -100.00, True)
    assert (atm["transaction_code"], atm["code_description"]) == ("AWL", "Cash Withdrawal")
    assert (atm["description"], atm["category"]) == ("ATM CASH WITHDRAWAL", "Cash Withdrawals")

    pay = df[df["merchant"] == "SALARY CREDIT FEB 2025"].iloc[0]
    assert (pay["month"], pay["day"], pay["amount"], bool(pay["is_expense"])) == ("2025-02", 25, 3000.00, False)


def test_missing_database_reads_as_empty(tmp_path):
    missing = str(tmp_path / "missing.db")
    assert load(missing).empty
    assert load_category_names(missing) == []
    assert load_budgets(missing).empty
    assert not (tmp_path / "missing.db").exists()


def test_category_names_are_complete_and_sorted(db):
    assert load_category_names(db) == [
        "Banking Fees", "Cash Withdrawals", "Donations", "Education", "Entertainment", "Food & Drink",
        "Government & CPF", "Health & Wellness", "Income", "Insurance", "Internal Transfers", "Investments",
        "Loans & Mortgage", "PayNow & FAST", "Shopping", "Subscriptions", "Transfers", "Transport",
        "Uncategorised", "Utilities",
    ]


def test_full_view_lists_every_transaction(db):
    """The joined view in schema.sql, for people who query the file directly."""
    assert query(db, "SELECT COUNT(*) FROM v_transactions_full") == [(12,)]
    assert query(
        db, "SELECT transaction_date, amount, category, code_description FROM v_transactions_full "
            "WHERE merchant = 'NETFLIX.COM'",
    ) == [("2025-03-15", -15.98, "Subscriptions", "Debit Card Transaction")]


# Changing a merchant's category

def test_changing_a_category_moves_all_of_that_merchant_and_nothing_else(db):
    before = categories_by_merchant(db)
    update_merchant_category(db, "GRAB", "Entertainment")

    df = load(db)
    assert df[df["merchant"] == "GRAB"]["category"].tolist() == ["Entertainment", "Entertainment"]
    assert categories_by_merchant(db) == {**before, "GRAB": "Entertainment"}
    assert stored(db) == sorted(stored(db)) and len(stored(db)) == 12


def test_changed_category_shows_at_once(db):
    """Readings are cached, so a change has to clear the cache."""
    load_all_transactions(db)
    update_merchant_category(db, "NETFLIX.COM", "Entertainment")
    assert dict(load_all_transactions(db)[["merchant", "category"]].values)["NETFLIX.COM"] == "Entertainment"


def test_changing_a_category_moves_money_in_both_directions(db):
    update_merchant_category(db, "JOHN TAN", "Food & Drink")
    df = load(db)
    assert df[df["merchant"] == "JOHN TAN"]["category"].tolist() == ["Food & Drink", "Food & Drink"]


@pytest.mark.parametrize("merchant, category", [("GRAB", "No such category"), ("NOBODY", "Shopping"), ("GRA", "Shopping")])
def test_unknown_names_change_nothing(db, merchant, category):
    before = everything_in(db)
    update_merchant_category(db, merchant, category)
    assert everything_in(db) == before


def test_changed_category_is_kept_when_more_statements_arrive(db):
    update_merchant_category(db, "GRAB", "Entertainment")
    import_statement(db, statement(
        *THREE_MONTHS, ("05/04/2025", "GRAB* GPC-333333333333 SI SGP 05APR 5264", "8.00", "", "")))
    df = load(db)
    assert df[df["merchant"] == "GRAB"]["category"].tolist() == ["Entertainment"] * 3


def test_budgets_are_kept_when_more_statements_arrive(db):
    limits = load_budgets(db)
    limits.loc[0] = ["Transport", 75.50]
    save_budgets(db, limits)
    with closing(sqlite3.connect(db)) as conn:
        initialise_schema(conn)
        conn.commit()
    import_statement(db, statement(("05/04/2025", "KOPI SHOP", "3.20", "", "POS")))
    assert load_budgets(db).values.tolist() == [["Transport", 75.50]]
