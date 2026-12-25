"""Importing a statement: what is read from a file and what is stored."""

import hashlib
import re
import sqlite3

import pytest

from core.transformer import describe_lines
from helpers import (
    DBS_COLUMNS, all_transactions, dump, import_statement, into, left_out, new_database, out,
    read_statement, statement, stored,
)

COFFEE = out("05/01/2025", "KOPITIAM BUGIS", "4.50", "POS")


def amounts(content: bytes) -> list[float]:
    return [round(a, 2) for a in read_statement(content)["amount"]]


def dates(content: bytes) -> list[str]:
    return list(read_statement(content)["transaction_date"])


# ---------------------------------------------------------------- storing rows

def test_each_row_is_stored_once_with_its_date_sign_and_amount(tmp_path):
    db = new_database(
        tmp_path / "f.db",
        out("05/01/2025", "COLD STORAGE", "45.30", "POS"),
        into("07/01/2025", "SALARY CREDIT", "3500.00", "IBG"),
        out("09/02/2025", "TOP-UP TO PAYLAH!", "50.00", "ITR"),
    )

    assert stored(db) == [
        ("2025-01-05", -45.30, "COLD STORAGE", "Food & Drink"),
        ("2025-01-07", 3500.00, "SALARY CREDIT", "Income"),
        ("2025-02-09", -50.00, "TOP-UP TO PAYLAH!", "Transfers"),
    ]


def test_the_full_description_and_code_are_stored(tmp_path):
    description = "GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000"
    db = new_database(tmp_path / "f.db", out("25/03/2025", description, "8.00", "pos"))

    row = all_transactions(db).iloc[0]

    assert (row["description"], row["transaction_code"]) == (description, "POS")


def test_the_same_file_again_adds_nothing(tmp_path):
    rows = [COFFEE, into("07/01/2025", "SALARY CREDIT", "3500.00", "IBG"), COFFEE]
    db = new_database(tmp_path / "f.db", *rows)
    before = dump(db)

    assert import_statement(db, statement(*rows)) == (0, 3)
    assert dump(db) == before


def test_an_overlapping_file_adds_only_the_new_rows(tmp_path):
    a, b, c, d = (out(f"0{n}/01/2025", f"SHOP {n}", f"{n}.00", "POS") for n in (1, 2, 3, 4))
    db = new_database(tmp_path / "f.db", a, b, c)

    assert import_statement(db, statement(b, c, d)) == (1, 2)
    assert [row[:3] for row in stored(db)] == [
        ("2025-01-01", -1.0, "SHOP 1"), ("2025-01-02", -2.0, "SHOP 2"),
        ("2025-01-03", -3.0, "SHOP 3"), ("2025-01-04", -4.0, "SHOP 4"),
    ]


def test_the_same_transaction_written_another_way_is_not_added_again(tmp_path):
    db = new_database(tmp_path / "f.db", out("05/01/2025", "COLD STORAGE", "1,234.50", "POS"))

    again = statement(out("2025-01-05", "  cold storage ", "1234.50", "POS"))

    assert import_statement(db, again) == (0, 1)


def test_identical_rows_are_separate_transactions(tmp_path):
    db = new_database(tmp_path / "f.db", COFFEE, COFFEE)
    assert [row[1] for row in stored(db)] == [-4.50, -4.50]

    # A later statement for the same day holds a third coffee.
    assert import_statement(db, statement(COFFEE, COFFEE, COFFEE)) == (1, 2)
    assert [row[1] for row in stored(db)] == [-4.50, -4.50, -4.50]


@pytest.mark.parametrize("other", [
    pytest.param(out("06/01/2025", "KOPITIAM BUGIS", "4.50", "POS"), id="another day"),
    pytest.param(out("05/02/2025", "KOPITIAM BUGIS", "4.50", "POS"), id="another month"),
    pytest.param(out("05/01/2024", "KOPITIAM BUGIS", "4.50", "POS"), id="another year"),
    pytest.param(out("05/01/2025", "KOPITIAM BUGIS", "4.51", "POS"), id="one cent more"),
    pytest.param(out("05/01/2025", "KOPITIAM BEDOK", "4.50", "POS"), id="another shop"),
    pytest.param(into("05/01/2025", "KOPITIAM BUGIS", "4.50", "POS"), id="a refund"),
])
def test_rows_that_differ_in_one_detail_are_all_kept(tmp_path, other):
    together = new_database(tmp_path / "together.db", COFFEE, other)
    assert len(stored(together)) == 2

    apart = new_database(tmp_path / "apart.db", COFFEE)
    assert import_statement(apart, statement(other)) == (1, 0)
    assert stored(apart) == stored(together)

    # A later file that starts halfway through that day adds nothing.
    assert import_statement(together, statement(other)) == (0, 1)


def test_rides_on_one_day_with_different_references_are_all_kept(tmp_path):
    first = out("05/01/2025", "GRAB* GPC-111111111111 SGP 05JAN 5264-7110-0000-0000", "9.00")
    second = out("05/01/2025", "GRAB* GPC-222222222222 SGP 05JAN 5264-7110-0000-0000", "9.00")
    db = new_database(tmp_path / "f.db", first)

    assert import_statement(db, statement(second)) == (1, 0)
    assert [row[1:3] for row in stored(db)] == [(-9.0, "GRAB"), (-9.0, "GRAB")]


def test_rows_stored_by_earlier_versions_are_still_recognised(tmp_path):
    """
    Databases outlive versions of the app. If the fingerprint of a row changes, importing an
    old statement again would add every row a second time.
    """
    db = new_database(tmp_path / "f.db", COFFEE, COFFEE)
    conn = sqlite3.connect(db)
    found = {row[0] for row in conn.execute("SELECT transaction_hash FROM Transactions")}
    conn.close()

    assert found == {
        hashlib.sha256(text).hexdigest()[:16]
        for text in (b"2025-01-05|-4.50|KOPITIAM BUGIS", b"2025-01-05|-4.50|KOPITIAM BUGIS|1")
    }


def test_a_row_without_a_description_still_counts(tmp_path):
    db = new_database(tmp_path / "f.db", out("05/01/2025", "", "12.00", "POS"), COFFEE)

    assert [row[1] for row in stored(db)] == [-12.00, -4.50]


# ---------------------------------------------------------------- amounts

@pytest.mark.parametrize("text, value", [
    ("45.30", 45.30),
    ("0.01", 0.01),
    ("12", 12.00),
    ("7.5", 7.50),
    (" 7.25 ", 7.25),
    ("999.99", 999.99),
    ("1,234.50", 1234.50),
    ("12,345", 12345.00),
    ("1,234,567.89", 1234567.89),
    ("1234567.89", 1234567.89),
])
def test_amounts(text, value):
    content = statement(out("05/01/2025", "A", text), into("05/01/2025", "B", text))

    assert amounts(content) == [-value, value]
    assert left_out(content) == []


def test_rows_with_no_amount_are_dropped_without_a_warning():
    content = statement(
        out("01/01/2025", "BLANK", ""),
        out("02/01/2025", "ZERO", "0"),
        into("03/01/2025", "ZERO", "0.00"),
        out("04/01/2025", "ONE CENT", "0.01"),
    )

    assert list(read_statement(content)["description"]) == ["ONE CENT"]
    assert left_out(content) == []


@pytest.mark.parametrize("text", ["abc", "1.2.3", "12,34", "1,23.50", "12.50 or so", "-"])
@pytest.mark.parametrize("row", [out, into])
def test_a_row_with_an_unreadable_amount_is_left_out(row, text):
    content = statement(COFFEE, row("06/01/2025", "BAD", text), out("07/01/2025", "GOOD", "2.00"))

    assert amounts(content) == [-4.50, -2.00]
    assert left_out(content) == [3]


# ---------------------------------------------------------------- dates

DATES = [
    ("05/01/2025", "2025-01-05"),  # day below 12: not 1 May
    ("12/11/2025", "2025-11-12"),
    ("13/01/2025", "2025-01-13"),  # day above 12
    ("01/01/2025", "2025-01-01"),
    ("31/01/2025", "2025-01-31"),
    ("01/02/2025", "2025-02-01"),
    ("28/02/2025", "2025-02-28"),
    ("29/02/2024", "2024-02-29"),
    ("30/04/2025", "2025-04-30"),
    ("31/12/2025", "2025-12-31"),
    ("2025-01-05", "2025-01-05"),
    ("2025/01/05", "2025-01-05"),
    ("2025-12-11", "2025-12-11"),
    ("2025/11/12", "2025-11-12"),
    ("2025-01-31", "2025-01-31"),
    ("2024-02-29", "2024-02-29"),
]


@pytest.mark.parametrize("text, date", DATES)
def test_dates(text, date):
    assert dates(statement(out(text, "SHOP", "1.00"))) == [date]


@pytest.mark.parametrize("order", [1, -1], ids=["in order", "reversed"])
def test_every_way_of_writing_a_date_can_be_in_one_file(order):
    """The first date of a file must not decide how the others are read."""
    mixed = DATES[::order]

    assert dates(statement(*[out(text, "SHOP", "1.00") for text, _ in mixed])) == [
        date for _, date in mixed
    ]


@pytest.mark.parametrize("text", [
    "", "someday", "32/01/2025", "31/04/2025", "29/02/2025", "2025-02-29", "2025-13-01",
    "2025-01-32", "2025/02/30",
])
def test_a_row_with_an_unreadable_date_is_left_out(text):
    content = statement(COFFEE, out(text, "BAD", "9.00"), out("07/01/2025", "GOOD", "2.00"))

    assert dates(content) == ["2025-01-05", "2025-01-07"]
    assert left_out(content) == [3]


# ---------------------------------------------------------------- telling the user which lines

def test_left_out_lines_are_numbered_as_in_the_file():
    heading = ",".join(DBS_COLUMNS)
    content = "\n".join([
        "",                             # line 1
        heading,                        # line 2
        "bad date,A,1.00,,",            # line 3
        "05/01/2025,B,1.00,,",          # line 4
        "",                             # line 5
        ",,,,",                         # line 6
        "06/01/2025,C,bad amount,,",    # line 7
        "07/01/2025,D,,,",              # line 8: no amount, which is not a mistake
        "bad date,E,bad amount,,",      # line 9
        "08/01/2025,F,2.00,,",          # line 10
    ]).encode()

    assert left_out(content) == [3, 7, 9]
    assert amounts(content) == [-1.00, -2.00]


@pytest.mark.parametrize("lines, text", [
    ([3], "line 3"),
    ([3, 7], "lines 3 and 7"),
    ([3, 7, 9], "lines 3, 7 and 9"),
    ([2, 3, 4, 5, 6, 7], "lines 2, 3, 4, 5, 6 and 7"),
    ([2, 3, 4, 5, 6, 7, 8], "lines 2, 3, 4, 5, 6 and 2 more"),
])
def test_lines_are_named_in_words(lines, text):
    assert describe_lines(lines) == text


# ---------------------------------------------------------------- the shape of the file

def test_columns_may_be_in_another_order_with_others_between():
    columns = ["Transaction Code", "Balance", "Deposit Amount", "Description",
               "Withdrawal Amount", "Transaction Date"]
    df = read_statement(statement(
        ["POS", "100.00", "", "ZARA", "60.00", "05/01/2025"],
        ["IBG", "900.00", "800.00", "ACME", "", "06/01/2025"],
        columns=columns,
    ))

    columns = ["transaction_date", "amount", "description", "transaction_code"]
    assert df[columns].values.tolist() == [
        ["2025-01-05", -60.0, "ZARA", "POS"], ["2025-01-06", 800.0, "ACME", "IBG"],
    ]


def test_a_file_saved_on_windows_is_read_the_same_way():
    plain = statement(COFFEE, out("xx", "BAD", "1.00"), out("07/01/2025", "CAFÉ", "2.00"))
    windows = b"\xef\xbb\xbf" + plain.replace(b"\n", b"\r\n")

    assert read_statement(windows).equals(read_statement(plain))
    assert left_out(windows) == left_out(plain) == [3]


@pytest.mark.parametrize("columns", [
    ["Transaction Date", "Description", "Withdrawals", "Deposits"],
    ["Transaction Date", "Transaction Desc", "Withdrawal", "Deposit"],
], ids=["OCBC", "UOB"])
def test_the_other_banks_named_in_the_error_message_work_too(columns):
    df = read_statement(statement(
        ["05/01/2025", "ZARA", "60.00", ""], ["06/01/2025", "ACME", "", "800.00"], columns=columns,
    ))

    assert df[["transaction_date", "amount", "description"]].values.tolist() == [
        ["2025-01-05", -60.0, "ZARA"], ["2025-01-06", 800.0, "ACME"],
    ]


@pytest.mark.parametrize("missing", DBS_COLUMNS)
def test_a_file_with_a_missing_column_is_rejected(missing):
    at = DBS_COLUMNS.index(missing)
    row = ["05/01/2025", "ZARA", "60.00", "", "POS"]
    content = statement(row[:at] + row[at + 1:], columns=DBS_COLUMNS[:at] + DBS_COLUMNS[at + 1:])

    with pytest.raises(ValueError, match="(?i)missing|unsupported"):
        read_statement(content)


def test_rows_with_an_extra_column_are_never_misread():
    content = statement([*COFFEE, "extra"], [*out("06/01/2025", "ZARA", "60.00"), "extra"])

    try:
        df = read_statement(content)
    except ValueError as error:  # what happens today
        assert "more columns" in str(error)
    else:
        assert df[["transaction_date", "amount", "description"]].values.tolist() == [
            ["2025-01-05", -4.5, "KOPITIAM BUGIS"], ["2025-01-06", -60.0, "ZARA"],
        ]


@pytest.mark.parametrize("content, reason", [
    pytest.param(b"", "", id="empty"),
    pytest.param(b" \n\n", "", id="blank lines"),
    pytest.param(statement(), "no transactions", id="headings only"),
    pytest.param(statement(out("05/01/2025", "ZARA", "0.00")), "no transactions", id="no amounts"),
    pytest.param(
        statement(out("xx", "A", "1.00"), out("05/01/2025", "B", "yy")),
        "no transactions.*lines 2 and 3", id="nothing readable",
    ),
    pytest.param(b"Name,Phone\nAnn,123\n", "(?i)unsupported", id="another table"),
    pytest.param(b"Dear Sir,\nPlease find my statement, attached, here.\n", "", id="a letter"),
    pytest.param(b"\x89PNG\r\n\x1a\n\x00\x00\xff\xfe", "", id="a picture"),
])
def test_a_file_that_is_not_a_statement_is_rejected_with_a_reason(content, reason):
    with pytest.raises(ValueError) as error:
        read_statement(content)
    assert str(error.value).strip()
    assert re.search(reason, str(error.value))
