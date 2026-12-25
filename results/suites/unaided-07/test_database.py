"""
Storing transactions: the first database, importing without duplicates, the
bank's transaction codes, and the command line import.
"""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from helpers import (
    PROJECT,
    SAMPLE,
    TWO_MONTHS,
    count_transactions,
    create_database,
    import_statement,
    query,
    statement,
)

from core.bootstrap import ensure_database
from transaction_codes_loader import parse_codes_file


@pytest.fixture
def db(tmp_path):
    return tmp_path / "finance.db"


def everything(db):
    """All transactions, as (date, amount, merchant, category, code)."""
    return query(
        db,
        """
        SELECT t.transaction_date, t.amount, m.name, c.name, t.transaction_code
        FROM Transactions t
        JOIN Merchants m USING (merchant_id)
        JOIN Categories c USING (category_id)
        ORDER BY t.transaction_date, t.transaction_id
        """,
    )


# --------------------------------------------------------- the first database


def test_first_database_holds_the_sample_statement(db):
    assert ensure_database(str(db)) is True

    # Merchants are left out, except where ABOUT.md gives the name.
    assert [(date, amount, category) for date, amount, _, category, _ in everything(db)] == [
        ("2025-01-02", -45.30, "Food & Drink"),
        ("2025-01-03", -9.99, "Subscriptions"),
        ("2025-01-04", -14.20, "Transport"),
        ("2025-01-05", -18.50, "Transport"),
        ("2025-01-06", -50.00, "Transfers"),
        ("2025-01-07", 3500.00, "Income"),
        ("2025-01-08", -23.10, "Health & Wellness"),
        ("2025-01-09", -15.98, "Subscriptions"),
        ("2025-01-10", -200.00, "Cash Withdrawals"),
        ("2025-01-11", -3.98, "Subscriptions"),
        ("2025-01-12", -145.00, "Utilities"),
        ("2025-01-15", -22.40, "Food & Drink"),
        ("2025-01-20", 1.20, "Income"),
    ]
    assert {"GRAB", "YOUTUBE PREMIUM", "FOOD PANDA"} <= {row[2] for row in everything(db)}


def test_an_existing_database_is_left_alone(db):
    create_database(db, TWO_MONTHS)
    before = everything(db)
    assert ensure_database(str(db)) is False
    assert everything(db) == before


def test_a_failed_first_start_leaves_no_database_behind(db, tmp_path):
    broken = tmp_path / "broken.csv"
    broken.write_text("Name,Phone\nJane,91234567\n")
    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=broken)
    assert list(tmp_path.glob("*.db")) == []

    # So the next start can still make one.
    assert ensure_database(str(db)) is True
    assert count_transactions(db) == 13


def test_visitors_arriving_together_get_one_complete_database(db):
    def visit(_):
        return ensure_database(str(db)), count_transactions(db)

    with ThreadPoolExecutor(8) as visitors:
        visits = list(visitors.map(visit, range(8)))
    assert [made for made, _ in visits].count(True) == 1
    assert {seen for _, seen in visits} == {13}


# ------------------------------------------------------------------ importing


def test_importing_the_same_file_again_adds_nothing(db):
    create_database(db, SAMPLE.read_text(encoding="utf-8"))
    assert import_statement(db, TWO_MONTHS) == (10, 0)
    before = everything(db)

    assert import_statement(db, TWO_MONTHS) == (0, 10)
    assert import_statement(db, SAMPLE.read_text(encoding="utf-8")) == (0, 13)
    assert everything(db) == before


def test_an_overlapping_statement_adds_only_the_new_rows(db):
    january = ["05/01/2025,KOPITIAM,4.50,,POS", "06/01/2025,KOPITIAM,4.50,,POS"]
    create_database(db, statement(*january))
    assert import_statement(db, statement(*january[1:], "07/01/2025,KOPITIAM,4.50,,POS")) == (1, 1)
    assert [row[0] for row in everything(db)] == ["2025-01-05", "2025-01-06", "2025-01-07"]


def test_equal_purchases_in_one_file_are_all_kept(db):
    """Two coffees on one day are two transactions, but still only imported once."""
    coffee = "05/01/2025,KOPITIAM,1.80,,POS"
    create_database(db, statement(coffee, coffee))
    assert count_transactions(db) == 2

    assert import_statement(db, statement(coffee, coffee)) == (0, 2)
    assert import_statement(db, statement(coffee, coffee, coffee)) == (1, 2)
    assert count_transactions(db) == 3


@pytest.mark.parametrize(
    "other",
    [
        "06/01/2025,KOPITIAM,4.10,,POS",
        "05/01/2025,KOPITIAM,4.11,,POS",
        "05/01/2025,KOPITIAM,,4.10,POS",
        "05/01/2025,KOPITIAM BEDOK,4.10,,POS",
    ],
    ids=["date", "amount", "direction", "description"],
)
def test_transactions_that_differ_in_one_thing_are_not_duplicates(db, other):
    create_database(db, statement("05/01/2025,KOPITIAM,4.10,,POS"))
    assert import_statement(db, statement(other)) == (1, 0)


def test_codes_are_stored_and_unknown_codes_do_not_stop_the_import(db):
    create_database(
        db,
        statement(
            "01/01/2025,ALPHA,1.00,,pos",
            "02/01/2025,BETA,1.00,,NOT-A-CODE",
            "03/01/2025,GAMMA,1.00,,",
        ),
    )
    assert everything(db) == [
        ("2025-01-01", -1.0, "ALPHA", "Shopping", "POS"),
        ("2025-01-02", -1.0, "BETA", "Uncategorised", None),
        ("2025-01-03", -1.0, "GAMMA", "Uncategorised", None),
    ]


# ---------------------------------------------------------- transaction codes


def test_codes_file(tmp_path):
    source = tmp_path / "codes.txt"
    source.write_text(
        "Transaction Codes/Descriptions\nExplanation\n"
        "AIA\nBill Payment to AIA\n\n"
        "ACO / ACOE\nCashier's Order Equivalent\n"
    )
    assert parse_codes_file(str(source)) == {
        "AIA": "Bill Payment to AIA",
        "ACO": "Cashier's Order Equivalent",
        "ACOE": "Cashier's Order Equivalent",
    }


# --------------------------------------------------------------- command line


def test_command_line_import(db, tmp_path):
    def etl(*options):
        subprocess.run(
            [sys.executable, "etl.py", "--db", str(db), *options],
            cwd=PROJECT,
            env={**os.environ, "PYTHONUTF8": "1"},
            capture_output=True,
            check=True,
            timeout=60,
        )

    etl("--csv", str(SAMPLE))
    first = everything(db)
    assert len(first) == 13
    assert (first[0][0], first[0][1], first[0][3]) == ("2025-01-02", -45.30, "Food & Drink")

    etl("--csv", str(SAMPLE))
    assert everything(db) == first

    other = tmp_path / "other.csv"
    other.write_text(statement("05/02/2025,AIA PREMIUM,120.00,,AIA"), encoding="utf-8")
    etl("--csv", str(other), "--reset")
    assert everything(db) == [("2025-02-05", -120.0, "AIA PREMIUM", "Insurance", "AIA")]
