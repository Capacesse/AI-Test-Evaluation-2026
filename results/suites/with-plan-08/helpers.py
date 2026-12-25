"""
Helpers for testing the data code: writing small bank statements, importing them
and reading back what was stored.
"""

import csv
import io
import sqlite3
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from core.loader import build_code_cache, initialise_schema, load_transactions  # noqa: E402
from core.transformer import extract, transform  # noqa: E402
from transaction_codes_loader import parse_codes_file, seed_transaction_codes  # noqa: E402

SAMPLE_CSV = PROJECT / "bank_export_sample.csv"
CODES_TXT = PROJECT / "DBS Transaction Codes & Descriptions.txt"

HEADINGS = [
    "Transaction Date", "Description", "Withdrawal Amount", "Deposit Amount", "Transaction Code",
]


def statement(*rows, headings=HEADINGS):
    """A bank CSV export. Each row is (date, description, withdrawal, deposit, code)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(headings)
    writer.writerows(rows)
    return out.getvalue()


def read_statement(text):
    """Clean a statement without storing it. `text` may be bytes."""
    data = text if isinstance(text, bytes) else text.encode("utf-8")
    return transform(extract(io.BytesIO(data)))


def new_database(path):
    """An empty database with the bank's transaction codes, open for use."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    initialise_schema(conn)
    seed_transaction_codes(conn, parse_codes_file(str(CODES_TXT)))
    conn.commit()
    return conn


def import_statement(conn, text):
    """Import a statement, and return (rows added, rows skipped as duplicates)."""
    result = load_transactions(conn, read_statement(text), build_code_cache(conn))
    conn.commit()
    return result


def stored(conn):
    """Every stored transaction as (date, amount, description), oldest first."""
    return [
        tuple(row) for row in conn.execute(
            "SELECT transaction_date, amount, description FROM Transactions "
            "ORDER BY transaction_date, transaction_id"
        )
    ]


def stored_categories(conn):
    """{description: category} for every stored transaction."""
    return dict(conn.execute("SELECT description, category FROM v_transactions_full").fetchall())


def contents(db_path):
    """Everything in a database file, table by table, to compare before and after."""
    conn = sqlite3.connect(db_path)
    try:
        tables = [name for (name,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        )]
        return {t: sorted(map(repr, conn.execute(f'SELECT * FROM "{t}"'))) for t in tables}
    finally:
        conn.close()


# ── A statement covering three months ──────────────────────────────────────
#
# Totals worked out by hand:
#
#                   January   February    March      All
#   Food & Drink      12.80       7.25        -    20.05
#   Subscriptions      9.99          -     9.99    19.98
#   Shopping              -     250.00    19.95   269.95
#   Spending          22.79     257.25    29.94   309.98
#   Cash             100.00          -        -   100.00
#   PayNow & FAST         -      30.00        -    30.00
#   Total spent      122.79     287.25    29.94   439.98
#   Total income   3,200.00      45.50        -  3,245.50
#   Net flow       3,077.21    -241.75   -29.94  2,805.52

THREE_MONTHS = statement(
    ("10/01/2025", "SPOTIFY SI SGP 10JAN 5264-7110-0000-0000", "9.99", "", "MST"),
    ("12/01/2025", "ATM CASH WITHDRAWAL", "100.00", "", "AWL"),
    ("25/01/2025", "ACME PAYDAY", "", "3,200.00", "SAL"),
    ("31/01/2025", "KOPITIAM BEDOK SI SGP 31JAN 5264-7110-0000-0000", "12.80", "", "POS"),
    ("01/02/2025", "KOPITIAM BEDOK SI SGP 01FEB 5264-7110-0000-0000", "7.25", "", "POS"),
    ("14/02/2025", "IKEA TAMPINES SI SGP 14FEB 5264-7110-0000-0000", "250.00", "", "POS"),
    ("15/02/2025", "JOHN TAN", "30.00", "", "ICT"),
    ("16/02/2025", "JOHN TAN", "", "45.50", "ICT"),
    ("05/03/2025", "IKEA TAMPINES SI SGP 05MAR 5264-7110-0000-0000", "19.95", "", "POS"),
    ("31/03/2025", "SPOTIFY SI SGP 31MAR 5264-7110-0000-0000", "9.99", "", "MST"),
)
