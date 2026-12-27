"""Storing transactions in SQLite and creating the first database."""

import csv
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest
from helpers import PROJECT, TWO_MONTHS, build_database, read, statement

from core.bootstrap import ensure_database
from core.loader import build_code_cache, initialise_schema, load_transactions


def sample_rows() -> list[dict]:
    with open(PROJECT / "bank_export_sample.csv", encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def contents(path) -> list[tuple]:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(
            "SELECT transaction_date, amount, merchant, category, transaction_code "
            "FROM v_transactions_full ORDER BY transaction_date, transaction_id"
        ).fetchall()
    finally:
        conn.close()


@pytest.fixture
def conn(tmp_path):
    """An empty database that knows two of the bank's codes."""
    conn = sqlite3.connect(tmp_path / "finance.db")
    conn.execute("PRAGMA foreign_keys = ON")
    initialise_schema(conn)
    for code, category in [("POS", "Shopping"), ("AIA", "Insurance")]:
        conn.execute(
            "INSERT INTO TransactionCodes (code, description, category_id) "
            "SELECT ?, ?, category_id FROM Categories WHERE name = ?",
            (code, f"Meaning of {code}", category),
        )
    yield conn
    conn.close()


def load(conn, *rows) -> tuple[int, int]:
    return load_transactions(conn, read(*rows), build_code_cache(conn))


def stored(conn, columns="amount, merchant, category, transaction_code") -> list[tuple]:
    return conn.execute(
        f"SELECT {columns} FROM v_transactions_full ORDER BY transaction_id"
    ).fetchall()


# --- Loading transactions --------------------------------------------------

def test_each_row_is_stored_with_its_merchant_category_and_code(conn):
    assert load(
        conn,
        "05/01/2025,MYSTERY STALL,10.00,,POS",
        "06/01/2025,AIA PREMIUM,150.00,,AIA",
        "07/01/2025,SPOTIFY,9.90,,",
        "08/01/2025,PAY JOHN TAN,,25.00,ICT",
    ) == (4, 0)
    assert stored(conn) == [
        (-10.00, "MYSTERY STALL", "Shopping", "POS"),
        (-150.00, "AIA PREMIUM", "Insurance", "AIA"),
        (-9.90, "SPOTIFY", "Subscriptions", None),
        (25.00, "PAY JOHN TAN", "Income", None),
    ]
    assert stored(conn, "transaction_date, description")[0] == ("2025-01-05", "MYSTERY STALL")


def test_a_code_the_bank_does_not_list_does_not_lose_the_row(conn):
    assert load(conn, "05/01/2025,MYSTERY STALL,10.00,,NOT-A-CODE") == (1, 0)
    assert stored(conn) == [(-10.00, "MYSTERY STALL", "Uncategorised", None)]


def test_importing_the_same_file_again_adds_nothing(conn):
    rows = ["05/01/2025,BUS,1.09,,POS", "05/01/2025,BUS,1.09,,POS", "06/01/2025,MRT,2.00,,POS"]
    assert load(conn, *rows) == (3, 0)     # both identical bus rides are kept
    before = stored(conn)
    assert load(conn, *rows) == (0, 3)
    assert stored(conn) == before


def test_importing_an_overlapping_file_adds_only_the_new_rows(conn):
    load(conn, "05/01/2025,BUS,1.09,,POS", "06/01/2025,MRT,2.00,,POS")
    assert load(
        conn, "06/01/2025,MRT,2.00,,POS", "07/01/2025,TAXI,9.00,,POS", "05/01/2025,BUS,1.09,,POS",
    ) == (1, 2)
    assert [merchant for (merchant,) in stored(conn, "merchant")] == ["BUS", "MRT", "TAXI"]


def test_transactions_of_one_shop_share_one_merchant(conn):
    load(conn, "05/01/2025,NTUC FAIRPRICE BEDOK,5.00,,POS", "06/01/2025,FAIRPRICE XTRA,6.00,,POS")
    assert conn.execute("SELECT name FROM Merchants").fetchall() == [("FAIRPRICE",)]


def test_a_category_the_user_has_changed_survives_the_next_import(conn):
    load(conn, "05/01/2025,SPOTIFY,9.90,,")
    conn.execute(
        "UPDATE Merchants SET category_id = "
        "(SELECT category_id FROM Categories WHERE name = 'Entertainment')"
    )
    load(conn, "05/01/2025,SPOTIFY,9.90,,", "05/02/2025,SPOTIFY,9.90,,")
    assert stored(conn, "category") == [("Entertainment",), ("Entertainment",)]


def test_applying_the_schema_again_keeps_the_data(conn):
    """The app does this on every upload."""
    load(conn, "05/01/2025,SPOTIFY,9.90,,")
    conn.execute("INSERT INTO Budgets VALUES ('Transport', 80)")
    before = [stored(conn), *(conn.execute(f"SELECT * FROM {table}").fetchall()
                              for table in ("Categories", "TransactionCodes", "Budgets"))]
    initialise_schema(conn)
    after = [stored(conn), *(conn.execute(f"SELECT * FROM {table}").fetchall()
                             for table in ("Categories", "TransactionCodes", "Budgets"))]
    assert after == before


def test_transactions_stored_by_an_earlier_version_are_still_recognised():
    """These keys are already in people's databases.

    If they change, importing an old statement again adds every row twice.
    """
    assert read(
        "02/01/2025,FAIRPRICE XTRA JURONG,45.30,,POS",
        '07/01/2025,SALARY CREDIT JAN 2025,,"3,500.00",IBG',
        "05/01/2025,A,1.00,,POS",
        "05/01/2025,A,1.00,,POS",
    )["transaction_hash"].tolist() == [
        "c324dcab786851d5",
        "0c300dc44631fb86",
        "19392089a76e7d12",
        "3675f84026176975",
    ]


# --- The first database ----------------------------------------------------

def test_a_new_database_holds_the_whole_sample_statement(tmp_path):
    path = tmp_path / "finance.db"
    assert ensure_database(str(path)) is True

    expected = sorted(
        (row["Transaction Date"],
         float(row["Deposit Amount"] or 0) - float(row["Withdrawal Amount"] or 0))
        for row in sample_rows()
    )
    assert sorted((date, amount) for date, amount, *_ in contents(path)) == expected


def test_a_new_database_knows_the_banks_codes(tmp_path):
    one_way = [row for row in TWO_MONTHS if "JOHN TAN" not in row]
    path = build_database(tmp_path / "finance.db", *one_way)
    assert contents(path) == [
        ("2024-11-04", -40.00, "FAIRPRICE", "Food & Drink", "POS"),
        ("2024-11-09", -12.50, "GRAB", "Transport", None),
        ("2024-11-15", -9.90, "SPOTIFY", "Subscriptions", "MST"),
        ("2024-11-20", 2000.00, "SALARY CREDIT NOV", "Income", "IBG"),
        ("2024-11-22", -100.00, "ATM CASH WITHDRAWAL", "Cash Withdrawals", "AWL"),
        ("2024-12-04", -60.25, "FAIRPRICE", "Food & Drink", "POS"),
        ("2024-12-05", -150.00, "AIA PREMIUM", "Insurance", "AIA"),
        ("2024-12-10", -7.50, "GRAB", "Transport", None),
        ("2024-12-12", -20.00, "TOP-UP TO PAYLAH!", "Transfers", "ITR"),
        ("2024-12-30", -5.55, "MYSTERY SHOP", "Uncategorised", None),
    ]


def test_an_existing_database_is_left_alone(tmp_path):
    path = tmp_path / "finance.db"
    path.write_bytes(b"the owner's data")
    assert ensure_database(str(path)) is False
    assert path.read_bytes() == b"the owner's data"


def test_a_failed_build_leaves_nothing_behind_and_can_be_repeated(tmp_path):
    folder = tmp_path / "data"
    folder.mkdir()
    bad = tmp_path / "bad.csv"
    bad.write_bytes(b"Name,Age\nAnn,30\n")
    with pytest.raises(ValueError):
        ensure_database(str(folder / "finance.db"), sample_csv=bad)
    assert list(folder.iterdir()) == []

    good = tmp_path / "good.csv"
    good.write_bytes(statement("05/01/2025,SPOTIFY,9.90,,"))
    assert ensure_database(str(folder / "finance.db"), sample_csv=good) is True
    assert len(contents(folder / "finance.db")) == 1


def test_a_database_can_be_built_without_the_list_of_codes(tmp_path):
    sample = tmp_path / "sample.csv"
    sample.write_bytes(statement("05/01/2025,SPOTIFY,9.90,,MST", "06/01/2025,PAY JOHN,,5.00,ICT"))
    path = tmp_path / "finance.db"
    assert ensure_database(str(path), sample_csv=sample, codes_path=tmp_path / "missing.txt") is True
    assert [row[1:] for row in contents(path)] == [
        (-9.90, "SPOTIFY", "Subscriptions", None),
        (5.00, "PAY JOHN", "Income", None),
    ]


def test_two_people_opening_a_new_dashboard_at_once_get_one_database(tmp_path):
    path = tmp_path / "finance.db"
    with ThreadPoolExecutor(8) as pool:
        built = list(pool.map(lambda _: ensure_database(str(path)), range(8)))
    assert sorted(built) == [False] * 7 + [True]
    assert len(contents(path)) == len(sample_rows())


# --- The command line ------------------------------------------------------

def test_etl_script_imports_a_file_once_and_can_start_afresh(tmp_path):
    first, second, db = tmp_path / "first.csv", tmp_path / "second.csv", tmp_path / "finance.db"
    first.write_bytes(statement(*TWO_MONTHS))
    second.write_bytes(statement("05/01/2025,SPOTIFY,9.90,,MST"))

    def etl(*arguments):
        subprocess.run(
            [sys.executable, "etl.py", "--db", str(db), *arguments],
            cwd=PROJECT, check=True, capture_output=True,
        )
        return len(contents(db))

    assert etl("--csv", str(first)) == 12
    assert etl("--csv", str(first)) == 12
    assert etl("--csv", str(second)) == 13
    assert etl("--csv", str(second), "--reset") == 1
