"""Test plan 1: importing a statement."""

import pytest

from core.transformer import describe_lines, extract, transform
from statements import (
    COLUMNS,
    SAMPLE_CSV,
    import_statement,
    new_database,
    paid,
    query,
    read,
    received,
    statement,
    stored,
)

PURCHASE = paid("05/01/2025", "TOAST BOX", "6.40", "POS")
SALARY = received("25/01/2025", "SALARY CREDIT", "3500.00", "IBG")
TRANSFER = paid("28/01/2025", "PAYNOW TO BEN", "40.00", "ICT")


@pytest.fixture
def db(tmp_path):
    return new_database(tmp_path / "finance.db")


# ── Which rows are stored ────────────────────────────────────────────────────


def test_each_row_is_stored_once_with_its_date_sign_and_amount(db):
    assert import_statement(db, statement(PURCHASE, SALARY, TRANSFER)) == (3, 0)

    assert stored(db) == [
        ("2025-01-05", -6.40, "TOAST BOX"),
        ("2025-01-25", 3500.00, "SALARY CREDIT"),
        ("2025-01-28", -40.00, "PAYNOW TO BEN"),
    ]


def test_same_file_again_adds_nothing(db):
    data = statement(PURCHASE, SALARY, TRANSFER)
    import_statement(db, data)
    before = stored(db)

    assert import_statement(db, data) == (0, 3)
    assert stored(db) == before


def test_overlapping_file_adds_only_the_new_rows(db):
    import_statement(db, statement(PURCHASE, SALARY))

    assert import_statement(db, statement(SALARY, TRANSFER)) == (1, 1)
    assert [row[2] for row in stored(db)] == ["TOAST BOX", "SALARY CREDIT", "PAYNOW TO BEN"]


def test_identical_rows_in_one_file_are_separate_transactions(db):
    data = statement(PURCHASE, PURCHASE, PURCHASE)

    assert import_statement(db, data) == (3, 0)
    assert stored(db) == [("2025-01-05", -6.40, "TOAST BOX")] * 3
    assert import_statement(db, data) == (0, 3)


def test_later_export_with_one_more_identical_row_adds_just_that_one(db):
    import_statement(db, statement(PURCHASE, PURCHASE))

    assert import_statement(db, statement(PURCHASE, PURCHASE, PURCHASE)) == (1, 2)
    assert len(stored(db)) == 3


@pytest.mark.parametrize(
    "lookalike",
    [
        pytest.param(paid("06/01/2025", "TOAST BOX", "6.40", "POS"), id="next day"),
        pytest.param(paid("05/01/2025", "TOAST BOX", "6.41", "POS"), id="one cent more"),
        pytest.param(paid("05/01/2025", "TOAST BOX 2", "6.40", "POS"), id="other description"),
        pytest.param(received("05/01/2025", "TOAST BOX", "6.40", "POS"), id="refund"),
    ],
)
def test_rows_that_only_look_alike_are_all_kept(db, lookalike):
    import_statement(db, statement(PURCHASE))

    assert import_statement(db, statement(lookalike)) == (1, 0)
    assert len(stored(db)) == 2


def test_rows_are_recognised_in_whatever_order_a_later_export_lists_them(db):
    import_statement(db, statement(PURCHASE, SALARY, TRANSFER))

    assert import_statement(db, statement(TRANSFER, SALARY, PURCHASE)) == (0, 3)


def test_sample_file_is_read_row_by_row():
    rows = transform(extract(str(SAMPLE_CSV)))

    assert list(zip(rows["transaction_date"], rows["amount"])) == [
        ("2025-01-02", -45.30),
        ("2025-01-03", -9.99),
        ("2025-01-04", -14.20),
        ("2025-01-05", -18.50),
        ("2025-01-06", -50.00),
        ("2025-01-07", 3500.00),
        ("2025-01-08", -23.10),
        ("2025-01-09", -15.98),
        ("2025-01-10", -200.00),
        ("2025-01-11", -3.98),
        ("2025-01-12", -145.00),
        ("2025-01-15", -22.40),
        ("2025-01-20", 1.20),
    ]
    assert rows.attrs["left_out"] == []


# ── Amounts ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "written, value",
    [
        ("0.01", 0.01),
        ("5", 5.00),
        ("45.30", 45.30),
        ("999.99", 999.99),
        ("1234.50", 1234.50),
        ("1,234.50", 1234.50),
        ("1,000", 1000.00),
        ("12,345.60", 12345.60),
        ("1,234,567.89", 1234567.89),
        ("98765432.10", 98765432.10),
        (" 45.30 ", 45.30),
    ],
)
def test_amounts_going_out_are_negative_and_coming_in_positive(db, written, value):
    import_statement(db, statement(
        paid("05/01/2025", "OUT", written, "POS"),
        received("05/01/2025", "IN", written, "IBG"),
    ))

    assert stored(db) == [("2025-01-05", -value, "OUT"), ("2025-01-05", value, "IN")]


@pytest.mark.parametrize(
    "withdrawal, deposit", [("", ""), ("0", ""), ("0.00", "0.00"), ("", "0.00")]
)
def test_rows_with_no_amount_are_dropped_without_a_warning(withdrawal, deposit):
    rows = read(statement(
        ("04/01/2025", "NO AMOUNT", withdrawal, deposit, "POS"),
        PURCHASE,
    ))

    assert list(rows["description"]) == ["TOAST BOX"]
    assert rows.attrs["left_out"] == []


def test_one_cent_is_not_treated_as_no_amount():
    assert list(read(statement(paid("05/01/2025", "TINY", "0.01")))["amount"]) == [-0.01]


# ── Dates ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "written, date",
    [
        ("01/01/2025", "2025-01-01"),
        ("31/01/2025", "2025-01-31"),
        ("01/02/2025", "2025-02-01"),
        ("28/02/2025", "2025-02-28"),
        ("29/02/2024", "2024-02-29"),
        ("30/04/2025", "2025-04-30"),
        ("31/12/2025", "2025-12-31"),
        ("05/01/2025", "2025-01-05"),
        ("12/11/2025", "2025-11-12"),
        ("13/01/2025", "2025-01-13"),
        ("2025-01-05", "2025-01-05"),
        ("2025/01/05", "2025-01-05"),
        ("2025-11-12", "2025-11-12"),
        ("2025/01/31", "2025-01-31"),
        ("2024-02-29", "2024-02-29"),
    ],
)
def test_dates_are_read_day_first_or_year_first(db, written, date):
    import_statement(db, statement(paid(written, "TOAST BOX", "6.40", "POS")))

    assert stored(db) == [(date, -6.40, "TOAST BOX")]


def test_dates_in_one_file_do_not_affect_each_other():
    # A day above 12 must not change how the next line's day and month are read.
    rows = read(statement(
        paid("13/01/2025", "A", "1.00"),
        paid("05/01/2025", "B", "1.00"),
        paid("2025-03-04", "C", "1.00"),
        paid("06/07/2025", "D", "1.00"),
    ))

    assert list(rows["transaction_date"]) == [
        "2025-01-13", "2025-01-05", "2025-03-04", "2025-07-06",
    ]
    assert list(rows["year_month"]) == ["2025-01", "2025-01", "2025-03", "2025-07"]


# ── Rows that cannot be read ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    "bad_row",
    [
        pytest.param(paid("", "BAD", "5.00"), id="no date"),
        pytest.param(paid("soon", "BAD", "5.00"), id="date is a word"),
        pytest.param(paid("32/01/2025", "BAD", "5.00"), id="32 January"),
        pytest.param(paid("31/04/2025", "BAD", "5.00"), id="31 April"),
        pytest.param(paid("29/02/2025", "BAD", "5.00"), id="29 February in a short year"),
        pytest.param(paid("2025-13-01", "BAD", "5.00"), id="month 13"),
        pytest.param(paid("05/01/2025", "BAD", "five"), id="withdrawal is a word"),
        pytest.param(received("05/01/2025", "BAD", "five"), id="deposit is a word"),
        pytest.param(paid("05/01/2025", "BAD", "12,34.50"), id="misplaced comma"),
        pytest.param(paid("05/01/2025", "BAD", "1.234,50"), id="comma for cents"),
        pytest.param(paid("05/01/2025", "BAD", "4 5.00"), id="space inside"),
    ],
)
def test_unreadable_row_is_left_out_and_the_others_are_stored(db, bad_row):
    data = statement(PURCHASE, bad_row, SALARY)

    assert read(data).attrs["left_out"] == [3]
    assert import_statement(db, data) == (2, 0)
    assert [row[2] for row in stored(db)] == ["TOAST BOX", "SALARY CREDIT"]


def test_left_out_lines_are_numbered_as_in_the_file():
    data = (
        ",".join(COLUMNS) + "\n"            # line 1
        "05/01/2025,GOOD,6.40,,POS\n"       # line 2
        "soon,BAD,6.40,,POS\n"              # line 3
        "\n"                                # line 4, blank
        "06/01/2025,NO AMOUNT,,,POS\n"      # line 5, dropped without a warning
        "07/01/2025,BAD,six,,POS\n"         # line 6
        "08/01/2025,GOOD,6.40,,POS\n"       # line 7
        "09/01/2025,BAD,,six,POS\n"         # line 8
    ).encode()

    rows = read(data)

    assert rows.attrs["left_out"] == [3, 6, 8]
    assert list(rows["transaction_date"]) == ["2025-01-05", "2025-01-08"]
    # Blank lines above the heading count as lines too.
    assert read(b"\n\n" + data).attrs["left_out"] == [5, 8, 10]


@pytest.mark.parametrize(
    "lines, text",
    [
        ([2], "line 2"),
        ([2, 5], "lines 2 and 5"),
        ([2, 5, 9], "lines 2, 5 and 9"),
        ([2, 3, 4, 5, 6, 7], "lines 2, 3, 4, 5, 6 and 7"),
        ([2, 3, 4, 5, 6, 7, 8], "lines 2, 3, 4, 5, 6 and 2 more"),
    ],
)
def test_lines_are_described_in_words(lines, text):
    assert describe_lines(lines) == text


# ── Problem files ────────────────────────────────────────────────────────────


def without(column):
    keep = [i for i, name in enumerate(COLUMNS) if name != column]
    return statement(
        [PURCHASE[i] for i in keep], columns=[COLUMNS[i] for i in keep]
    )


@pytest.mark.parametrize(
    "data, reason",
    [
        pytest.param(without("Transaction Date"), "transaction_date", id="no date column"),
        pytest.param(without("Description"), "description", id="no description column"),
        pytest.param(without("Withdrawal Amount"), "Unsupported", id="no withdrawal column"),
        pytest.param(without("Deposit Amount"), "deposit", id="no deposit column"),
        pytest.param(without("Transaction Code"), "Unsupported", id="no code column"),
        pytest.param(statement(), "no transactions", id="headings only"),
        pytest.param(b"", "No columns", id="empty"),
        pytest.param(b"\n\n", "No columns", id="blank lines only"),
        pytest.param(b"name,phone\nAmy,91234567\n", "Unsupported", id="another kind of csv"),
        pytest.param(b"Dear customer,\nthank you.\n", "Unsupported", id="a letter"),
        pytest.param(b"\x89PNG\r\n\x1a\n\x00\xff\xfe", "decode", id="a picture"),
        pytest.param(
            statement(paid("05/01/2025", "NO AMOUNT", "")), "no transactions", id="no amounts"
        ),
        pytest.param(
            statement(PURCHASE + ("",)), "more columns than the heading", id="an extra column"
        ),
    ],
)
def test_problem_file_is_rejected_with_the_reason(data, reason):
    with pytest.raises(ValueError, match=reason):
        read(data)


def test_file_with_only_unreadable_rows_says_which_lines():
    data = statement(paid("soon", "BAD", "5.00"), paid("05/01/2025", "BAD", "five"))

    with pytest.raises(ValueError, match="no transactions.*lines 2 and 3"):
        read(data)


def test_columns_may_come_in_another_order(db):
    order = [4, 3, 1, 0, 2]
    data = statement(
        *[[row[i] for i in order] for row in (PURCHASE, SALARY)],
        columns=[COLUMNS[i] for i in order],
    )

    import_statement(db, data)

    assert stored(db) == [
        ("2025-01-05", -6.40, "TOAST BOX"),
        ("2025-01-25", 3500.00, "SALARY CREDIT"),
    ]
    # It is the same statement, so the usual order adds nothing.
    assert import_statement(db, statement(PURCHASE, SALARY)) == (0, 2)


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda data: b"\xef\xbb\xbf" + data, id="byte order mark"),
        pytest.param(lambda data: data.replace(b"\n", b"\r\n"), id="Windows line ends"),
        pytest.param(lambda data: b"\n\n" + data, id="blank lines above the heading"),
        pytest.param(lambda data: data + b"\n,,,,\n\n", id="blank rows at the end"),
    ],
)
def test_harmless_differences_between_exports_do_not_matter(change):
    rows = read(change(statement(PURCHASE, SALARY)))

    assert list(zip(rows["transaction_date"], rows["amount"], rows["description"])) == [
        ("2025-01-05", -6.40, "TOAST BOX"),
        ("2025-01-25", 3500.00, "SALARY CREDIT"),
    ]
    assert rows.attrs["left_out"] == []


@pytest.mark.parametrize(
    "columns",
    [
        pytest.param(
            ("Transaction Date", "Description", "Withdrawals", "Deposits"), id="OCBC"
        ),
        pytest.param(
            ("Transaction Date", "Transaction Desc", "Withdrawal", "Deposit"), id="UOB"
        ),
    ],
)
def test_other_supported_banks(db, columns):
    data = statement(
        ("05/01/2025", "TOAST BOX", "6.40", ""),
        ("25/01/2025", "PAYROLL", "", "3,500.00"),
        columns=columns,
    )

    assert import_statement(db, data) == (2, 0)
    assert stored(db) == [("2025-01-05", -6.40, "TOAST BOX"), ("2025-01-25", 3500.00, "PAYROLL")]


# ── What is kept with a transaction ──────────────────────────────────────────


def test_known_codes_are_stored_and_unknown_ones_are_not(db):
    import_statement(db, statement(
        paid("01/01/2025", "KNOWN", "1.00", "POS"),
        paid("02/01/2025", "LOWER CASE", "1.00", "pos"),
        paid("03/01/2025", "UNKNOWN", "1.00", "QQQ"),
        paid("04/01/2025", "NONE", "1.00"),
    ))

    assert query(db, "SELECT description, transaction_code FROM Transactions") == [
        ("KNOWN", "POS"), ("LOWER CASE", "POS"), ("UNKNOWN", None), ("NONE", None),
    ]


def test_row_without_a_description_is_kept(db):
    import_statement(db, statement(paid("05/01/2025", "", "6.40", "POS")))

    assert stored(db) == [("2025-01-05", -6.40, "UNKNOWN PAYEE")]
