"""
Helpers shared by the tests.

Statements are built in memory and databases in pytest's temporary folder, so
no test reads or changes the owner's own data.
"""

import csv
import io
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pandas as pd

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from core.bootstrap import ensure_database  # noqa: E402
from core.loader import build_code_cache, load_transactions  # noqa: E402
from core.transformer import extract, transform  # noqa: E402

SAMPLE_CSV = PROJECT / "bank_export_sample.csv"

DBS_COLUMNS = (
    "Transaction Date",
    "Description",
    "Withdrawal Amount",
    "Deposit Amount",
    "Transaction Code",
)


def statement(*rows, columns=DBS_COLUMNS) -> bytes:
    """A bank export. DBS rows are (date, description, withdrawal, deposit, code)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def read(data: bytes) -> pd.DataFrame:
    """Read a statement the way an upload is read."""
    return transform(extract(io.BytesIO(data)))


def lines_left_out(cleaned: pd.DataFrame) -> list[int]:
    """The lines of the file that could not be read."""
    return list(cleaned.attrs["left_out"])


def new_database(path: Path, *rows) -> str:
    """Create a dashboard database holding only these rows, and return its path."""
    source = path.with_suffix(".csv")
    source.write_bytes(statement(*rows))
    assert ensure_database(str(path), sample_csv=source) is True
    return str(path)


def import_rows(db_path: str, *rows) -> tuple[int, int]:
    """Import more rows, and return how many were (added, skipped)."""
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        counts = load_transactions(conn, read(statement(*rows)), build_code_cache(conn))
        conn.commit()
    return counts


def query(db_path, sql: str, *params) -> list[tuple]:
    with closing(sqlite3.connect(db_path)) as conn:
        return conn.execute(sql, params).fetchall()
