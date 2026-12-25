"""
Reading a bank export: dates, amounts, rows that cannot be read, and files
that are not bank statements.
"""

import pytest

from helpers import HEADING, read_statement, statement

from core.transformer import describe_lines


def read_one(date="05/01/2025", description="SHOP", withdrawal="1.00", deposit="", code="POS"):
    """Read a statement with one row, and return that row."""
    rows = read_statement(statement(f'{date},{description},"{withdrawal}","{deposit}",{code}'))
    assert len(rows) == 1
    return rows.iloc[0]


def left_out(text):
    """The numbers of the lines that could not be read."""
    return list(read_statement(text).attrs["left_out"])


# ---------------------------------------------------------------------- dates


@pytest.mark.parametrize(
    "written, expected",
    [
        # Day first. The first ones would also be valid dates month first.
        ("05/01/2025", "2025-01-05"),
        ("5/1/2025", "2025-01-05"),
        ("05-01-2025", "2025-01-05"),
        ("12/11/2024", "2024-11-12"),
        ("05 Jan 2025", "2025-01-05"),
        ("31/12/2024", "2024-12-31"),
        ("29/02/2024", "2024-02-29"),
        # Year first
        ("2025-01-05", "2025-01-05"),
        ("2025/01/05", "2025-01-05"),
        ("2024-11-12", "2024-11-12"),
        ("2024/11/12", "2024-11-12"),
        ("2024/12/31", "2024-12-31"),
    ],
)
def test_dates(written, expected):
    assert read_one(date=written)["transaction_date"] == expected


def test_one_file_can_mix_date_styles():
    rows = read_statement(
        statement(
            "05/01/2025,A,1,,POS", "2025-01-06,B,1,,POS", "07/01/2025,C,1,,POS", "2025/01/08,D,1,,POS"
        )
    )
    assert rows["transaction_date"].tolist() == [
        "2025-01-05", "2025-01-06", "2025-01-07", "2025-01-08",
    ]


# -------------------------------------------------------------------- amounts


@pytest.mark.parametrize(
    "written, value",
    [
        ("12.30", 12.30),
        ("12", 12),
        ("0.05", 0.05),
        ("1234.50", 1234.50),
        ("1,234.50", 1234.50),
        ("1,234", 1234),
        ("12,345.60", 12345.60),
        ("1,234,567.89", 1234567.89),
        (" 12.30 ", 12.30),
    ],
)
def test_withdrawals_are_negative_and_deposits_positive(written, value):
    assert read_one(withdrawal=written, deposit="")["amount"] == pytest.approx(-value)
    assert read_one(withdrawal="", deposit=written)["amount"] == pytest.approx(value)


def test_rows_with_no_amount_are_dropped_without_a_complaint():
    text = statement(
        "05/01/2025,NOTHING,,,POS",
        "05/01/2025,ZERO,0.00,,POS",
        "05/01/2025,ZEROES,0.00,0.00,POS",
        "05/01/2025,SHOP,1.00,,POS",
    )
    assert read_statement(text)["description"].tolist() == ["SHOP"]
    assert left_out(text) == []


# ------------------------------------------------------- rows that are left out


@pytest.mark.parametrize(
    "bad_row",
    [
        "someday,BAD,1.00,,POS",
        ",BAD,1.00,,POS",
        "31/02/2025,BAD,1.00,,POS",
        "2025-02-30,BAD,1.00,,POS",
        "2025-13-01,BAD,1.00,,POS",
        "05/01/2025,BAD,ten,,POS",
        "05/01/2025,BAD,,ten,POS",
        "05/01/2025,BAD,1.2.3,,POS",
        '05/01/2025,BAD,"12,50",,POS',  # not a thousands comma, so not 1250
        '05/01/2025,BAD,"1,2345.00",,POS',
    ],
)
def test_a_row_that_cannot_be_read_is_left_out_and_the_rest_kept(bad_row):
    text = statement("04/01/2025,FIRST,1.00,,POS", bad_row, "06/01/2025,LAST,,2.00,POS")
    assert read_statement(text)["description"].tolist() == ["FIRST", "LAST"]
    assert left_out(text) == [3]


def test_line_numbers_are_those_of_the_file():
    """They count the heading and blank lines, so that the user can find them."""
    text = "\n".join(
        [
            "",  # line 1
            HEADING,
            "05/01/2025,SHOP,1.00,,POS",
            "someday,SHOP,1.00,,POS",  # line 4
            "",
            "05/01/2025,NO AMOUNT,,,POS",
            "05/01/2025,SHOP,ten,,POS",  # line 7
            "06/01/2025,SHOP,1.00,,POS",
            "",
        ]
    )
    assert left_out(text) == [4, 7]
    assert len(read_statement(text)) == 2


def test_lines_are_described_in_words():
    assert describe_lines([4]) == "line 4"
    assert describe_lines([4, 7]) == "lines 4 and 7"
    assert describe_lines([4, 7, 9]) == "lines 4, 7 and 9"

    # A long list is cut short, but still says how many there are.
    many = describe_lines([2, 3, 5, 8, 13, 21, 34, 55])
    assert many.startswith("lines 2, 3, 5, 8, 13")
    assert "3 more" in many


# ---------------------------------------------------------------------- files


@pytest.mark.parametrize(
    "content, reason",
    [
        ("Name,Phone\nJane,91234567\n", "Unsupported"),
        ("Dear customer,\nyour statement is ready.\n", "Unsupported"),
        (statement(), "no transactions"),
        (statement("05/01/2025,NOTHING,0.00,,POS"), "no transactions"),
        (statement("someday,SHOP,1.00,,POS", "05/01/2025,SHOP,ten,,POS"), "lines 2 and 3"),
        ("Transaction Date,Withdrawal Amount,Deposit Amount,Transaction Code\n"
         "05/01/2025,1.00,,POS\n", "description"),
        ("", None),
        (b"\x89PNG\r\n\x1a\n\x00\xff\xfe", None),
        # Reading this one would put every value under the wrong heading.
        (statement("05/01/2025,SHOP,1.00,,POS,extra"), "columns"),
    ],
)
def test_files_that_are_rejected(content, reason):
    # The dashboard shows the text of a ValueError to the user.
    with pytest.raises(ValueError, match=reason):
        read_statement(content)


def test_files_saved_by_excel_can_be_read():
    text = statement("05/01/2025,CAFÉ,1.00,,POS", "06/01/2025,SHOP,2.00,,POS")
    rows = read_statement(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8"))
    assert rows["transaction_date"].tolist() == ["2025-01-05", "2025-01-06"]
    assert rows["description"].tolist() == ["CAFÉ", "SHOP"]


def test_other_columns_and_another_order_do_not_matter():
    text = (
        "Transaction Code,Balance,Deposit Amount,Withdrawal Amount,Description,Transaction Date\n"
        "POS,99.00,,1.00,SHOP,05/01/2025\n"
    )
    row = read_statement(text).iloc[0]
    assert (row["transaction_date"], row["description"], row["amount"], row["transaction_code"]) == (
        "2025-01-05", "SHOP", -1.0, "POS",
    )


def test_a_row_without_a_description_is_kept():
    row = read_one(description="")
    assert row["amount"] == -1.0
    assert row["description"]
    assert row["merchant_name"]


@pytest.mark.parametrize(
    "text",
    [
        "Transaction Date,Description,Withdrawals,Deposits\n"  # OCBC
        "05/01/2025,SHOP,1.50,\n06/01/2025,SALARY,,2000.00\n",
        "Transaction Date,Transaction Desc,Withdrawal,Deposit\n"  # UOB
        "05/01/2025,SHOP,1.50,\n06/01/2025,SALARY,,2000.00\n",
    ],
    ids=["OCBC", "UOB"],
)
def test_statements_of_other_banks(text):
    rows = read_statement(text)
    assert rows["transaction_date"].tolist() == ["2025-01-05", "2025-01-06"]
    assert rows["description"].tolist() == ["SHOP", "SALARY"]
    assert rows["amount"].tolist() == [-1.5, 2000.0]
