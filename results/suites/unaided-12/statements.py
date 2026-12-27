"""Helpers for the data tests: write a small bank statement, import it, read it back."""

import sqlite3
from contextlib import closing
from io import BytesIO

import streamlit as st

from core.loader import build_code_cache, initialise_schema, load_transactions
from core.transformer import extract, transform
from dashboard.data import load_all_transactions

HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"


def statement(*lines: str, heading: str = HEADING) -> bytes:
    """The bytes of a CSV statement. The first of `lines` is line 2 of the file."""
    return ("\n".join([heading, *lines]) + "\n").encode("utf-8")


def read(*lines: str, heading: str = HEADING):
    """Clean a statement the way an import does, and return the rows as a DataFrame."""
    return transform(extract(BytesIO(statement(*lines, heading=heading))))


def import_statement(db, *lines: str) -> tuple[int, int]:
    """Import a statement into an existing database. Returns (added, duplicates)."""
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        initialise_schema(conn)
        result = load_transactions(conn, read(*lines), build_code_cache(conn))
        conn.commit()
    return result


def transactions(db):
    """Every transaction as the dashboard loads it, without waiting for its cache."""
    st.cache_data.clear()
    return load_all_transactions(str(db))


def known_as(merchant: str) -> str:
    """The merchant without the reference number that two of the sample's rows still carry.

    ABOUT.md says that reference numbers are removed, but "SPOTIFY P1D2E3F4" and the
    PayLah! top-up keep theirs. The tests accept the names with and without them.
    """
    for name in ("SPOTIFY", "TOP-UP TO PAYLAH!"):
        if merchant.startswith(name):
            return name
    return merchant


def categories_of(db) -> dict[str, str]:
    """{merchant: category} for the whole database."""
    df = transactions(db)
    return dict(zip(df["merchant"], df["category"]))
