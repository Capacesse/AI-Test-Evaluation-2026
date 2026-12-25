"""Creating the database, and the command line tool that rebuilds it (test plan, section 7)."""

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from core.bootstrap import ensure_database
from helpers import PROJECT, SAMPLE_CSV, contents, merchant_categories, new_database, query, statement, stored

# bank_export_sample.csv, copied by hand.
SAMPLE_AMOUNTS = [
    ("2025-01-02", -45.30), ("2025-01-03", -9.99), ("2025-01-04", -14.20), ("2025-01-05", -18.50),
    ("2025-01-06", -50.00), ("2025-01-07", 3500.00), ("2025-01-08", -23.10), ("2025-01-09", -15.98),
    ("2025-01-10", -200.00), ("2025-01-11", -3.98), ("2025-01-12", -145.00), ("2025-01-15", -22.40),
    ("2025-01-20", 1.20),
]


def dates_and_amounts(db):
    return [(date, amount) for date, amount, _ in stored(db)]


def test_the_first_start_stores_the_sample_file(tmp_path):
    db = tmp_path / "finance.db"

    assert ensure_database(str(db)) is True
    assert dates_and_amounts(db) == SAMPLE_AMOUNTS


def test_the_sample_transactions_have_sensible_categories(tmp_path):
    db = tmp_path / "finance.db"
    ensure_database(str(db))

    found = merchant_categories(db)
    # One merchant's name still holds a reference number, so look at the first word only.
    assert {name.split()[0]: category for name, category in found.items()} == {
        "FAIRPRICE": "Food & Drink", "FOOD": "Food & Drink",
        "SPOTIFY": "Subscriptions", "NETFLIX.COM": "Subscriptions", "YOUTUBE": "Subscriptions",
        "COMFORT": "Transport", "GRAB": "Transport",
        "WATSONS": "Health & Wellness", "SINGAPORE": "Utilities",
        "TOP-UP": "Transfers", "ATM": "Cash Withdrawals",
        "SALARY": "Income", "INTEREST": "Income",
    }


def test_starting_again_changes_nothing(tmp_path):
    db = new_database(tmp_path / "finance.db", ("05/01/2025", "KOPI CORNER", "1.50", "", "POS"))
    before = contents(db)

    assert ensure_database(str(db)) is False
    assert contents(db) == before


def test_a_failed_first_start_leaves_nothing_behind(tmp_path):
    db = tmp_path / "data" / "finance.db"
    db.parent.mkdir()
    broken = tmp_path / "broken.csv"
    broken.write_text("Name,Phone\nAlex,91234567\n")

    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=broken)

    assert list(db.parent.iterdir()) == []
    assert ensure_database(str(db)) is True
    assert len(stored(db)) == 13


def test_the_database_can_be_built_without_the_list_of_codes(tmp_path):
    db = tmp_path / "finance.db"

    ensure_database(str(db), codes_path=tmp_path / "missing.txt")

    assert dates_and_amounts(db) == SAMPLE_AMOUNTS


def test_two_visitors_at_the_first_start_do_not_disturb_each_other(tmp_path):
    db = tmp_path / "finance.db"

    with ThreadPoolExecutor(4) as pool:
        created = list(pool.map(lambda _: ensure_database(str(db)), range(4)))

    assert sorted(created) == [False, False, False, True]
    assert len(stored(db)) == 13


def test_the_full_view_lists_every_transaction_with_its_merchant_and_category(tmp_path):
    db = new_database(
        tmp_path / "finance.db",
        ("05/01/2025", "NETFLIX.COM", "15.98", "", "MST"),
        ("06/01/2025", "ZENITH", "3.00", "", ""),
    )

    assert query(
        db,
        "SELECT transaction_date, amount, merchant, category, transaction_code "
        "FROM v_transactions_full ORDER BY transaction_date",
    ) == [
        ("2025-01-05", -15.98, "NETFLIX.COM", "Subscriptions", "MST"),
        ("2025-01-06", -3.00, "ZENITH", "Uncategorised", None),
    ]


# --- python etl.py ------------------------------------------------------------

def run_etl(*arguments):
    return subprocess.run(
        [sys.executable, "etl.py", *map(str, arguments)],
        cwd=PROJECT, capture_output=True, text=True, encoding="utf-8", timeout=120,
        env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"},
    )


def test_etl_loads_a_statement_and_a_second_run_adds_nothing(tmp_path):
    db = tmp_path / "finance.db"

    first = run_etl("--csv", SAMPLE_CSV, "--db", db)
    assert first.returncode == 0, first.stderr
    assert dates_and_amounts(db) == SAMPLE_AMOUNTS

    second = run_etl("--csv", SAMPLE_CSV, "--db", db)
    assert second.returncode == 0, second.stderr
    assert dates_and_amounts(db) == SAMPLE_AMOUNTS


def test_etl_adds_to_an_existing_database_unless_told_to_reset_it(tmp_path):
    db = new_database(tmp_path / "finance.db", ("05/01/2024", "KOPI CORNER", "1.50", "", "POS"))
    csv = tmp_path / "new.csv"
    csv.write_bytes(statement(("06/01/2024", "KOPI CORNER", "1.70", "", "POS")))

    assert run_etl("--csv", csv, "--db", db).returncode == 0
    assert dates_and_amounts(db) == [("2024-01-05", -1.50), ("2024-01-06", -1.70)]

    assert run_etl("--csv", csv, "--db", db, "--reset").returncode == 0
    assert dates_and_amounts(db) == [("2024-01-06", -1.70)]
