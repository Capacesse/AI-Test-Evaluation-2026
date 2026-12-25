"""Small helpers shared by the tests: write a statement, import it, look at the result."""

import csv
import io
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from core.bootstrap import ensure_database  # noqa: E402
from core.loader import (  # noqa: E402
    build_code_cache,
    initialise_schema,
    load_transactions,
)
from core.transformer import extract, transform  # noqa: E402

SAMPLE_CSV = PROJECT / "bank_export_sample.csv"
CODES_TXT = PROJECT / "DBS Transaction Codes & Descriptions.txt"

DBS_HEADING = (
    "Transaction Date", "Description", "Withdrawal Amount", "Deposit Amount", "Transaction Code",
)


def statement(*rows, heading=DBS_HEADING) -> str:
    """The text of a bank export. A row is (date, description, withdrawal, deposit, code)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(heading)
    writer.writerows(rows)
    return out.getvalue()


def clean(text: str):
    """Read and clean a statement the way an upload does."""
    return transform(extract(io.BytesIO(text.encode("utf-8"))))


def build_database(db_path, text: str) -> None:
    """Create a database that holds one statement, with the bank's real code list."""
    csv_file = Path(db_path).with_name("first_statement.csv")
    csv_file.write_text(text, encoding="utf-8")
    assert ensure_database(str(db_path), sample_csv=csv_file) is True


def import_statement(db_path, text: str) -> tuple[int, int]:
    """Add a statement to an existing database. Returns (added, already there)."""
    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        initialise_schema(conn)
        result = load_transactions(conn, clean(text), build_code_cache(conn))
        conn.commit()
    return tuple(result)


def query(db_path, sql: str, *params) -> list[tuple]:
    with closing(sqlite3.connect(db_path)) as conn:
        return conn.execute(sql, params).fetchall()


def count_transactions(db_path) -> int:
    return query(db_path, "SELECT COUNT(*) FROM Transactions")[0][0]


def merchant_categories(db_path) -> dict[str, str]:
    """The category that is stored for each merchant."""
    return dict(query(
        db_path,
        "SELECT m.name, c.name FROM Merchants m JOIN Categories c ON c.category_id = m.category_id",
    ))
