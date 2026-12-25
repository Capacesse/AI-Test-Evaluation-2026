"""
Importing a statement: section 1 of TEST_PLAN.md.

These tests import into a real database file and read the stored rows back. What
the user is told on screen is in test_ui_upload.py.
"""

import re

import pytest

from core.transformer import describe_lines
from helpers import (
    HEADING,
    import_statement,
    known_bug,
    new_database,
    query,
    snapshot,
    statement,
    stored,
)

PURCHASE = "05/01/2025,KOPITIAM BEDOK,12.50,,POS"
SALARY = "25/01/2025,SALARY CREDIT ACME,,4200.00,IBG"
TRANSFER = "26/01/2025,PAYNOW TO JOHN TAN,80.00,,ICT"


@pytest.fixture
def db(tmp_path):
    return new_database(tmp_path / "finance.db")


# -- the ordinary case ------------------------------------------------------

def test_purchase_salary_and_transfer_are_each_stored_once(db):
    assert import_statement(db, statement(PURCHASE, SALARY, TRANSFER)) == (3, 0, [])
    assert stored(db) == [
        ("2025-01-05", -12.50, "KOPITIAM BEDOK"),
        ("2025-01-25", 4200.00, "SALARY CREDIT ACME"),
        ("2025-01-26", -80.00, "PAYNOW TO JOHN TAN"),
    ]


def test_known_bank_codes_are_stored_and_unknown_ones_are_left_blank(db):
    import_statement(db, statement(
        PURCHASE,
        "06/01/2025,LOWER CASE CODE,1.00,, pos ",
        "07/01/2025,NO SUCH CODE,1.00,,ZZZ",
        "08/01/2025,NO CODE,1.00,,",
    ))
    assert query(db, "SELECT description, transaction_code FROM Transactions ORDER BY transaction_date") == [
        ("KOPITIAM BEDOK", "POS"),
        ("LOWER CASE CODE", "POS"),
        ("NO SUCH CODE", None),
        ("NO CODE", None),
    ]


# -- importing again --------------------------------------------------------

def test_same_file_again_changes_nothing(db):
    content = statement(PURCHASE, SALARY, TRANSFER)
    import_statement(db, content)
    before = snapshot(db)
    assert import_statement(db, content) == (0, 3, [])
    assert snapshot(db) == before


def test_same_rows_with_dates_and_amounts_written_another_way_are_still_duplicates(db):
    import_statement(db, statement("05/01/2025,KOPITIAM BEDOK,1234.50,,POS"))
    again = statement('2025-01-05,KOPITIAM BEDOK,"1,234.50",,POS')
    assert import_statement(db, again) == (0, 1, [])


def test_overlapping_file_adds_only_the_new_rows(db):
    import_statement(db, statement(PURCHASE, SALARY))
    assert import_statement(db, statement(SALARY, TRANSFER)) == (1, 1, [])
    assert [row[2] for row in stored(db)] == [
        "KOPITIAM BEDOK", "SALARY CREDIT ACME", "PAYNOW TO JOHN TAN",
    ]


# -- rows that look alike ---------------------------------------------------

def test_two_identical_purchases_in_one_file_are_both_kept(db):
    twins = statement(PURCHASE, PURCHASE)
    assert import_statement(db, twins) == (2, 0, [])
    assert stored(db) == [("2025-01-05", -12.50, "KOPITIAM BEDOK")] * 2
    # and importing the pair again still adds nothing
    assert import_statement(db, twins) == (0, 2, [])
    assert len(stored(db)) == 2


def test_second_identical_purchase_in_a_later_file_is_added(db):
    import_statement(db, statement(PURCHASE))
    assert import_statement(db, statement(PURCHASE, PURCHASE)) == (1, 1, [])
    assert len(stored(db)) == 2


@pytest.mark.parametrize("lookalike", [
    pytest.param("06/01/2025,KOPITIAM BEDOK,12.50,,POS", id="another day"),
    pytest.param("05/01/2025,KOPITIAM BEDOK,12.51,,POS", id="one cent more"),
    pytest.param("05/01/2025,KOPITIAM SIMEI,12.50,,POS", id="another branch"),
    pytest.param("05/01/2025,KOPITIAM BEDOK,,12.50,POS", id="a refund of the same amount"),
])
def test_rows_that_differ_in_one_thing_are_all_kept(db, lookalike):
    import_statement(db, statement(PURCHASE))
    assert import_statement(db, statement(lookalike)) == (1, 0, [])
    assert len(stored(db)) == 2


# -- amounts ----------------------------------------------------------------

@pytest.mark.parametrize("withdrawal, deposit, expected", [
    ("12.34", "", -12.34),
    ("", "12.34", 12.34),
    ("0.01", "", -0.01),
    ("7", "", -7.00),
    ("1234567.89", "", -1234567.89),
    ('"1,234.50"', "", -1234.50),
    ("", '"1,234,567.89"', 1234567.89),
    ("25.00", "0.00", -25.00),
    ("0.00", "25.00", 25.00),
])
def test_amounts(db, withdrawal, deposit, expected):
    assert import_statement(db, statement(f"05/01/2025,SHOP,{withdrawal},{deposit},POS"))[0] == 1
    assert stored(db) == [("2025-01-05", expected, "SHOP")]


@pytest.mark.parametrize("withdrawal, deposit", [("", ""), ("0.00", ""), ("", "0"), ("0.00", "0.00")])
def test_rows_with_no_amount_are_dropped_and_not_called_unreadable(db, withdrawal, deposit):
    content = statement(f"04/01/2025,CARD CHECK,{withdrawal},{deposit},POS", PURCHASE)
    assert import_statement(db, content) == (1, 0, [])
    assert stored(db) == [("2025-01-05", -12.50, "KOPITIAM BEDOK")]


# -- dates ------------------------------------------------------------------

@pytest.mark.parametrize("written, expected", [
    # day first
    ("05/01/2025", "2025-01-05"),   # 5 January, not 1 May
    ("12/11/2025", "2025-11-12"),   # both numbers could be a month
    ("13/01/2025", "2025-01-13"),   # the first day that cannot be a month
    ("01/01/2025", "2025-01-01"),
    ("31/01/2025", "2025-01-31"),
    ("30/04/2025", "2025-04-30"),
    ("28/02/2025", "2025-02-28"),
    ("29/02/2024", "2024-02-29"),
    ("31/12/2025", "2025-12-31"),
    # year first
    ("2025-01-05", "2025-01-05"),
    ("2025/01/05", "2025-01-05"),
    ("2025-11-12", "2025-11-12"),   # must not be turned round
    ("2025/02/01", "2025-02-01"),
    ("2024-02-29", "2024-02-29"),
    ("2025-12-31", "2025-12-31"),
])
def test_dates(db, written, expected):
    import_statement(db, statement(f"{written},SHOP,1.00,,POS"))
    assert stored(db) == [(expected, -1.00, "SHOP")]


# -- rows that cannot be read -----------------------------------------------

UNREADABLE_DATES = [
    "29/02/2025", "31/04/2025", "32/01/2025", "00/01/2025", "2025-02-29", "2025-13-01", "SOON", "",
    pytest.param("01/13/2025", marks=known_bug(
        "a month-first date is taken as 13 January and the user is not told")),
]
UNREADABLE_AMOUNTS = ["abc", "12.3.4", '"12,34"', '"1,2345.00"']


@pytest.mark.parametrize("written", UNREADABLE_DATES)
def test_row_with_an_unreadable_date_is_left_out_and_its_line_reported(db, written):
    content = statement(PURCHASE, f"{written},BAD ROW,1.00,,POS", TRANSFER)
    assert import_statement(db, content) == (2, 0, [3])
    assert [row[2] for row in stored(db)] == ["KOPITIAM BEDOK", "PAYNOW TO JOHN TAN"]


@pytest.mark.parametrize("columns", ["{},", ",{}"], ids=["withdrawal", "deposit"])
@pytest.mark.parametrize("written", UNREADABLE_AMOUNTS)
def test_row_with_an_unreadable_amount_is_left_out_and_its_line_reported(db, written, columns):
    content = statement(PURCHASE, f"06/01/2025,BAD ROW,{columns.format(written)},POS", TRANSFER)
    assert import_statement(db, content) == (2, 0, [3])
    assert [row[2] for row in stored(db)] == ["KOPITIAM BEDOK", "PAYNOW TO JOHN TAN"]


def test_reported_lines_are_the_line_numbers_of_the_file(db):
    # Line 1 is blank, 2 is the heading, 3 good, 4 blank, 5 bad, 6 good, 7 bad.
    content = ("\n" + HEADING + "\n" + PURCHASE + "\n\nSOON,X,1.00,,POS\n" + TRANSFER
               + "\n07/01/2025,Y,abc,,POS\n").encode()
    assert import_statement(db, content) == (2, 0, [5, 7])


def test_a_fixed_file_adds_the_rows_that_were_left_out(db):
    import_statement(db, statement(PURCHASE, "SOON,TEA,2.00,,POS"))
    assert import_statement(db, statement(PURCHASE, "06/01/2025,TEA,2.00,,POS")) == (1, 1, [])
    assert stored(db) == [("2025-01-05", -12.50, "KOPITIAM BEDOK"), ("2025-01-06", -2.00, "TEA")]


@pytest.mark.parametrize("lines, numbers", [
    ([4], [4]),
    ([3, 4], [3, 4]),
    ([3, 4, 9], [3, 4, 9]),
    ([2, 3, 4, 5, 6, 7], [2, 3, 4, 5, 6, 7]),
    # Too many to list: the first five, then how many more.
    ([2, 3, 4, 5, 6, 7, 8], [2, 3, 4, 5, 6, 2]),
])
def test_the_message_names_every_line_or_says_how_many_more(lines, numbers):
    assert [int(n) for n in re.findall(r"\d+", describe_lines(lines))] == numbers


# -- files that are not a plain export --------------------------------------

def test_columns_in_another_order(db):
    content = statement(
        "POS,,12.50,KOPITIAM BEDOK,05/01/2025",
        "IBG,4200.00,,SALARY CREDIT ACME,25/01/2025",
        heading="Transaction Code,Deposit Amount,Withdrawal Amount,Description,Transaction Date",
    )
    assert import_statement(db, content) == (2, 0, [])
    assert stored(db) == [
        ("2025-01-05", -12.50, "KOPITIAM BEDOK"),
        ("2025-01-25", 4200.00, "SALARY CREDIT ACME"),
    ]


def test_file_saved_by_a_spreadsheet_on_windows(db):
    # A byte order mark at the start, Windows line ends, and trailing empty rows.
    content = b"\xef\xbb\xbf" + statement(PURCHASE, SALARY, ",,,,", ",,,,").replace(b"\n", b"\r\n")
    assert import_statement(db, content) == (2, 0, [])
    assert len(stored(db)) == 2


def test_row_without_a_description_is_still_imported(db):
    assert import_statement(db, statement("05/01/2025,,9.90,,POS")) == (1, 0, [])
    assert [row[:2] for row in stored(db)] == [("2025-01-05", -9.90)]


@pytest.mark.parametrize("heading, purchase, refund", [
    pytest.param("Transaction Date,Description,Withdrawals,Deposits",
                 "05/01/2025,SPOTIFY,9.90,", "06/01/2025,SPOTIFY,,9.90", id="OCBC"),
    pytest.param("Transaction Date,Transaction Desc,Withdrawal,Deposit",
                 "05/01/2025,SPOTIFY,9.90,", "06/01/2025,SPOTIFY,,9.90", id="UOB"),
])
def test_other_banks_named_in_the_error_message_can_be_imported(db, heading, purchase, refund):
    assert import_statement(db, statement(purchase, refund, heading=heading)) == (2, 0, [])
    assert stored(db) == [("2025-01-05", -9.90, "SPOTIFY"), ("2025-01-06", 9.90, "SPOTIFY")]


_COLUMNS = HEADING.split(",")
_VALUES = ["05/01/2025", "KOPITIAM BEDOK", "12.50", "", "POS"]


def _without(column: str) -> bytes:
    keep = [i for i, name in enumerate(_COLUMNS) if name != column]
    return statement(",".join(_VALUES[i] for i in keep), heading=",".join(_COLUMNS[i] for i in keep))


REJECTED = {
    **{f"no {column} column": _without(column) for column in _COLUMNS},
    "headings only": statement(),
    "empty": b"",
    "blank lines only": b"\n\n  \n",
    "no row has an amount": statement("05/01/2025,CARD CHECK,,,POS", "06/01/2025,CARD CHECK,0.00,,POS"),
    "no row can be read": statement("SOON,TEA,1.00,,POS", "06/01/2025,TEA,abc,,POS"),
    "a letter": b"Dear customer,\nyour statement is ready.\n",
    "another spreadsheet": b"name,age\nBob,30\n",
    "a picture": b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe\x00",
    "commas that split the amount": statement("05/01/2025,KOPITIAM BEDOK,1,234.50,,POS"),
}


@pytest.mark.parametrize("content", REJECTED.values(), ids=REJECTED.keys())
def test_rejected_file_gives_a_reason_and_changes_nothing(db, content):
    import_statement(db, statement(PURCHASE))
    before = snapshot(db)
    # The dashboard shows the text of a ValueError as "why the file was rejected".
    with pytest.raises(ValueError, match=r"\w{3}"):
        import_statement(db, content)
    assert snapshot(db) == before


@pytest.mark.parametrize("content, reason", [
    (_without("Deposit Amount"), "deposit"),
    (_without("Transaction Date"), "date"),
    (_without("Description"), "description"),
    (statement(), "no transactions"),
    (statement("SOON,TEA,1.00,,POS", "06/01/2025,TEA,abc,,POS"), "2 and 3"),
    (b"name,age\nBob,30\n", "unsupported"),
], ids=["deposit", "date", "description", "headings only", "unreadable lines", "not a statement"])
def test_the_reason_says_what_is_wrong(content, reason):
    with pytest.raises(ValueError, match=f"(?i){reason}"):
        import_statement(":memory:", content)
