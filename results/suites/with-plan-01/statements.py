"""
Bank statements and databases for the tests.

Every amount here is typed in by hand, and so is every total worked out from it.
"""

import csv
import io
import sqlite3
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import streamlit as st

from core.loader import build_code_cache, initialise_schema, load_transactions
from core.transformer import extract, transform
from dashboard.data import load_all_transactions
from transaction_codes_loader import load_codes_into_db

SAMPLE_CSV = PROJECT / "bank_export_sample.csv"
CODES_TXT = PROJECT / "DBS Transaction Codes & Descriptions.txt"

COLUMNS = (
    "Transaction Date",
    "Description",
    "Withdrawal Amount",
    "Deposit Amount",
    "Transaction Code",
)


def paid(date, description, amount, code=""):
    """A statement line for money going out."""
    return date, description, amount, "", code


def received(date, description, amount, code=""):
    """A statement line for money coming in."""
    return date, description, "", amount, code


def statement(*rows, columns=COLUMNS) -> bytes:
    """A DBS/POSB export. The heading is line 1, so the first row is line 2."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


# Three months with something of every kind in them.
#
#            spending views   transfers and cash   Total Spent   Total Income
# January             22.79               100.00        122.79       3,000.00
# February            80.09                40.00        120.09       3,025.50
# March               25.10                50.00         75.10           0.00
# together           127.98               190.00        317.98       6,025.50
#
# Food & Drink 28.00, Subscriptions 19.98, Shopping 80.00.
QUARTER = statement(
    paid("05/01/2025", "TOAST BOX", "6.40", "POS"),
    paid("05/01/2025", "TOAST BOX", "6.40", "POS"),
    paid("20/01/2025", "SPOTIFY", "9.99", "MST"),
    received("25/01/2025", "SALARY CREDIT", "3,000.00", "IBG"),
    paid("31/01/2025", "ATM CASH WITHDRAWAL", "100.00", "AWL"),
    paid("05/02/2025", "TOAST BOX", "10.20", "POS"),
    paid("14/02/2025", "UNIQLO", "59.90", "POS"),
    paid("20/02/2025", "SPOTIFY", "9.99", "MST"),
    received("25/02/2025", "SALARY CREDIT", "3,000.00", "IBG"),
    paid("28/02/2025", "PAYNOW TO BEN", "40.00", "ICT"),
    received("28/02/2025", "PAYNOW FROM AMY", "25.50", "ICT"),
    paid("01/03/2025", "TOAST BOX", "5.00", "POS"),
    paid("14/03/2025", "TOP-UP TO PAYLAH!", "50.00", "ITR"),
    paid("31/03/2025", "UNIQLO", "20.10", "POS"),
)


def read(data: bytes):
    """Read and clean a statement without storing it."""
    return transform(extract(io.BytesIO(data)))


def new_database(path) -> str:
    """A database with the bank's transaction codes and no transactions."""
    conn = sqlite3.connect(path)
    initialise_schema(conn)
    conn.commit()
    conn.close()
    load_codes_into_db(str(path), str(CODES_TXT))
    return str(path)


def import_statement(db_path: str, data: bytes) -> tuple[int, int]:
    """Store a statement. Returns how many rows were added and how many were skipped."""
    rows = read(data)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        result = load_transactions(conn, rows, build_code_cache(conn))
        conn.commit()
        return result
    finally:
        conn.close()


def database_with(path, *statements: bytes) -> str:
    """A database that holds these statements."""
    db_path = new_database(path)
    for data in statements:
        import_statement(db_path, data)
    return db_path


def query(db_path, sql: str, *values) -> list[tuple]:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(sql, values).fetchall()
    finally:
        conn.close()


def stored(db_path) -> list[tuple]:
    """Every stored transaction as (date, amount, description), oldest first."""
    return query(
        db_path,
        "SELECT transaction_date, amount, description FROM Transactions "
        "ORDER BY transaction_date, transaction_id",
    )


def everything_in(db_path) -> dict[str, list[tuple]]:
    """The whole content of the database, to show that nothing in it changed."""
    tables = [name for (name,) in query(
        db_path, "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
    )]
    return {name: query(db_path, f'SELECT * FROM "{name}" ORDER BY 1') for name in tables}


def view(db_path):
    """All transactions as the dashboard loads them, read fresh from the database."""
    st.cache_data.clear()
    return load_all_transactions(db_path)


def by_description(df, column: str) -> dict:
    return dict(zip(df["description"], df[column]))


def limits_in(db_path) -> dict[str, float | None]:
    """The stored monthly limits by category."""
    return dict(query(db_path, "SELECT category, monthly_limit FROM Budgets"))
