"""
Importing a statement, without a browser. Test plan, section 1.

Known gaps, not tested because the app does not do this yet:
* A date with an impossible year, such as 05/01/0205, stops the whole file
  instead of being left out like any other unreadable date.
* 05/13/2025 is not a day-first date, yet it is imported as 13 May.
"""

import io

import pytest

from helpers import HEADINGS, everything, import_statement, new_database, query, statement, stored

from core.transformer import describe_lines, extract, transform  # after helpers, which finds the app

PURCHASE = ("05/01/2025", "KOPITIAM BUGIS", "4.50", "", "POS")
SALARY = ("25/01/2025", "SALARY CREDIT", "", "3000.00", "IBG")
TRANSFER = ("31/01/2025", "JOHN TAN", "40.00", "", "ICT")

STORED = [
    ("2025-01-05", -4.50, "KOPITIAM BUGIS"),
    ("2025-01-25", 3000.00, "SALARY CREDIT"),
    ("2025-01-31", -40.00, "JOHN TAN"),
]


@pytest.fixture
def db(tmp_path):
    """A database that holds a purchase, a salary and a transfer."""
    return new_database(tmp_path / "finance.db", statement(PURCHASE, SALARY, TRANSFER))


@pytest.fixture
def import_only(tmp_path):
    """Import rows into a new database, and return what it then holds."""

    def run(*rows, content=None):
        path = new_database(tmp_path / "finance.db", content or statement(*rows))
        return stored(path)

    return run


# ---- rows are stored once

def test_each_row_is_stored_once_with_its_date_sign_and_amount(db):
    assert stored(db) == STORED


def test_the_bank_code_is_stored_with_the_transaction(db):
    assert query(db, "SELECT transaction_code FROM Transactions ORDER BY transaction_date") == [
        ("POS",), ("IBG",), ("ICT",),
    ]


def test_the_same_file_again_adds_nothing(db):
    before = everything(db)
    assert import_statement(db, statement(PURCHASE, SALARY, TRANSFER)) == (0, 3)
    assert everything(db) == before


def test_an_overlapping_file_adds_only_the_new_rows(db):
    new = ("01/02/2025", "WATSONS", "7.80", "", "POS")
    assert import_statement(db, statement(SALARY, TRANSFER, new)) == (1, 2)
    assert stored(db) == [*STORED, ("2025-02-01", -7.80, "WATSONS")]


def test_a_transaction_is_recognised_when_its_date_is_written_the_other_way(db):
    assert import_statement(db, statement(("2025-01-05", *PURCHASE[1:]))) == (0, 1)
    assert stored(db) == STORED


@pytest.mark.parametrize(
    "other",
    [
        pytest.param(("05/01/2025", "KOPITIAM", "4.50", "", "POS"), id="identical"),
        pytest.param(("06/01/2025", "KOPITIAM", "4.50", "", "POS"), id="another-day"),
        pytest.param(("05/01/2025", "KOPITIAM", "4.49", "", "POS"), id="one-cent-less"),
        pytest.param(("05/01/2025", "KOPITIAM", "", "4.50", "POS"), id="refund"),
        pytest.param(("05/01/2025", "KOPITIAM #2", "4.50", "", "POS"), id="another-description"),
    ],
)
def test_rows_that_look_alike_are_all_kept(tmp_path, other):
    file = statement(("05/01/2025", "KOPITIAM", "4.50", "", "POS"), other)
    db = new_database(tmp_path / "finance.db", file)
    assert len(stored(db)) == 2
    assert import_statement(db, file) == (0, 2), "the same two rows were added again"


def test_a_repeated_purchase_in_a_later_file_is_added_once(db):
    """The later export holds the coffee we have, and a second one of the same day."""
    assert import_statement(db, statement(PURCHASE, PURCHASE)) == (1, 1)
    assert stored(db).count(STORED[0]) == 2


# ---- amounts

@pytest.mark.parametrize(
    "written, amount",
    [
        ("45.30", 45.30),
        ("0.05", 0.05),
        ("7", 7.00),
        ("1234567.89", 1234567.89),
        ("1,234.50", 1234.50),
        ("1,000", 1000.00),
        ("12,345,678.90", 12345678.90),
    ],
)
def test_amounts(import_only, written, amount):
    rows = import_only(
        ("05/01/2025", "PAID OUT", written, "", "POS"),
        ("06/01/2025", "PAID IN", "", written, "INT"),
    )
    assert rows == [("2025-01-05", -amount, "PAID OUT"), ("2025-01-06", amount, "PAID IN")]


@pytest.mark.parametrize("withdrawal, deposit", [("", ""), ("0", ""), ("0.00", ""), ("", "0.00")])
def test_a_row_with_no_amount_is_dropped_without_a_warning(withdrawal, deposit):
    file = statement(("05/01/2025", "NOTHING", withdrawal, deposit, "POS"), SALARY)
    result = transform(extract(io.BytesIO(file)))
    assert result["description"].tolist() == ["SALARY CREDIT"]
    assert result.attrs["left_out"] == []


# ---- dates

@pytest.mark.parametrize(
    "written, date",
    [
        ("05/01/2025", "2025-01-05"),  # day below 12: not 1 May
        ("12/11/2025", "2025-11-12"),
        ("25/01/2025", "2025-01-25"),  # day above 12
        ("01/01/2025", "2025-01-01"),
        ("31/01/2025", "2025-01-31"),
        ("31/12/2025", "2025-12-31"),
        ("28/02/2025", "2025-02-28"),
        ("29/02/2024", "2024-02-29"),
        ("2025-01-05", "2025-01-05"),  # year first: not 1 May
        ("2025/01/05", "2025-01-05"),
        ("2025-11-12", "2025-11-12"),
        ("2025/01/25", "2025-01-25"),
        ("2024-02-29", "2024-02-29"),
        ("2024/02/29", "2024-02-29"),
    ],
)
def test_dates(import_only, written, date):
    assert import_only((written, "KOPITIAM", "4.50", "", "POS")) == [(date, -4.50, "KOPITIAM")]


def test_each_date_is_read_by_itself_when_a_file_mixes_styles(import_only):
    rows = import_only(
        ("25/01/2025", "A", "1", "", "POS"),
        ("2025-02-03", "B", "1", "", "POS"),
        ("04/03/2025", "C", "1", "", "POS"),
        ("2025/04/05", "D", "1", "", "POS"),
    )
    assert [date for date, _, _ in rows] == ["2025-01-25", "2025-02-03", "2025-03-04", "2025-04-05"]


# ---- rows that cannot be read

@pytest.mark.parametrize(
    "bad",
    [
        pytest.param(("not a date", "BAD", "1.00", "", "POS"), id="date-in-words"),
        pytest.param(("", "BAD", "1.00", "", "POS"), id="no-date"),
        pytest.param(("29/02/2025", "BAD", "1.00", "", "POS"), id="29-february-in-a-short-year"),
        pytest.param(("31/04/2025", "BAD", "1.00", "", "POS"), id="31-april"),
        pytest.param(("2025-13-01", "BAD", "1.00", "", "POS"), id="month-13"),
        pytest.param(("2025-01-32", "BAD", "1.00", "", "POS"), id="day-32"),
        pytest.param(("05/01/2025", "BAD", "abc", "", "POS"), id="withdrawal-in-words"),
        pytest.param(("05/01/2025", "BAD", "", "abc", "POS"), id="deposit-in-words"),
        pytest.param(("05/01/2025", "BAD", "abc", "5.00", "POS"), id="only-one-amount-readable"),
        pytest.param(("05/01/2025", "BAD", "1.2.3", "", "POS"), id="two-points"),
        pytest.param(("05/01/2025", "BAD", "1,23", "", "POS"), id="misplaced-comma"),
    ],
)
def test_an_unreadable_row_is_left_out_and_the_others_are_kept(tmp_path, bad):
    file = statement(PURCHASE, bad, SALARY)
    assert transform(extract(io.BytesIO(file))).attrs["left_out"] == [3]
    assert stored(new_database(tmp_path / "finance.db", file)) == STORED[:2]


def test_line_numbers_match_the_file_when_it_has_blank_lines():
    head = ",".join(HEADINGS)
    text = f"\n\n{head}\n05/01/2025,GOOD,1.00,,POS\n\nbad,BAD,1.00,,POS\n05/01/2025,BAD,x,,POS\n\n"
    result = transform(extract(io.BytesIO(text.encode())))
    assert result["description"].tolist() == ["GOOD"]
    assert result.attrs["left_out"] == [6, 7]


@pytest.mark.parametrize(
    "lines, text",
    [
        ([3], "line 3"),
        ([3, 5], "lines 3 and 5"),
        ([3, 5, 9], "lines 3, 5 and 9"),
        ([2, 3, 4, 5, 6, 7], "lines 2, 3, 4, 5, 6 and 7"),
        ([2, 3, 4, 5, 6, 7, 8], "lines 2, 3, 4, 5, 6 and 2 more"),
    ],
)
def test_how_lines_are_named_to_the_user(lines, text):
    assert describe_lines(lines) == text


# ---- problem files

def without(column: str) -> bytes:
    """A statement that lacks one column."""
    at = HEADINGS.index(column)
    row = [v for i, v in enumerate(PURCHASE) if i != at]
    return statement(row, headings=[h for h in HEADINGS if h != column])


@pytest.mark.parametrize(
    "file, reason",
    [
        pytest.param(without("Transaction Date"), "(?i)date|unsupported", id="no-date-column"),
        pytest.param(without("Description"), "(?i)description|unsupported", id="no-description-column"),
        pytest.param(without("Withdrawal Amount"), "(?i)withdrawal|unsupported", id="no-withdrawal-column"),
        pytest.param(without("Deposit Amount"), "(?i)deposit|unsupported", id="no-deposit-column"),
        pytest.param(statement(), "(?i)no transactions", id="headings-only"),
        pytest.param(statement(("05/01/2025", "NOTHING", "", "", "POS")), "(?i)no transactions", id="no-amounts"),
        pytest.param(statement(("bad", "BAD", "1.00", "", "POS")), "(?i)no transactions.*line 2", id="nothing-readable"),
        pytest.param(b"", "(?i)no columns|empty|no transactions", id="empty"),
        pytest.param(b"name,age\nBob,42\n", "(?i)unsupported", id="another-csv"),
        pytest.param(b"Dear customer,\nyour statement is ready.\n", "(?i)unsupported", id="a-letter"),
        pytest.param(b"\x89PNG\r\n\x1a\n\x00\xff\xfe", ".+", id="a-picture"),
        pytest.param(statement((*PURCHASE, "extra")), "(?i)columns", id="more-values-than-headings"),
    ],
)
def test_a_problem_file_is_rejected_with_a_reason_and_changes_nothing(db, file, reason):
    before = everything(db)
    with pytest.raises(ValueError, match=reason):
        import_statement(db, file)
    assert everything(db) == before


def test_columns_may_come_in_another_order(import_only):
    file = statement(
        ("POS", "", "4.50", "KOPITIAM BUGIS", "05/01/2025"),
        ("IBG", "3000.00", "", "SALARY CREDIT", "25/01/2025"),
        headings=HEADINGS[::-1],
    )
    assert import_only(content=file) == STORED[:2]


def test_a_column_the_app_does_not_know_is_ignored(import_only):
    file = statement((*PURCHASE, "995.50"), headings=[*HEADINGS, "Balance"])
    assert import_only(content=file) == STORED[:1]


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda file: b"\xef\xbb\xbf" + file, id="saved-by-excel"),
        pytest.param(lambda file: file.replace(b"\n", b"\r\n"), id="windows-line-ends"),
        pytest.param(lambda file: b"\n" + file + b"\n\n", id="blank-lines-around"),
        pytest.param(lambda file: file.replace(b"4.50", b" 4.50 "), id="spaces-around-a-value"),
        pytest.param(lambda file: file.replace(b"POS", b"pos"), id="lower-case-code"),
    ],
)
def test_harmless_differences_in_the_file_do_not_matter(db, change):
    """All of these are the file that has already been imported."""
    assert import_statement(db, change(statement(PURCHASE, SALARY, TRANSFER))) == (0, 3)


def test_a_row_without_a_description_is_kept(tmp_path):
    db = new_database(tmp_path / "finance.db", statement(("05/01/2025", "", "4.50", "", "POS")))
    [(date, amount, description)] = stored(db)
    assert (date, amount) == ("2025-01-05", -4.50)
    assert description.strip(), "a transaction needs something to be called"


@pytest.mark.parametrize(
    "headings",
    [
        pytest.param(["Transaction Date", "Description", "Withdrawals", "Deposits"], id="OCBC"),
        pytest.param(["Transaction Date", "Transaction Desc", "Withdrawal", "Deposit"], id="UOB"),
    ],
)
def test_statements_of_the_other_banks_the_app_names(import_only, headings):
    file = statement(PURCHASE[:4], SALARY[:4], headings=headings)
    assert import_only(content=file) == STORED[:2]
