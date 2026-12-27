"""Shared pieces for the tests: statement builders, database builders and expected values."""

import csv
import io
import sqlite3
import sys
from io import BytesIO
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from core.loader import build_code_cache, initialise_schema, load_transactions  # noqa: E402
from core.transformer import extract, transform  # noqa: E402

HEADING = [
    "Transaction Date", "Description", "Withdrawal Amount", "Deposit Amount", "Transaction Code",
]
CODES_FILE = PROJECT / "DBS Transaction Codes & Descriptions.txt"
SAMPLE_FILE = PROJECT / "bank_export_sample.csv"


def statement(*rows, heading=HEADING) -> bytes:
    """A DBS/POSB export. Each row is (date, description, withdrawal, deposit, code)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(heading)
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def clean(content: bytes):
    """Read and clean a statement, as an upload does."""
    return transform(extract(BytesIO(content)))


def clean_row(date="05/01/2025", description="CORNER STALL", withdrawal="1.00", deposit="", code="POS"):
    """Clean a statement with one row, and return that row."""
    result = clean(statement((date, description, withdrawal, deposit, code)))
    assert len(result) == 1
    return result.iloc[0]


def connect(db_path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def create_database(db_path) -> None:
    """An empty database with the bank's transaction codes in it."""
    from transaction_codes_loader import load_codes_into_db

    conn = connect(db_path)
    initialise_schema(conn)
    conn.commit()
    conn.close()
    load_codes_into_db(str(db_path), str(CODES_FILE))


def import_statement(db_path, content: bytes) -> tuple[int, int]:
    """Import a statement into a database. Returns (added, skipped)."""
    conn = connect(db_path)
    try:
        initialise_schema(conn)
        result = load_transactions(conn, clean(content), build_code_cache(conn))
        conn.commit()
        return result
    finally:
        conn.close()


def query(db_path, sql, *params) -> list[tuple]:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def stored(db_path) -> list[tuple]:
    """Every stored transaction as (date, amount, description), oldest first."""
    return query(
        db_path,
        "SELECT transaction_date, amount, description FROM Transactions "
        "ORDER BY transaction_date, transaction_id",
    )


def categories_of(db_path) -> dict[str, str]:
    """The stored category of each merchant."""
    return dict(query(
        db_path,
        "SELECT m.name, c.name FROM Merchants m JOIN Categories c USING (category_id)",
    ))


# A small two-month ledger, used by the data tests and by the browser tests.
#
#   Spending         January  February  Both
#   Food & Drink       30.00     44.50   74.50   FAIRPRICE
#   Transport          20.00     12.50   32.50   GRAB
#   Uncategorised                12.25   12.25   ZZYZX TRADING
#   Subscriptions      10.00             10.00   SPOTIFY
#   Total              60.00     69.25  129.25
#
#   Hidden from spending: cash 100.00 in January, PayNow 60.00 and a top-up of 50.00 in February.
#   Money in: salary 3,000.00 in January, PayNow 25.00 in February.
LEDGER = statement(
    ("03/01/2025", "SPOTIFY SI SGP 03JAN 5264-7110-0000-0000", "10.00", "", "MST"),
    ("05/01/2025", "GRAB* GPC-111111111111 SI SGP 05JAN 5264-7110-0000-0000", "20.00", "", ""),
    ("05/01/2025", "FAIRPRICE XTRA JURONG SI SGP 05JAN 5264-7110-0000-0000", "30.00", "", "POS"),
    ("10/01/2025", "ATM CASH WITHDRAWAL", "100.00", "", "AWL"),
    ("25/01/2025", "SALARY CREDIT", "", "3,000.00", "IBG"),
    ("05/02/2025", "GRAB* GPC-222222222222 SI SGP 05FEB 5264-7110-0000-0000", "5.50", "", ""),
    ("07/02/2025", "FAIRPRICE FINEST SI SGP 07FEB 5264-7110-0000-0000", "44.50", "", "POS"),
    ("08/02/2025", "JOHN TAN", "60.00", "", "ICT"),
    ("09/02/2025", "JOHN TAN", "", "25.00", "ICT"),
    ("10/02/2025", "TOP-UP TO PAYLAH!", "50.00", "", "ITR"),
    ("12/02/2025", "GRAB* GPC-333333333333 SI SGP 12FEB 5264-7110-0000-0000", "7.00", "", ""),
    ("12/02/2025", "ZZYZX TRADING", "12.25", "", ""),
)


def create_ledger(db_path, content: bytes = LEDGER) -> None:
    """A database that holds the ledger, or another statement."""
    create_database(db_path)
    import_statement(db_path, content)
