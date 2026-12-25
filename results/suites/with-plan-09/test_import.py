"""Importing a statement: what is stored, what is left out and what is rejected."""

import re

import pytest
from support import (
    COLUMNS, build_database, import_statement, query, read_statement, snapshot, statement, stored,
)

from core.transformer import describe_lines

FIRST = statement(("01/01/2025", "FIRST ROW", "1.00", "", "POS"))


@pytest.fixture
def db(tmp_path):
    """A database that already holds one transaction of 1.00 on 1 January 2025."""
    return build_database(tmp_path / "finance.db", FIRST)


def cleaned(content):
    """(date, amount) of every row that would be imported."""
    df = read_statement(content)
    return list(zip(df["transaction_date"], df["amount"]))


# -- what is stored ---------------------------------------------------------

def test_purchase_salary_and_transfer_are_each_stored_once(db):
    added = import_statement(db, statement(
        ("05/01/2025", "KFC JURONG", "12.50", "", "POS"),
        ("06/01/2025", "ACME SALARY", "", "3,500.00", "IBG"),
        ("07/01/2025", "PAYNOW TO BOB", "40.05", "", "ICT"),
    ))

    assert added == (3, 0)
    assert stored(db)[1:] == [
        ("2025-01-05", -12.50, "KFC JURONG"),
        ("2025-01-06", 3500.00, "ACME SALARY"),
        ("2025-01-07", -40.05, "PAYNOW TO BOB"),
    ]


def test_same_file_again_adds_nothing(db):
    july = statement(
        ("05/07/2025", "KFC", "12.50", "", "POS"),
        ("06/07/2025", "ACME SALARY", "", "3500.00", "IBG"),
    )
    assert import_statement(db, july) == (2, 0)
    before = snapshot(db)

    assert import_statement(db, july) == (0, 2)
    assert snapshot(db) == before


def test_overlapping_file_adds_only_the_new_rows(db):
    import_statement(db, statement(
        ("05/07/2025", "KFC", "12.50", "", "POS"),
        ("06/07/2025", "IKEA", "80.00", "", "POS"),
    ))

    assert import_statement(db, statement(
        ("06/07/2025", "IKEA", "80.00", "", "POS"),
        ("07/07/2025", "GRAB", "9.90", "", ""),
    )) == (1, 1)
    assert stored(db)[1:] == [
        ("2025-07-05", -12.50, "KFC"),
        ("2025-07-06", -80.00, "IKEA"),
        ("2025-07-07", -9.90, "GRAB"),
    ]


def test_overlap_is_recognised_when_dates_and_amounts_are_written_differently(db):
    import_statement(db, statement(("05/07/2025", "IKEA", "1,234.50", "", "POS")))

    assert import_statement(db, statement(("2025-07-05", " ikea ", "1234.50", "", "POS"))) == (0, 1)


def test_identical_rows_in_one_file_are_separate_transactions(db):
    coffee = ("05/07/2025", "TOAST BOX", "4.20", "", "POS")

    assert import_statement(db, statement(coffee, coffee)) == (2, 0)
    assert import_statement(db, statement(coffee, coffee)) == (0, 2)
    # A fuller export of the same day shows a third coffee.
    assert import_statement(db, statement(coffee, coffee, coffee)) == (1, 2)
    assert stored(db)[1:] == [("2025-07-05", -4.20, "TOAST BOX")] * 3


@pytest.mark.parametrize("other", [
    pytest.param(("06/07/2025", "KFC", "12.10", "", "POS"), id="other day"),
    pytest.param(("05/07/2025", "KFC", "12.11", "", "POS"), id="one cent more"),
    pytest.param(("05/07/2025", "KFC 2", "12.10", "", "POS"), id="other description"),
    pytest.param(("05/07/2025", "KFC", "", "12.10", "POS"), id="refund of the same amount"),
])
def test_rows_that_differ_in_one_detail_are_both_kept(db, other):
    import_statement(db, statement(("05/07/2025", "KFC", "12.10", "", "POS")))

    assert import_statement(db, statement(other)) == (1, 0)


def test_unknown_code_does_not_stop_the_row_being_stored(db):
    assert import_statement(db, statement(("05/07/2025", "KFC", "12.50", "", "NOSUCHCODE"))) == (1, 0)
    assert stored(db)[1:] == [("2025-07-05", -12.50, "KFC")]


def test_row_without_a_description_is_kept(db):
    assert import_statement(db, statement(("05/07/2025", "", "12.50", "", "POS"))) == (1, 0)
    assert query(db, "SELECT amount, merchant <> '' FROM v_transactions_full "
                     "WHERE transaction_date = '2025-07-05'") == [(-12.50, 1)]


# -- amounts ----------------------------------------------------------------

@pytest.mark.parametrize("written, value", [
    ("0.01", 0.01),
    ("45.30", 45.30),
    ("7", 7.00),
    ("999.99", 999.99),
    ("1,234.50", 1234.50),
    ("1234.50", 1234.50),
    ("12,000", 12000.00),
    ("1,234,567.89", 1234567.89),
    ("9876543.21", 9876543.21),
    (" 45.30 ", 45.30),
])
def test_withdrawals_are_negative_and_deposits_positive(written, value):
    assert cleaned(statement(
        ("05/01/2025", "OUT", written, "", "POS"),
        ("06/01/2025", "IN", "", written, "IBG"),
    )) == [("2025-01-05", -value), ("2025-01-06", value)]


@pytest.mark.parametrize("withdrawal, deposit", [
    ("", ""), ("0", ""), ("0.00", ""), ("", "0.00"), ("0.00", "0.00"),
])
def test_rows_with_no_amount_are_dropped_without_a_complaint(withdrawal, deposit):
    df = read_statement(statement(
        ("05/01/2025", "NOTHING", withdrawal, deposit, "POS"),
        ("06/01/2025", "KFC", "5.00", "", "POS"),
    ))

    assert df["description"].tolist() == ["KFC"]
    assert df.attrs["left_out"] == []


def test_zero_in_the_unused_column_does_not_matter():
    assert cleaned(statement(
        ("05/01/2025", "OUT", "5.00", "0.00", "POS"),
        ("06/01/2025", "IN", "0.00", "6.00", "IBG"),
    )) == [("2025-01-05", -5.00), ("2025-01-06", 6.00)]


# -- dates ------------------------------------------------------------------

@pytest.mark.parametrize("written, date", [
    ("01/01/2025", "2025-01-01"),
    ("31/01/2025", "2025-01-31"),
    ("28/02/2025", "2025-02-28"),
    ("29/02/2024", "2024-02-29"),
    ("30/04/2025", "2025-04-30"),
    ("31/12/2025", "2025-12-31"),
    ("05/01/2025", "2025-01-05"),
    ("01/05/2025", "2025-05-01"),
    ("12/11/2025", "2025-11-12"),
    ("12/12/2025", "2025-12-12"),
    ("13/12/2025", "2025-12-13"),
    ("2025-01-05", "2025-01-05"),
    ("2025-05-01", "2025-05-01"),
    ("2025-01-13", "2025-01-13"),
    ("2024-02-29", "2024-02-29"),
    ("2025/01/05", "2025-01-05"),
    ("2025/12/11", "2025-12-11"),
    ("2025/01/31", "2025-01-31"),
])
def test_dates_are_read_day_first_or_year_first(written, date):
    assert cleaned(statement((written, "KFC", "5.00", "", "POS"))) == [(date, -5.00)]


def test_a_day_above_12_does_not_change_how_the_other_rows_are_read():
    assert cleaned(statement(
        ("05/01/2025", "KFC", "1.00", "", "POS"),
        ("25/01/2025", "KFC", "2.00", "", "POS"),
        ("2025-02-03", "KFC", "3.00", "", "POS"),
        ("06/02/2025", "KFC", "4.00", "", "POS"),
    )) == [("2025-01-05", -1.0), ("2025-01-25", -2.0), ("2025-02-03", -3.0), ("2025-02-06", -4.0)]


# -- rows that cannot be read -----------------------------------------------

@pytest.mark.parametrize("bad", [
    pytest.param(("not a date", "BAD", "5.00", "", "POS"), id="words as date"),
    pytest.param(("", "BAD", "5.00", "", "POS"), id="no date"),
    pytest.param(("29/02/2025", "BAD", "5.00", "", "POS"), id="29 Feb in a common year"),
    pytest.param(("31/04/2025", "BAD", "5.00", "", "POS"), id="31 April"),
    pytest.param(("32/01/2025", "BAD", "5.00", "", "POS"), id="day 32"),
    pytest.param(("2025-02-29", "BAD", "5.00", "", "POS"), id="year first, 29 Feb"),
    pytest.param(("2025-13-01", "BAD", "5.00", "", "POS"), id="year first, month 13"),
    pytest.param(("05/01/2025", "BAD", "abc", "", "POS"), id="words as withdrawal"),
    pytest.param(("05/01/2025", "BAD", "", "abc", "IBG"), id="words as deposit"),
    pytest.param(("05/01/2025", "BAD", "12.3.4", "", "POS"), id="two decimal points"),
    pytest.param(("05/01/2025", "BAD", "1,23", "", "POS"), id="comma not at a thousand"),
])
def test_unreadable_row_is_left_out_and_the_others_are_stored(db, bad):
    content = statement(
        ("03/07/2025", "BEFORE", "1.00", "", "POS"), bad, ("04/07/2025", "AFTER", "2.00", "", "POS"),
    )

    assert read_statement(content).attrs["left_out"] == [3]
    assert import_statement(db, content) == (2, 0)
    assert stored(db)[1:] == [("2025-07-03", -1.00, "BEFORE"), ("2025-07-04", -2.00, "AFTER")]


@pytest.mark.xfail(reason=(
    "Known defect: a date without a year, or with a year such as 3025, rejects the whole file "
    "instead of leaving out that row. Delete this mark once it is fixed."
))
@pytest.mark.parametrize("date", ["05/01", "05/01/3025"])
def test_impossible_year_only_leaves_out_its_own_row(date):
    df = read_statement(statement(
        (date, "BAD", "5.00", "", "POS"), ("04/07/2025", "GOOD", "2.00", "", "POS"),
    ))

    assert df["description"].tolist() == ["GOOD"]
    assert df.attrs["left_out"] == [2]


GOOD, BAD = "05/01/2025,KFC,1.00,,POS", "bad,KFC,1.00,,POS"


@pytest.mark.parametrize("lines, left_out", [
    pytest.param([BAD, GOOD, GOOD, BAD], [2, 5], id="first and last"),
    pytest.param([GOOD, "", BAD], [4], id="after an empty line"),
    pytest.param([GOOD, ",,,,", BAD], [4], id="after a row of commas"),
    pytest.param([GOOD, "06/01/2025,NOTHING,0.00,,POS", BAD], [4], id="after a zero row"),
])
def test_line_numbers_match_the_file_as_seen_in_an_editor(lines, left_out):
    content = "\n".join([",".join(COLUMNS), *lines])
    assert read_statement(content).attrs["left_out"] == left_out


def test_line_numbers_count_empty_lines_above_the_heading():
    content = "\n\n" + "\n".join([",".join(COLUMNS), GOOD, BAD])
    assert read_statement(content).attrs["left_out"] == [5]


def numbers(text):
    return [int(n) for n in re.findall(r"\d+", text)]


@pytest.mark.parametrize("lines", [[4], [4, 9], [2, 3, 4, 5, 6, 7]])
def test_every_line_is_named(lines):
    assert numbers(describe_lines(lines)) == lines


def test_a_long_list_of_lines_is_counted():
    *named, more = numbers(describe_lines([2, 3, 4, 5, 6, 7, 8, 9]))
    assert named == [2, 3, 4, 5, 6, 7, 8, 9][:len(named)]
    assert len(named) + more == 8


# -- files ------------------------------------------------------------------

def test_columns_may_be_in_another_order(db):
    content = statement(
        ("POS", "", "KFC", "05/07/2025", "12.50"),
        ("IBG", "99.00", "ACME", "06/07/2025", ""),
        columns=["Transaction Code", "Deposit Amount", "Description", "Transaction Date",
                 "Withdrawal Amount"],
    )

    assert import_statement(db, content) == (2, 0)
    assert stored(db)[1:] == [("2025-07-05", -12.50, "KFC"), ("2025-07-06", 99.00, "ACME")]


def test_file_saved_by_excel_is_read():
    """Excel adds a byte order mark and Windows line endings."""
    content = b"\xef\xbb\xbf" + FIRST.replace("\n", "\r\n").encode("utf-8")
    assert cleaned(content) == [("2025-01-01", -1.00)]


@pytest.mark.parametrize("columns", [
    pytest.param(["Transaction Date", "Description", "Withdrawals", "Deposits"], id="OCBC"),
    pytest.param(["Transaction Date", "Transaction Desc", "Withdrawal", "Deposit"], id="UOB"),
])
def test_other_supported_banks(columns):
    assert cleaned(statement(
        ("05/01/2025", "KFC", "12.50", ""), ("06/01/2025", "ACME", "", "99.00"), columns=columns,
    )) == [("2025-01-05", -12.50), ("2025-01-06", 99.00)]


def without(column):
    """A good statement with one column taken out."""
    keep = [i for i, name in enumerate(COLUMNS) if name != column]
    row = ("05/01/2025", "KFC", "12.50", "3.00", "POS")
    return statement([row[i] for i in keep], columns=[COLUMNS[i] for i in keep])


@pytest.mark.parametrize("content", [
    *[pytest.param(without(column), id=f"no {column}") for column in COLUMNS],
    pytest.param(statement(), id="headings only"),
    pytest.param("", id="empty"),
    pytest.param("\n\n", id="blank lines only"),
    pytest.param("name,age\nbob,30\n", id="some other table"),
    pytest.param("Dear customer,\nyour statement is ready.\n", id="a letter"),
    pytest.param(b"\x89PNG\r\n\x1a\n\x00\xff\xfe", id="a picture"),
    pytest.param(statement(("05/01/2025", "KFC", "0.00", "", "POS")), id="only a zero row"),
])
def test_problem_file_is_rejected_with_a_reason_and_changes_nothing(db, content):
    before = snapshot(db)

    # The dashboard shows a ValueError to the user as the reason.
    with pytest.raises(ValueError) as rejected:
        import_statement(db, content)

    assert str(rejected.value).strip()
    assert snapshot(db) == before


def test_file_with_no_readable_row_is_rejected_naming_the_lines():
    with pytest.raises(ValueError) as rejected:
        read_statement(statement(
            ("bad", "KFC", "5.00", "", "POS"), ("05/01/2025", "KFC", "abc", "", "POS"),
        ))
    assert numbers(str(rejected.value)) == [2, 3]
