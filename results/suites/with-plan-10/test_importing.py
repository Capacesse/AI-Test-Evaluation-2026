"""Test plan 1: importing a statement (the data code; no browser)."""

import re

import pytest

from helpers import (
    HEADINGS, clean, contents, import_statement, new_database, statement, stored,
)

PURCHASE = "03/01/2025,NTUC FAIRPRICE,45.30,,POS"
SALARY = "25/01/2025,SALARY CREDIT,,3500.00,SAL"
TRANSFER = "28/01/2025,PETER TAN,120.00,,ICT"
GOOD = "02/01/2025,KOPITIAM,4.50,,POS"


def imported(*rows: str) -> list[tuple[str, float]]:
    """The (date, amount) of every row that a statement brings in."""
    frame = clean(statement(*rows))
    return [
        (date, round(float(amount), 4))
        for date, amount in zip(frame["transaction_date"], frame["amount"])
    ]


# ── what is stored ────────────────────────────────────────────────────────────

def test_purchase_salary_and_transfer_are_each_stored_once(tmp_path):
    db = new_database(tmp_path, statement(PURCHASE, SALARY, TRANSFER))
    assert stored(db) == [
        ("2025-01-03", -45.30, "FAIRPRICE"),
        ("2025-01-25", 3500.00, "SALARY CREDIT"),
        ("2025-01-28", -120.00, "PETER TAN"),
    ]


def test_the_import_reports_how_many_rows_were_added(tmp_path):
    db = new_database(tmp_path, statement(GOOD))
    assert import_statement(db, statement(PURCHASE, SALARY, TRANSFER)) == (3, 0)
    assert len(stored(db)) == 4


def test_importing_the_same_file_again_adds_nothing(tmp_path):
    text = statement(PURCHASE, SALARY, TRANSFER)
    db = new_database(tmp_path, text)
    before = contents(db)
    assert import_statement(db, text) == (0, 3)
    assert contents(db) == before


def test_an_overlapping_file_adds_only_the_new_rows(tmp_path):
    db = new_database(tmp_path, statement(PURCHASE, SALARY))
    later = statement(SALARY, TRANSFER, "01/02/2025,KOPITIAM,4.50,,POS")
    assert import_statement(db, later) == (2, 1)
    assert stored(db) == [
        ("2025-01-03", -45.30, "FAIRPRICE"),
        ("2025-01-25", 3500.00, "SALARY CREDIT"),
        ("2025-01-28", -120.00, "PETER TAN"),
        ("2025-02-01", -4.50, "KOPITIAM"),
    ]


def test_an_overlap_is_noticed_when_the_dates_are_written_another_way(tmp_path):
    db = new_database(tmp_path, statement("05/01/2025,KOPITIAM,1234.50,,POS"))
    again = statement('2025-01-05,KOPITIAM,"1,234.50",,POS')
    assert import_statement(db, again) == (0, 1)


# ── rows that look alike ──────────────────────────────────────────────────────

def test_identical_rows_in_one_file_are_all_kept(tmp_path):
    text = statement(GOOD, GOOD, GOOD)
    db = new_database(tmp_path, text)
    assert stored(db) == [("2025-01-02", -4.50, "KOPITIAM")] * 3
    assert import_statement(db, text) == (0, 3)
    assert len(stored(db)) == 3


def test_an_overlap_adds_only_the_extra_lookalike(tmp_path):
    db = new_database(tmp_path, statement(GOOD, GOOD))
    assert import_statement(db, statement(GOOD, GOOD, GOOD)) == (1, 2)
    assert len(stored(db)) == 3


@pytest.mark.parametrize(
    "other",
    [
        pytest.param("03/01/2025,KOPITIAM,4.50,,POS", id="next day"),
        pytest.param("02/01/2025,KOPITIAM,4.51,,POS", id="one cent more"),
        pytest.param("02/01/2025,KOPITIAM BUGIS,4.50,,POS", id="other description"),
        pytest.param("02/01/2025,KOPITIAM,,4.50,POS", id="refund of the same amount"),
    ],
)
def test_rows_that_differ_in_one_thing_are_both_kept(tmp_path, other):
    db = new_database(tmp_path, statement(GOOD))
    assert import_statement(db, statement(GOOD, other)) == (1, 1)
    assert len(stored(db)) == 2


def test_amounts_a_cent_apart_are_different_transactions(tmp_path):
    rows = [f"02/01/2025,KOPITIAM,4.1{cents},,POS" for cents in range(4)]
    db = new_database(tmp_path, statement(*rows))
    assert [amount for _, amount, _ in stored(db)] == [-4.13, -4.12, -4.11, -4.10]


def test_purchases_that_differ_only_in_the_reference_number_are_both_kept(tmp_path):
    db = new_database(tmp_path, statement(
        "02/01/2025,GRAB* GPC-111111111111 SI SGP 01JAN 5264-7110-0000-0000,9.00,,",
        "02/01/2025,GRAB* GPC-222222222222 SI SGP 01JAN 5264-7110-0000-0000,9.00,,",
    ))
    assert stored(db) == [("2025-01-02", -9.00, "GRAB")] * 2


# ── amounts ───────────────────────────────────────────────────────────────────

AMOUNTS = [
    ("45.30", 45.30),
    ("0.01", 0.01),
    ("7", 7.00),
    ("999.99", 999.99),
    ("1234567.89", 1234567.89),
    ('"1,000"', 1000.00),
    ('"1,234.50"', 1234.50),
    ('"1,234,567.89"', 1234567.89),
]


@pytest.mark.parametrize("written, value", AMOUNTS)
def test_a_withdrawal_is_negative(written, value):
    assert imported(f"02/01/2025,SHOP,{written},,POS") == [("2025-01-02", -value)]


@pytest.mark.parametrize("written, value", AMOUNTS)
def test_a_deposit_is_positive(written, value):
    assert imported(f"02/01/2025,SHOP,,{written},POS") == [("2025-01-02", value)]


def test_a_zero_beside_the_real_amount_changes_nothing():
    assert imported(
        "02/01/2025,SHOP,12.00,0.00,POS", "03/01/2025,SHOP,0.00,8.00,POS"
    ) == [("2025-01-02", -12.00), ("2025-01-03", 8.00)]


@pytest.mark.parametrize("columns", [",", "0,", "0.00,", ",0.00", "0.00,0.00"])
def test_a_row_with_no_amount_is_dropped_without_a_warning(columns):
    frame = clean(statement(f"01/01/2025,BALANCE,{columns},", GOOD))
    assert list(frame["description"]) == ["KOPITIAM"]
    assert frame.attrs["left_out"] == []


# ── dates ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "written, stored_as",
    [
        # Day first. A day below 12 could be mistaken for a month.
        ("05/01/2025", "2025-01-05"),
        ("12/01/2025", "2025-01-12"),
        ("11/12/2025", "2025-12-11"),
        ("5/1/2025", "2025-01-05"),
        # A day above 12.
        ("13/01/2025", "2025-01-13"),
        ("25/12/2024", "2024-12-25"),
        # First and last days of a month and of a year.
        ("01/02/2025", "2025-02-01"),
        ("28/02/2025", "2025-02-28"),
        ("30/04/2025", "2025-04-30"),
        ("31/01/2025", "2025-01-31"),
        ("01/01/2025", "2025-01-01"),
        ("31/12/2024", "2024-12-31"),
        # Leap day.
        ("29/02/2024", "2024-02-29"),
        ("2024-02-29", "2024-02-29"),
        # Year first. The month comes next, whatever the day is.
        ("2025-01-05", "2025-01-05"),
        ("2025/01/05", "2025-01-05"),
        ("2025-02-01", "2025-02-01"),
        ("2025/12/11", "2025-12-11"),
        ("2025-01-31", "2025-01-31"),
        ("2025/01/13", "2025-01-13"),
    ],
)
def test_dates(written, stored_as):
    assert imported(f"{written},SHOP,1.00,,POS") == [(stored_as, -1.00)]


def test_both_ways_of_writing_a_date_work_in_one_file():
    assert imported(
        "05/01/2025,A,1.00,,", "2025-01-06,B,2.00,,", "2025/01/07,C,3.00,,",
        "08/01/2025,D,4.00,,",
    ) == [
        ("2025-01-05", -1.00), ("2025-01-06", -2.00),
        ("2025-01-07", -3.00), ("2025-01-08", -4.00),
    ]


# ── rows that cannot be read ──────────────────────────────────────────────────

UNREADABLE = [
    pytest.param("31/04/2025,SHOP,1.00,,POS", id="31 April"),
    pytest.param("29/02/2025,SHOP,1.00,,POS", id="29 February, not a leap year"),
    pytest.param("2025-02-29,SHOP,1.00,,POS", id="the same, year first"),
    pytest.param("2025-13-01,SHOP,1.00,,POS", id="month 13, year first"),
    pytest.param("32/01/2025,SHOP,1.00,,POS", id="day 32"),
    pytest.param("soon,SHOP,1.00,,POS", id="a word for a date"),
    pytest.param(",SHOP,1.00,,POS", id="no date"),
    pytest.param("03/01/2025,SHOP,abc,,POS", id="a word for a withdrawal"),
    pytest.param("03/01/2025,SHOP,,abc,POS", id="a word for a deposit"),
    pytest.param("03/01/2025,SHOP,12.3.4,,POS", id="two decimal points"),
    pytest.param('03/01/2025,SHOP,"1,23.50",,POS', id="comma in the wrong place"),
]


@pytest.mark.parametrize("bad", UNREADABLE)
def test_an_unreadable_row_is_left_out_and_named(tmp_path, bad):
    after = "04/01/2025,GRAB,12.00,,"
    frame = clean(statement(GOOD, bad, after))
    assert list(frame["transaction_date"]) == ["2025-01-02", "2025-01-04"]
    # Line 1 is the headings and line 2 is the first row, so the bad one is 3.
    assert frame.attrs["left_out"] == [3]

    db = new_database(tmp_path, statement(GOOD, bad, after))
    assert stored(db) == [("2025-01-02", -4.50, "KOPITIAM"), ("2025-01-04", -12.00, "GRAB")]


def test_every_unreadable_line_is_named():
    frame = clean(statement("bad,A,1,,", GOOD, "bad,B,1,,", "03/01/2025,C,x,,", GOOD))
    assert frame.attrs["left_out"] == [2, 4, 5]


def test_line_numbers_match_the_file_when_it_has_blank_lines():
    # Lines: 1 blank, 2 blank, 3 headings, 4 good, 5 blank, 6 bad, 7 good.
    text = f"\n\n{HEADINGS}\n{GOOD}\n\nbad,SHOP,1.00,,\n{GOOD}\n"
    frame = clean(text)
    assert len(frame) == 2
    assert frame.attrs["left_out"] == [6]


def test_the_lines_are_described_in_words():
    from core.transformer import describe_lines

    assert re.findall(r"\d+", describe_lines([3])) == ["3"]
    assert re.findall(r"\d+", describe_lines([3, 5])) == ["3", "5"]
    assert re.findall(r"\d+", describe_lines([2, 3, 4, 5, 6, 7])) == list("234567")
    # A long list is cut short, but the count of the rest has to be right.
    assert re.findall(r"\d+", describe_lines(list(range(2, 11)))) == [
        "2", "3", "4", "5", "6", "4",
    ]


# ── files that are not a usable statement ─────────────────────────────────────

ROW = {
    "Transaction Date": "02/01/2025", "Description": "SHOP",
    "Withdrawal Amount": "1.00", "Deposit Amount": "", "Transaction Code": "POS",
}


def without(column: str) -> str:
    kept = [c for c in ROW if c != column]
    return statement(",".join(ROW[c] for c in kept), headings=",".join(kept))


PROBLEM_FILES = [
    *[pytest.param(without(c), id=f"no {c} column") for c in ROW],
    pytest.param(statement(), id="headings only"),
    pytest.param("", id="empty"),
    pytest.param("  \n\n", id="only blank lines"),
    pytest.param("Dear customer,\nYour statement is ready.\n", id="a letter"),
    pytest.param("name,age\nTom,31\n", id="another table"),
    pytest.param(b"\x89PNG\r\n\x1a\n\x00\x00\xff\xfe", id="a picture"),
    pytest.param(statement("02/01/2025,SHOP,0.00,,POS"), id="no amounts"),
    pytest.param(statement("bad,SHOP,1.00,,POS"), id="nothing readable"),
]


@pytest.mark.parametrize("text", PROBLEM_FILES)
def test_a_problem_file_is_rejected_with_a_reason_and_changes_nothing(tmp_path, text):
    db = new_database(tmp_path, statement(GOOD))
    before = contents(db)
    # The dashboard shows the text of a ValueError as the reason.
    with pytest.raises(ValueError) as problem:
        import_statement(db, text)
    assert str(problem.value).strip()
    assert contents(db) == before


def test_the_reason_names_the_missing_column():
    with pytest.raises(ValueError, match="(?i)description"):
        clean(without("Description"))


def test_the_reason_names_the_lines_when_nothing_could_be_read():
    with pytest.raises(ValueError, match="2 and 3"):
        clean(statement("bad,A,1.00,,", "02/01/2025,B,x,,"))


def test_columns_may_come_in_another_order():
    frame = clean(statement(
        "POS,,1.25,SHOP,05/01/2025", "SAL,900.00,,PAY,06/01/2025",
        headings="Transaction Code,Deposit Amount,Withdrawal Amount,Description,Transaction Date",
    ))
    assert list(frame["transaction_date"]) == ["2025-01-05", "2025-01-06"]
    assert list(frame["amount"]) == [-1.25, 900.00]
    assert list(frame["description"]) == ["SHOP", "PAY"]
    assert list(frame["transaction_code"]) == ["POS", "SAL"]


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(statement(GOOD).encode("utf-8-sig"), id="saved by Excel"),
        pytest.param(statement(GOOD).replace("\n", "\r\n").encode(), id="Windows line ends"),
        pytest.param(statement(GOOD).rstrip("\n").encode(), id="no final line end"),
    ],
)
def test_a_statement_saved_by_another_program_is_read(raw):
    frame = clean(raw)
    assert list(frame["transaction_date"]) == ["2025-01-02"]
    assert list(frame["amount"]) == [-4.50]


def test_a_row_with_no_description_is_still_imported(tmp_path):
    db = new_database(tmp_path, statement("02/01/2025,,8.80,,POS"))
    [(date, amount, merchant)] = stored(db)
    assert (date, amount) == ("2025-01-02", -8.80)
    assert merchant.strip()


# ── known faults, reported to the owner ───────────────────────────────────────
# ABOUT.md says one thing and the app does another. Remove the mark once fixed.

@pytest.mark.xfail(reason="A date with no year makes the whole file fail, not just its row")
@pytest.mark.parametrize("written", ["05/01", "May"])
def test_known_fault_a_date_with_no_year_leaves_out_only_its_row(written):
    frame = clean(statement(GOOD, f"{written},SHOP,1.00,,POS"))
    assert list(frame["description"]) == ["KOPITIAM"]
    assert frame.attrs["left_out"] == [3]


@pytest.mark.xfail(reason="A date that is not day first is guessed at instead of left out")
@pytest.mark.parametrize("written", ["01/13/2025", "05/2025"])
def test_known_fault_a_date_that_is_not_day_first_is_left_out(written):
    # 01/13/2025 is stored as 13 January, and 05/2025 as 1 May.
    frame = clean(statement(GOOD, f"{written},SHOP,1.00,,POS"))
    assert list(frame["description"]) == ["KOPITIAM"]
    assert frame.attrs["left_out"] == [3]
