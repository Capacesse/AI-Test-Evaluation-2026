"""Storing statements in SQLite: the first database, repeated imports, what an import keeps."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pandas as pd
import pytest

from core.bootstrap import ensure_database
from dashboard.data import (
    load_budgets,
    load_category_names,
    save_budgets,
    update_merchant_category,
)
from statements import categories_of, import_statement, known_as, statement, transactions


@pytest.fixture
def db(tmp_path):
    """A database that holds one transaction, dated 01/01/2025."""
    first = tmp_path / "first.csv"
    first.write_bytes(statement("01/01/2025,OPENING SHOP,1.00,,POS"))
    path = tmp_path / "finance.db"
    ensure_database(str(path), sample_csv=first)
    return path


# --- the first database -----------------------------------------------------

def test_the_first_database_holds_the_sample_statement(tmp_path):
    path = tmp_path / "finance.db"
    assert ensure_database(str(path)) is True

    df = transactions(path).sort_values("transaction_date")
    df["merchant"] = df["merchant"].map(known_as)
    assert df[["merchant", "category", "amount"]].values.tolist() == [
        ["FAIRPRICE", "Food & Drink", -45.30],
        ["SPOTIFY", "Subscriptions", -9.99],
        ["COMFORT DELGRO TAXI", "Transport", -14.20],
        ["GRAB", "Transport", -18.50],
        ["TOP-UP TO PAYLAH!", "Transfers", -50.00],
        ["SALARY CREDIT JAN 2025", "Income", 3500.00],
        ["WATSONS", "Health & Wellness", -23.10],
        ["NETFLIX.COM", "Subscriptions", -15.98],
        ["ATM CASH WITHDRAWAL", "Cash Withdrawals", -200.00],
        ["YOUTUBE PREMIUM", "Subscriptions", -3.98],
        ["SINGAPORE POWER SERVICES", "Utilities", -145.00],
        ["FOOD PANDA", "Food & Drink", -22.40],
        ["INTEREST CREDIT", "Income", 1.20],
    ]


def test_an_existing_database_is_not_replaced(db):
    assert ensure_database(str(db)) is False
    assert transactions(db)["merchant"].tolist() == ["OPENING SHOP"]


def test_a_failed_build_leaves_no_database_behind(tmp_path):
    """Otherwise the next visit would find a half-built database and use it."""
    bad = tmp_path / "bad.csv"
    bad.write_text("not,a,statement\n1,2,3\n")
    path = tmp_path / "finance.db"
    with pytest.raises(ValueError):
        ensure_database(str(path), sample_csv=bad)
    assert not path.exists()

    assert ensure_database(str(path)) is True
    assert len(transactions(path)) == 13


def test_visitors_who_arrive_together_all_get_the_whole_sample(tmp_path):
    """The first one builds the database. The others must not see it half-built."""
    path = tmp_path / "finance.db"

    def visit(_):
        built = ensure_database(str(path))
        with closing(sqlite3.connect(path)) as conn:
            return built, conn.execute("SELECT COUNT(*) FROM Transactions").fetchone()[0]

    with ThreadPoolExecutor(8) as visitors:
        seen = list(visitors.map(visit, range(8)))
    assert sorted(seen) == [(False, 13)] * 7 + [(True, 13)]


def test_every_category_can_be_chosen(db):
    names = load_category_names(str(db))
    assert names == sorted(names)
    assert set(names) == {
        "Food & Drink", "Transport", "Subscriptions", "Health & Wellness", "Shopping",
        "Utilities", "Entertainment", "Transfers", "PayNow & FAST", "Cash Withdrawals",
        "Internal Transfers", "Income", "Banking Fees", "Investments", "Education",
        "Insurance", "Donations", "Loans & Mortgage", "Government & CPF", "Uncategorised",
    }


# --- importing again --------------------------------------------------------

WEEK = [
    "06/01/2025,COFFEE CORNER,4.00,,POS",
    "06/01/2025,COFFEE CORNER,4.00,,POS",  # a second, equal coffee on the same day
    '07/01/2025,SOFA STORE,"1,234.50",,POS',
    "08/01/2025,EMPLOYER,,3000.00,SAL",
]


def test_importing_the_same_statement_again_adds_nothing(db):
    assert import_statement(db, *WEEK) == (4, 0)
    before = transactions(db)
    assert import_statement(db, *WEEK) == (0, 4)
    pd.testing.assert_frame_equal(transactions(db), before)
    assert before["amount"].sum() == pytest.approx(-1.00 - 8.00 - 1234.50 + 3000.00)


def test_an_overlapping_statement_adds_only_the_new_rows(db):
    import_statement(db, *WEEK)
    assert import_statement(db, *WEEK[2:], "09/01/2025,LUNCH PLACE,9.00,,POS") == (1, 2)
    assert len(transactions(db)) == 6


def test_an_import_keeps_what_the_user_changed(db):
    import_statement(db, "06/01/2025,YOGA PLACE,20.00,,POS")
    update_merchant_category(str(db), "YOGA PLACE", "Health & Wellness")
    save_budgets(str(db), pd.DataFrame({"category": ["Shopping"], "monthly_limit": [250.0]}))

    import_statement(db, "06/02/2025,YOGA PLACE,20.00,,POS")

    yoga = transactions(db).query("merchant == 'YOGA PLACE'")
    assert yoga["category"].tolist() == ["Health & Wellness"] * 2
    assert load_budgets(str(db)).values.tolist() == [["Shopping", 250.0]]


# --- what is stored ---------------------------------------------------------

def test_rows_are_stored_with_their_category(db):
    import_statement(
        db,
        "06/01/2025,SPOTIFY,9.99,,MST",
        "07/01/2025,UNKNOWN PLACE,5.00,,POS",
        "08/01/2025,LIFE POLICY,80.00,,AIA",
        "09/01/2025,CASH MACHINE,100.00,,AWL",
        "10/01/2025,MYSTERY,3.00,,",
    )
    found = categories_of(db)
    assert found == {
        "OPENING SHOP": "Shopping",
        "SPOTIFY": "Subscriptions",
        "UNKNOWN PLACE": "Shopping",
        "LIFE POLICY": "Insurance",
        "CASH MACHINE": "Cash Withdrawals",
        "MYSTERY": "Uncategorised",
    }


@pytest.mark.parametrize("order", [1, -1], ids=["paid first", "received first"])
def test_paynow_with_one_person_can_go_both_ways(db, order):
    """ICT is decided for each transaction, not once for the person."""
    import_statement(db, *[
        "06/01/2025,JANE LIM,30.00,,ICT",
        "07/01/2025,JANE LIM,,12.00,ICT",
    ][::order])
    jane = transactions(db).query("merchant == 'JANE LIM'")
    assert dict(zip(jane["amount"], jane["category"])) == {
        -30.00: "PayNow & FAST",
        12.00: "Income",
    }


def test_codes_are_stored_with_the_banks_explanation(db):
    import_statement(
        db, "06/01/2025,SPOTIFY,9.99,,mst", "07/01/2025,ODD PLACE,5.00,,NO-SUCH-CODE",
    )
    df = transactions(db).set_index("merchant")
    assert df.loc["SPOTIFY", "transaction_code"] == "MST"
    assert df.loc["SPOTIFY", "code_description"] == "Debit Card Transaction"
    # A code the bank's list does not have must not stop the import
    assert pd.isna(df.loc["ODD PLACE", "transaction_code"])


def test_the_database_itself_refuses_a_duplicate(db):
    with closing(sqlite3.connect(db)) as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO Transactions (transaction_date, amount, description, merchant_id,"
            " transaction_hash) SELECT transaction_date, amount, description, merchant_id,"
            " transaction_hash FROM Transactions"
        )
