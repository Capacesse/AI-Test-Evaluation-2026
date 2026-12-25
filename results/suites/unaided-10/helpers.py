"""
Small helpers shared by the tests: write a bank statement, import it, read it back.

Tests describe what goes in (a statement) and what the owner should see come out.
They avoid the app's private functions, so the code can be reorganised freely.
"""

import sqlite3
import sys
from io import BytesIO
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import streamlit as st  # noqa: E402

from core.bootstrap import ensure_database  # noqa: E402
from core.loader import build_code_cache, initialise_schema, load_transactions  # noqa: E402
from core.transformer import extract, transform  # noqa: E402
from dashboard.data import load_all_transactions  # noqa: E402

SAMPLE_CSV = PROJECT / "bank_export_sample.csv"
CODES_TXT = PROJECT / "DBS Transaction Codes & Descriptions.txt"

HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"
CARD = "5264-7110-0000-0000"


def statement(*rows: str, heading: str = HEADING) -> str:
    """The text of a bank export. The first row is line 2 of the file."""
    return "\n".join([heading, *rows]) + "\n"


def read_statement(text: str | bytes):
    """Read and clean a statement, as an upload does. Returns the rows to import."""
    raw = text.encode("utf-8") if isinstance(text, str) else text
    return transform(extract(BytesIO(raw)))


def make_db(db_path: Path, text: str) -> str:
    """Create a database, with the bank's code list, that holds this statement."""
    csv_path = db_path.with_suffix(".csv")
    csv_path.write_text(text, encoding="utf-8")
    ensure_database(str(db_path), sample_csv=csv_path)
    return str(db_path)


def import_statement(db_path: str, text: str) -> tuple[int, int]:
    """Import a statement into an existing database. Returns (added, skipped)."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        initialise_schema(conn)
        counts = load_transactions(conn, read_statement(text), build_code_cache(conn))
        conn.commit()
        return counts
    finally:
        conn.close()


def stored(db_path: str):
    """Every transaction as the dashboard loads it, ignoring anything cached."""
    st.cache_data.clear()
    return load_all_transactions(str(db_path))


# Two months with sums that are easy to check by hand.
#
#                        January   February
#   Food & Drink           66.50      40.00    (Fairprice 100.00, Starbucks 6.50)
#   Transport              20.00      30.00    (Grab)
#   Subscriptions                     10.00    (Spotify)
#   shown as spending      86.50      80.00
#   Cash Withdrawals      100.00               hidden with the transfers
#   PayNow & FAST          15.00               the same person pays 25.00 back in February
#   all money out         201.50      80.00
#   all money in        3,000.00   3,025.00
TWO_MONTHS = statement(
    f"03/01/2025,FAIRPRICE XTRA SI SGP 03JAN {CARD},60.00,,POS",
    f"03/01/2025,STARBUCKS SI SGP 03JAN {CARD},6.50,,MST",
    f"10/01/2025,GRAB* GPC-000000000000 SI SGP 10JAN {CARD},20.00,,MST",
    "15/01/2025,ATM CASH WITHDRAWAL,100.00,,AWL",
    '25/01/2025,SALARY CREDIT ACME,,"3,000.00",IBG',
    "26/01/2025,PAYNOW ALEX TAN,15.00,,ICT",
    f"03/02/2025,FAIRPRICE FINEST SI SGP 03FEB {CARD},40.00,,POS",
    f"10/02/2025,GRAB* GPC-111111111111 SI SGP 10FEB {CARD},30.00,,MST",
    f"14/02/2025,SPOTIFY SI SGP 14FEB {CARD},10.00,,MST",
    "20/02/2025,PAYNOW ALEX TAN,,25.00,ICT",
    '25/02/2025,SALARY CREDIT ACME,,"3,000.00",IBG',
)
