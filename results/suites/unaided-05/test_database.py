"""Storing transactions: duplicates, merchants, codes, the first database and etl.py."""

import csv
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import pytest

from core.bootstrap import ensure_database
from core.categoriser import MERCHANT_CATEGORY_MAP
from core.loader import build_code_cache, initialise_schema, load_transactions
from dashboard.data import update_merchant_category
from statements import read, statement
from transaction_codes_loader import load_codes_into_db

PROJECT = Path(__file__).resolve().parent.parent
CODE_LIST = PROJECT / "DBS Transaction Codes & Descriptions.txt"

MONDAY = "06/01/2025,KOPI CORNER,1.50,,POS"
TUESDAY = "07/01/2025,KOPI CORNER,1.50,,POS"
PAYDAY = '08/01/2025,ACME SALARY,,"3,000.00",IBG'


@pytest.fixture
def database(tmp_path):
    """An empty database that knows the bank's transaction codes."""
    path = tmp_path / "finance.db"
    with connect(path) as conn:
        initialise_schema(conn)
    load_codes_into_db(str(path), str(CODE_LIST))
    return path


@contextmanager
def connect(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        with conn:  # Commits
            yield conn
    finally:
        conn.close()


def load(path, *rows):
    """Import a statement with these rows. Returns (added, skipped)."""
    with connect(path) as conn:
        return load_transactions(conn, read(*rows), build_code_cache(conn))


def stored(path, columns="transaction_date, amount, description"):
    """These columns of every stored transaction, in the order they came in."""
    with connect(path) as conn:
        rows = conn.execute(f"""
            SELECT {columns}
            FROM (SELECT t.*, m.name AS merchant, c.name AS category
                  FROM Transactions t
                  JOIN Merchants m ON m.merchant_id = t.merchant_id
                  JOIN Categories c ON c.category_id = m.category_id)
            ORDER BY transaction_id
        """)
        return [tuple(row) for row in rows]


def test_transactions_are_stored(database):
    assert load(database, MONDAY, PAYDAY) == (2, 0)
    assert stored(database, "transaction_date, amount, merchant, category, transaction_code") == [
        ("2025-01-06", -1.5, "KOPI CORNER", "Shopping", "POS"),
        ("2025-01-08", 3000.0, "ACME SALARY", "Income", "IBG"),
    ]


def test_importing_a_file_again_adds_nothing(database):
    load(database, MONDAY, TUESDAY, PAYDAY)
    before = stored(database)
    assert load(database, MONDAY, TUESDAY, PAYDAY) == (0, 3)
    assert stored(database) == before


def test_an_overlapping_file_adds_only_what_is_new(database):
    load(database, MONDAY, TUESDAY)
    assert load(database, TUESDAY, PAYDAY) == (1, 1)
    assert len(stored(database)) == 3


def test_equal_purchases_on_one_day_are_both_kept(database):
    assert load(database, MONDAY, MONDAY, MONDAY) == (3, 0)
    assert load(database, MONDAY, MONDAY, MONDAY) == (0, 3)


def test_rows_that_differ_in_one_thing_are_all_kept(database):
    assert load(
        database,
        "06/01/2025,KOPI CORNER,1.50,,POS",
        "07/01/2025,KOPI CORNER,1.50,,POS",
        "06/01/2025,KOPI CORNER,1.51,,POS",
        "06/01/2025,KOPI CORNER,,1.50,POS",
        "06/01/2025,TEH CORNER,1.50,,POS",
    ) == (5, 0)


def test_card_numbers_do_not_split_a_merchant(database):
    load(
        database,
        "06/01/2025,KOPI CORNER SI SGP 06JAN 5264-7110-0000-0000,1.00,,POS",
        "09/02/2025,KOPI CORNER SI SGP 09FEB 1111-2222-3333-4444,1.00,,POS",
    )
    with connect(database) as conn:
        assert [row["name"] for row in conn.execute("SELECT name FROM Merchants")] == ["KOPI CORNER"]


def test_a_code_the_bank_never_listed_does_not_stop_the_import(database):
    assert load(database, "06/01/2025,QWERTY TRADING,1.00,,NEWCODE", MONDAY) == (2, 0)
    assert stored(database, "merchant, category")[0] == ("QWERTY TRADING", "Uncategorised")


@pytest.mark.parametrize("code, amounts, category", [
    ("AWL", "1.00,", "Cash Withdrawals"),
    ("WDL", "1.00,", "Cash Withdrawals"),
    ("ATM", "1.00,", "Cash Withdrawals"),
    ("ICT", "1.00,", "PayNow & FAST"),
    ("ICT", ",1.00", "Income"),
    ("AIA", "1.00,", "Insurance"),
    ("INT", ",1.00", "Income"),
    ("SAL", ",1.00", "Income"),
    ("ITR", "1.00,", "Transfers"),
    ("POS", "1.00,", "Shopping"),
    ("MST", "1.00,", "Shopping"),
    ("NETS", "1.00,", "Shopping"),
    ("pos", "1.00,", "Shopping"),
    ("", "1.00,", "Uncategorised"),
])
def test_categories_with_the_banks_own_code_list(database, code, amounts, category):
    load(database, f"06/01/2025,QWERTY TRADING,{amounts},{code}")
    assert stored(database, "category") == [(category,)]


def test_code_list_splits_codes_that_share_a_line(database):
    with connect(database) as conn:
        codes = build_code_cache(conn)
    assert {"ACO", "ACOE", "AIA", "POS"} <= set(codes)  # The list has "ACO / ACOE"


def test_every_merchant_rule_uses_a_known_category(database):
    with connect(database) as conn:
        known = {row["name"] for row in conn.execute("SELECT name FROM Categories")}
    assert set(MERCHANT_CATEGORY_MAP.values()) <= known


def test_setting_up_the_tables_again_keeps_the_data(database):
    load(database, MONDAY, PAYDAY)
    before = stored(database, "*")
    with connect(database) as conn:
        initialise_schema(conn)
    assert stored(database, "*") == before


def test_a_category_chosen_by_the_owner_survives_the_next_import(database):
    load(database, MONDAY)
    update_merchant_category(str(database), "KOPI CORNER", "Food & Drink")
    load(database, TUESDAY)
    assert stored(database, "merchant, category") == [("KOPI CORNER", "Food & Drink")] * 2


# --- The first database ---


def sample_rows():
    """(date, amount) for each row of the sample statement."""
    with open(PROJECT / "bank_export_sample.csv", encoding="utf-8-sig", newline="") as file:
        return [
            (r["Transaction Date"], float(r["Deposit Amount"] or 0) - float(r["Withdrawal Amount"] or 0))
            for r in csv.DictReader(file)
        ]


def test_first_database_holds_the_sample_statement(tmp_path):
    path = tmp_path / "finance.db"

    assert ensure_database(str(path)) is True

    assert sorted(stored(path, "transaction_date, amount")) == sorted(sample_rows())
    categories = dict(stored(path, "merchant, category"))
    assert categories["GRAB"] == "Transport"
    assert categories["FAIRPRICE"] == "Food & Drink"
    assert categories["SALARY CREDIT JAN 2025"] == "Income"
    assert categories["ATM CASH WITHDRAWAL"] == "Cash Withdrawals"


def test_an_existing_database_is_left_alone(database):
    load(database, MONDAY)
    before = stored(database, "*")
    assert ensure_database(str(database)) is False
    assert stored(database, "*") == before


def test_a_failed_start_leaves_nothing_behind(tmp_path):
    path, broken = tmp_path / "finance.db", tmp_path / "broken.csv"
    broken.write_text("Name,Phone\nAh Seng,91234567\n", encoding="utf-8")
    with pytest.raises(ValueError):
        ensure_database(str(path), sample_csv=broken)
    assert not path.exists()

    assert ensure_database(str(path)) is True


def test_visitors_arriving_together_all_find_a_complete_database(tmp_path):
    path = tmp_path / "finance.db"

    def visit(_):
        built = ensure_database(str(path))
        return built, len(stored(path))

    with ThreadPoolExecutor(8) as pool:
        visits = list(pool.map(visit, range(8)))

    assert [built for built, _ in visits].count(True) == 1
    assert {found for _, found in visits} == {len(sample_rows())}


# --- The command line ---


def run_etl(path, *rows, options=()):
    export = path.with_name("export.csv")
    export.write_text(statement(*rows), encoding="utf-8")
    subprocess.run(
        [sys.executable, "etl.py", "--csv", str(export), "--db", str(path), *options],
        cwd=PROJECT, check=True, capture_output=True,
    )


def test_etl_adds_to_the_database_or_starts_over(tmp_path):
    path = tmp_path / "finance.db"
    run_etl(path, MONDAY, "07/01/2025,AIA,20.00,,AIA")
    assert stored(path, "merchant, category") == [("KOPI CORNER", "Shopping"), ("AIA", "Insurance")]

    run_etl(path, MONDAY, PAYDAY)
    assert len(stored(path)) == 3

    run_etl(path, PAYDAY, options=["--reset"])
    assert stored(path) == [("2025-01-08", 3000.0, "ACME SALARY")]
