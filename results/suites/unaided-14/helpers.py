"""Things shared by the tests: a small bank statement and ways to load it."""

import sys
from io import BytesIO
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from core.bootstrap import ensure_database  # noqa: E402
from core.transformer import extract, transform  # noqa: E402

HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"
CARD = "5264-7110-0000-0000"

# Two months with at least one transaction for each rule in ABOUT.md. Many days
# are 12 or lower, so that reading a date month first would move it.
TWO_MONTHS = (
    f"04/11/2024,FAIRPRICE XTRA JURONG SI SGP 04NOV {CARD},40.00,,POS",
    f"09/11/2024,GRAB* GPC-000000000000 SI SGP 09NOV {CARD},12.50,,",
    f"15/11/2024,SPOTIFY SI SGP 15NOV {CARD},9.90,,MST",
    '20/11/2024,SALARY CREDIT NOV,,"2,000.00",IBG',
    "21/11/2024,PAYNOW TRANSFER JOHN TAN,30.00,,ICT",
    "22/11/2024,ATM CASH WITHDRAWAL,100.00,,AWL",
    f"04/12/2024,FAIRPRICE XTRA JURONG SI SGP 04DEC {CARD},60.25,,POS",
    "05/12/2024,AIA PREMIUM,150.00,,AIA",
    f"10/12/2024,GRAB* GPC-000000000000 SI SGP 10DEC {CARD},7.50,,",
    "11/12/2024,PAYNOW TRANSFER JOHN TAN,,25.00,ICT",
    "12/12/2024,TOP-UP TO PAYLAH!,20.00,,ITR",
    "30/12/2024,MYSTERY SHOP,5.55,,",
)

# What those rows add up to, worked out by hand.
SPENT_BY_CATEGORY = {
    "Food & Drink": 100.25,
    "Transport": 20.00,
    "Subscriptions": 9.90,
    "Insurance": 150.00,
    "Uncategorised": 5.55,
}
HIDDEN_BY_CATEGORY = {
    "PayNow & FAST": 30.00,
    "Cash Withdrawals": 100.00,
    "Transfers": 20.00,
}


def statement(*rows: str, heading: str = HEADING) -> bytes:
    """A bank export with these rows, as the bytes of a CSV file."""
    return "\n".join([heading, *rows, ""]).encode("utf-8")


def read(*rows: str, heading: str = HEADING):
    """Read and clean a statement with these rows."""
    return transform(extract(BytesIO(statement(*rows, heading=heading))))


def build_database(path: Path, *rows: str) -> str:
    """Make a new database from a statement with these rows."""
    csv_path = path.with_suffix(".csv")
    csv_path.write_bytes(statement(*rows))
    assert ensure_database(str(path), sample_csv=csv_path) is True
    return str(path)
