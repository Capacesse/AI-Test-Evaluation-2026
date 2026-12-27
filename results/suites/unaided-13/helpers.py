"""Statements, databases and small readers shared by the tests."""

import sqlite3
import sys
from contextlib import closing
from io import BytesIO
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import streamlit as st

from core.bootstrap import ensure_database
from core.loader import build_code_cache, initialise_schema, load_transactions
from core.transformer import extract, transform

HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"
CARD = "5264-7110-0000-0000"

# Two months that touch every part of the dashboard. The figures the tests
# expect from it are worked out by hand, not by the app.
#
#             spending                            hidden from spending by default
# January     FAIRPRICE 40.25, SPOTIFY 9.90,      cash 200.00, salary +3,000.00
#             GRAB 15.50
# February    FAIRPRICE 60.00, MYSTERY PLACE      PayNow 30.00 and +45.00,
#             12.00, CORNER STORE 1,234.50        PayLah! top-up 50.00
TWO_MONTHS_ROWS = (
    f"05/01/2025,NTUC FAIRPRICE SI SGP 05JAN {CARD},40.25,,POS",
    f"05/01/2025,SPOTIFY SI SGP 05JAN {CARD},9.90,,MST",
    f"12/01/2025,GRAB* GPC-000000000001 SI SGP 12JAN {CARD},15.50,,",
    '25/01/2025,SALARY CREDIT,,"3,000.00",IBG',
    "28/01/2025,ATM CASH WITHDRAWAL,200.00,,AWL",
    f"05/02/2025,NTUC FAIRPRICE SI SGP 05FEB {CARD},60.00,,POS",
    "05/02/2025,MYSTERY PLACE,12.00,,",
    "10/02/2025,JOHN TAN,30.00,,ICT",
    "11/02/2025,JOHN TAN,,45.00,ICT",
    "12/02/2025,TOP-UP TO PAYLAH!,50.00,,ITR",
    '14/02/2025,CORNER STORE,"1,234.50",,POS',
)


def statement(*rows: str) -> str:
    """The text of a DBS/POSB export with these rows."""
    return "\n".join((HEADING, *rows)) + "\n"


TWO_MONTHS = statement(*TWO_MONTHS_ROWS)


def read_statement(text: str):
    """Read and clean a statement the way an upload does."""
    return transform(extract(BytesIO(text.encode("utf-8"))))


def new_database(db: Path, text: str) -> str:
    """Create a database, with the bank's codes, from this statement."""
    source = db.with_suffix(".csv")
    source.write_text(text, encoding="utf-8")
    ensure_database(str(db), sample_csv=source)
    return str(db)


def import_statement(db, text: str) -> tuple[int, int]:
    """Add a statement to a database. Returns (inserted, skipped)."""
    clean = read_statement(text)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        initialise_schema(conn)
        result = load_transactions(conn, clean, build_code_cache(conn))
        conn.commit()
    st.cache_data.clear()
    return result


def query(db, sql: str, *values) -> list[tuple]:
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute(sql, values).fetchall()


def count_transactions(db) -> int:
    return query(db, "SELECT COUNT(*) FROM Transactions")[0][0]


def category_of(db, merchant: str) -> str:
    """The category stored for a merchant."""
    return query(
        db,
        "SELECT c.name FROM Merchants m JOIN Categories c USING (category_id) WHERE m.name = ?",
        merchant,
    )[0][0]
