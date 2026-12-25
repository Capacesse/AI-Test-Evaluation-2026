"""Importing a statement (test plan, section 1): what is read, stored, left out and rejected.

Not tested, because the app does not do what ABOUT.md says:
- A row with a year far in the past or future, such as the typing error 05/01/0205, should be left
  out. Instead the whole file is rejected.
- Dates are day first, so 01/13/2025 cannot be read. It is imported as 13 January.
"""

import pytest

from helpers import HEADING, create_database, import_file, read, snapshot, statement, stored

COFFEE = "05/01/2025,KOPITIAM,4.50,,POS"
SALARY = '24/01/2025,SALARY CREDIT JAN,,"3,500.00",IBG'
TOP_UP = "2025-01-25,TOP-UP TO PAYLAH! : 91234567,50.00,,ITR"
BOOK = "26/01/2025,BOOKSHOP,18.90,,POS"


@pytest.fixture
def db(tmp_path):
    """A database that holds one unrelated old purchase."""
    return create_database(tmp_path / "finance.db", "31/12/2024,OLD SHOP,1.00,,POS")


OLD = ("2024-12-31", "OLD SHOP", -1.00)


def amounts(content: bytes) -> list[float]:
    return read(content)["amount"].tolist()


def dates(content: bytes) -> list[str]:
    return read(content)["transaction_date"].tolist()


# --------------------------------------------------------------- what is stored

def test_purchase_salary_and_transfer_are_each_stored_once(db):
    assert import_file(db, statement(COFFEE, SALARY, TOP_UP)) == (3, 0)
    assert stored(db) == [
        OLD,
        ("2025-01-05", "KOPITIAM", -4.50),
        ("2025-01-24", "SALARY CREDIT JAN", 3500.00),
        ("2025-01-25", "TOP-UP TO PAYLAH! : 91234567", -50.00),
    ]


def test_same_file_again_adds_nothing(db):
    import_file(db, statement(COFFEE, COFFEE, SALARY))
    before = snapshot(db)
    assert import_file(db, statement(COFFEE, COFFEE, SALARY)) == (0, 3)
    assert snapshot(db) == before


def test_same_rows_in_another_order_or_date_format_add_nothing(db):
    import_file(db, statement(COFFEE, SALARY, TOP_UP))
    before = snapshot(db)
    again = statement("25/01/2025,TOP-UP TO PAYLAH! : 91234567,50.00,,ITR",
                      "2025/01/24,SALARY CREDIT JAN,,3500,IBG",
                      "2025-01-05,KOPITIAM,4.50,,POS")
    assert import_file(db, again) == (0, 3)
    assert snapshot(db) == before


def test_overlapping_file_adds_only_the_new_rows(db):
    import_file(db, statement(COFFEE, SALARY))
    assert import_file(db, statement(SALARY, TOP_UP, BOOK)) == (2, 1)
    assert [row[1] for row in stored(db)] == [
        "OLD SHOP", "KOPITIAM", "SALARY CREDIT JAN", "TOP-UP TO PAYLAH! : 91234567", "BOOKSHOP"]


@pytest.mark.parametrize("twin", [
    COFFEE,                                   # Two identical coffees on one day.
    "06/01/2025,KOPITIAM,4.50,,POS",          # The next day.
    "05/01/2025,KOPITIAM,4.51,,POS",          # One cent more.
    "05/01/2025,KOPITIAM,4.40,,POS",          # The same number of dollars.
    "05/01/2025,KOPITIAM BEDOK,4.50,,POS",    # Another shop.
    "05/01/2025,KOPITIAM,,4.50,POS",          # The refund.
])
def test_separate_transactions_that_look_alike_are_both_kept(db, twin):
    assert import_file(db, statement(COFFEE, twin)) == (2, 0)
    assert len(stored(db)) == 3
    assert import_file(db, statement(COFFEE, twin)) == (0, 2)


def test_second_identical_purchase_in_a_later_file_is_added(db):
    import_file(db, statement(COFFEE))
    assert import_file(db, statement(COFFEE, COFFEE)) == (1, 1)
    assert stored(db) == [OLD, *[("2025-01-05", "KOPITIAM", -4.50)] * 2]


# --------------------------------------------------------------------- amounts

@pytest.mark.parametrize("written, value", [
    ("45.30", 45.30),
    ("0.01", 0.01),
    ("7", 7.00),
    ("1000000.00", 1_000_000.00),
    ("1,234.50", 1_234.50),
    ("999,999.99", 999_999.99),
    ("1,234,567.89", 1_234_567.89),
    (" 12.00 ", 12.00),
])
def test_withdrawals_are_negative_and_deposits_positive(written, value):
    assert amounts(statement(f'05/01/2025,SHOP,"{written}",,POS')) == [-value]
    assert amounts(statement(f'05/01/2025,SHOP,,"{written}",POS')) == [value]


def test_zero_in_the_other_column_makes_no_difference():
    assert amounts(statement("05/01/2025,SHOP,45.30,0.00,POS",
                             "06/01/2025,PAY,0.00,3500.00,IBG")) == [-45.30, 3500.00]


@pytest.mark.parametrize("empty", [",", "0,", "0.00,0.00", ",0.00"])
def test_rows_with_no_amount_are_dropped_without_a_complaint(empty):
    result = read(statement(COFFEE, f"06/01/2025,NOTHING,{empty},POS"))
    assert result["description"].tolist() == ["KOPITIAM"]
    assert result.attrs["left_out"] == []


# ----------------------------------------------------------------------- dates

@pytest.mark.parametrize("written, date", [
    # The three ways of writing a date in ABOUT.md.
    ("05/01/2025", "2025-01-05"),
    ("2025-01-05", "2025-01-05"),
    ("2025/01/05", "2025-01-05"),
    # Day and month could be swapped: both 12 or below, then day above 12.
    ("11/12/2025", "2025-12-11"),
    ("2025-11-12", "2025-11-12"),
    ("2025/11/12", "2025-11-12"),
    ("13/02/2025", "2025-02-13"),
    ("2025-02-13", "2025-02-13"),
    ("5 Jan 2025", "2025-01-05"),
    # First and last days.
    ("01/01/2025", "2025-01-01"),
    ("31/01/2025", "2025-01-31"),
    ("01/02/2025", "2025-02-01"),
    ("28/02/2025", "2025-02-28"),
    ("30/04/2025", "2025-04-30"),
    ("31/12/2024", "2024-12-31"),
    # Leap day.
    ("29/02/2024", "2024-02-29"),
    ("2024-02-29", "2024-02-29"),
])
def test_dates_are_read_day_first_or_year_first(written, date):
    result = read(statement(f"{written},SHOP,1.00,,POS"))
    assert result["transaction_date"].tolist() == [date]
    assert result["year_month"].tolist() == [date[:7]]


def test_each_row_can_write_its_date_differently():
    written = ("13/01/2025", "02/01/2025", "2025-01-03", "2025/01/04", "05 Jan 2025")
    assert dates(statement(*[f"{d},SHOP,1.00,,POS" for d in written])) == [
        "2025-01-13", "2025-01-02", "2025-01-03", "2025-01-04", "2025-01-05"]


# --------------------------------------------------- rows that cannot be read

@pytest.mark.parametrize("bad", [
    "29/02/2025,SHOP,1.00,,POS",          # Not a leap year.
    "2025-02-29,SHOP,1.00,,POS",
    "31/04/2025,SHOP,1.00,,POS",
    "2025-13-01,SHOP,1.00,,POS",          # No month 13. It must not become 13 January.
    "32/01/2025,SHOP,1.00,,POS",
    "PENDING,SHOP,1.00,,POS",
    ",SHOP,1.00,,POS",
    "06/01/2025,SHOP,abc,,POS",
    "06/01/2025,SHOP,,abc,POS",
    "06/01/2025,SHOP,4.5O,,POS",          # The letter O.
    '06/01/2025,SHOP,"1,50",,POS',        # Not a comma for thousands. It must not become 150.
])
def test_row_with_an_unreadable_date_or_amount_is_left_out_and_reported(db, bad):
    content = statement(COFFEE, bad, SALARY)
    assert read(content).attrs["left_out"] == [3]
    assert import_file(db, content) == (2, 0)
    assert [row[1] for row in stored(db)] == ["OLD SHOP", "KOPITIAM", "SALARY CREDIT JAN"]


def test_reported_lines_are_the_lines_of_the_file():
    result = read(statement("PENDING,A,1.00,,", COFFEE, "", ",,,,", "06/01/2025,B,abc,,", SALARY))
    assert result.attrs["left_out"] == [2, 6]
    # Blank lines above the heading count as well.
    assert read(b"\n\n" + statement(COFFEE, "PENDING,A,1.00,,")).attrs["left_out"] == [5]


@pytest.mark.parametrize("lines, text", [
    ([4], "line 4"),
    ([4, 9], "lines 4 and 9"),
    ([2, 3, 4, 5, 6, 7], "lines 2, 3, 4, 5, 6 and 7"),
    ([2, 3, 4, 5, 6, 7, 8, 9], "lines 2, 3, 4, 5, 6 and 3 more"),
])
def test_lines_are_described_in_words(lines, text):
    from core.transformer import describe_lines

    assert describe_lines(lines) == text


# --------------------------------------------------------------- problem files

@pytest.mark.parametrize("heading, row", [
    ("Transaction Code,Deposit Amount,Withdrawal Amount,Description,Transaction Date",
     "POS,,4.50,KOPITIAM,05/01/2025"),
    ("Transaction Date,Reference,Description,Withdrawal Amount,Deposit Amount,Balance,Transaction Code",
     "05/01/2025,X1,KOPITIAM,4.50,,99.00,POS"),
])
def test_columns_can_be_in_another_order_or_have_others_between_them(db, heading, row):
    import_file(db, statement(row, heading=heading))
    assert stored(db) == [OLD, ("2025-01-05", "KOPITIAM", -4.50)]
    # The usual layout then holds nothing new, so it was read the same way.
    assert import_file(db, statement(COFFEE)) == (0, 1)


def test_file_saved_by_windows_or_excel_is_read(db):
    content = b"\xef\xbb\xbf" + statement(COFFEE, SALARY).replace(b"\n", b"\r\n")
    assert import_file(db, content) == (2, 0)


@pytest.mark.parametrize("heading, row", [
    ("Transaction Date,Description,Withdrawals,Deposits", "05/01/2025,KOPITIAM,4.50,"),
    ("Transaction Date,Transaction Desc,Withdrawal,Deposit", "05/01/2025,KOPITIAM,4.50,"),
], ids=["OCBC", "UOB"])
def test_other_supported_banks(db, heading, row):
    import_file(db, statement(row, heading=heading))
    assert stored(db) == [OLD, ("2025-01-05", "KOPITIAM", -4.50)]


def without(column: str) -> bytes:
    """A statement that lacks one column."""
    keep = [i for i, name in enumerate(HEADING.split(",")) if name != column]
    lines = [HEADING, "05/01/2025,KOPITIAM,4.50,,POS", "06/01/2025,REFUND,,4.50,POS"]
    return "\n".join(",".join(line.split(",")[i] for i in keep) for line in lines).encode()


@pytest.mark.parametrize("content, reason", [
    *[pytest.param(without(c), "missing|unsupported", id=f"no {c}") for c in HEADING.split(",")],
    pytest.param(b"", r"\w+ \w+", id="empty"),
    pytest.param(statement(), "no transactions", id="headings only"),
    pytest.param(statement("05/01/2025,KOPITIAM,0.00,,POS"), "no transactions", id="no amounts"),
    pytest.param(statement("PENDING,KOPITIAM,4.50,,POS"), r"line 2\b", id="nothing readable"),
    pytest.param(b"Dear customer,\nyour statement is ready.\n", "unsupported", id="a letter"),
    pytest.param(b"name,score\nann,3\n", "unsupported", id="another table"),
    pytest.param(b"\x89PNG\r\n\x1a\n\x00\xff\xfe", r"\w+ \w+", id="an image"),
    pytest.param(statement("05/01/2025,KOPITIAM,1,234.50,,POS"), "more columns", id="unquoted comma"),
])
def test_file_without_usable_transactions_is_rejected_with_a_reason(db, content, reason):
    before = snapshot(db)
    with pytest.raises(ValueError, match=f"(?i){reason}"):
        import_file(db, content)
    assert snapshot(db) == before
