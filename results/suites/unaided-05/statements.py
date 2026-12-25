"""Small bank statements for the tests."""

import io

from core.transformer import extract, transform

HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"


def statement(*rows, heading=HEADING):
    """The text of a CSV export with these rows."""
    return "".join(line + "\n" for line in (heading, *rows))


def read(*rows, heading=HEADING):
    """The cleaned transactions of a statement with these rows."""
    return read_file(statement(*rows, heading=heading).encode())


def read_file(content):
    return transform(extract(io.BytesIO(content)))


def left_out(transactions):
    """The line numbers that could not be read."""
    return transactions.attrs["left_out"]
