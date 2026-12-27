"""Reading a bank statement: columns, dates, amounts, bad rows and rejected files."""

import io
import re

import pytest

from finance_helpers import SAMPLE_CSV, clean, clean_rows, statement
from core.transformer import describe_lines, extract, transform


def one(*row):
    """Clean a statement with a single row and return that row."""
    result = clean_rows(row)
    assert len(result) == 1
    return result.iloc[0]


# --------------------------------------------------------------------- dates

@pytest.mark.parametrize(
    "written, expected",
    [
        ("05/01/2025", "2025-01-05"),  # day first, not 1 May
        ("03/04/2025", "2025-04-03"),
        ("12/11/2025", "2025-11-12"),
        ("13/01/2025", "2025-01-13"),
        ("31/12/2024", "2024-12-31"),
        ("29/02/2024", "2024-02-29"),
        ("5/1/2025", "2025-01-05"),
        ("2025-01-05", "2025-01-05"),  # year first, not 1 May
        ("2025/01/05", "2025-01-05"),
        ("2025-11-12", "2025-11-12"),
        ("2025/12/31", "2025-12-31"),
    ],
)
def test_dates_are_read_day_first_or_year_first(written, expected):
    row = one(written, "KOPI SHOP", "5.00", "", "POS")
    assert row["transaction_date"] == expected
    assert row["year_month"] == expected[:7]


def test_date_styles_can_be_mixed_in_one_file():
    result = clean_rows(
        ("2025-02-01", "A", "1", "", "POS"),
        ("02/01/2025", "B", "1", "", "POS"),
        ("2025/03/04", "C", "1", "", "POS"),
        ("25/12/2025", "D", "1", "", "POS"),
        ("04/03/2025", "E", "1", "", "POS"),
    )
    assert dict(zip(result["description"], result["transaction_date"])) == {
        "A": "2025-02-01",
        "B": "2025-01-02",
        "C": "2025-03-04",
        "D": "2025-12-25",
        "E": "2025-03-04",
    }


# ------------------------------------------------------------------- amounts

@pytest.mark.parametrize(
    "written, value",
    [
        ("45.30", 45.30),
        ("0.05", 0.05),
        ("7", 7.0),
        (" 12.50 ", 12.50),
        ("1,234.50", 1234.50),
        ("12,345", 12345.0),
        ("1,234,567.89", 1234567.89),
    ],
)
def test_withdrawals_are_negative_and_deposits_positive(written, value):
    assert one("2025-01-05", "SHOP", written, "", "POS")["amount"] == pytest.approx(-value)
    assert one("2025-01-05", "SHOP", "", written, "ICT")["amount"] == pytest.approx(value)


@pytest.mark.parametrize("empty", ["", "0", "0.00", "   "])
def test_rows_with_no_amount_are_dropped_without_a_warning(empty):
    result = clean_rows(
        ("2025-01-05", "BALANCE BROUGHT FORWARD", empty, empty, ""),
        ("2025-01-06", "KOPI SHOP", "5.00", "", "POS"),
    )
    assert list(result["description"]) == ["KOPI SHOP"]
    assert result.attrs["left_out"] == []


# ------------------------------------------------------- rows that are unreadable

@pytest.mark.parametrize(
    "date", ["31/02/2025", "2025-02-30", "2025-13-01", "2025-00-10", "soon", ""]
)
def test_a_row_with_an_unreadable_date_is_left_out_and_reported(date):
    result = clean_rows(
        ("2025-01-05", "FIRST", "1.00", "", "POS"),
        (date, "BROKEN", "2.00", "", "POS"),
        ("2025-01-07", "LAST", "3.00", "", "POS"),
    )
    assert list(result["description"]) == ["FIRST", "LAST"]
    assert result.attrs["left_out"] == [3]


@pytest.mark.parametrize("amount", ["abc", "1.2.3", "12,34", "1,23,456.00", "five"])
@pytest.mark.parametrize("side", ["withdrawal", "deposit"])
def test_a_row_with_an_unreadable_amount_is_left_out_and_reported(amount, side):
    broken = (amount, "") if side == "withdrawal" else ("", amount)
    result = clean_rows(
        ("2025-01-05", "FIRST", "1.00", "", "POS"),
        ("2025-01-06", "BROKEN", *broken, "POS"),
        ("2025-01-07", "LAST", "3.00", "", "POS"),
    )
    assert list(result["description"]) == ["FIRST", "LAST"]
    assert result.attrs["left_out"] == [3]


def test_reported_lines_are_the_lines_of_the_file():
    """Blank lines and dropped rows still count, so the user can find the line."""
    text = (
        "\n\n"  # lines 1 and 2
        "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code\n"  # 3
        "2025-01-05,GOOD,1.00,,POS\n"  # 4
        "\n"  # 5
        "bad date,BROKEN,2.00,,POS\n"  # 6
        "2025-01-06,NO AMOUNT,,,POS\n"  # 7
        ",,,,\n"  # 8
        "2025-01-07,BROKEN TOO,oops,,POS\n"  # 9
    )
    result = clean(text.encode())
    assert list(result["description"]) == ["GOOD"]
    assert result.attrs["left_out"] == [6, 9]


def test_describe_lines_names_the_lines():
    def numbers(lines):
        return [int(n) for n in re.findall(r"\d+", describe_lines(lines))]

    assert numbers([4]) == [4]
    assert numbers([4, 9]) == [4, 9]
    assert numbers([2, 5, 9]) == [2, 5, 9]
    assert numbers([2, 3, 4, 5, 6, 7]) == [2, 3, 4, 5, 6, 7]


def test_describe_lines_counts_the_rest_of_a_long_list():
    *named, rest = [int(n) for n in re.findall(r"\d+", describe_lines(list(range(11, 41))))]
    assert named and named == list(range(11, 11 + len(named)))
    assert rest == 30 - len(named)


# ------------------------------------------------------------ text and columns

def test_a_file_saved_by_excel_with_a_byte_order_mark_is_read():
    result = clean(b"\xef\xbb\xbf" + statement(("05/01/2025", "KOPI", "1.00", "", "POS")))
    assert len(result) == 1


def test_a_file_with_windows_line_endings_is_read():
    raw = statement(("05/01/2025", "KOPI", "1.00", "", "POS"), ("x", "BAD", "1", "", "POS"))
    result = clean(raw.replace(b"\n", b"\r\n"))
    assert list(result["description"]) == ["KOPI"]
    assert result.attrs["left_out"] == [3]


def test_columns_are_found_by_name_not_by_position():
    raw = (
        "Transaction Code,Deposit Amount,Description,Transaction Date,Withdrawal Amount\n"
        "POS,,KOPI SHOP,05/01/2025,4.50\n"
        "INT,1.20,INTEREST,06/01/2025,\n"
    )
    result = clean(raw.encode())
    assert result[["transaction_date", "amount", "description", "transaction_code"]].values.tolist() == [
        ["2025-01-05", -4.5, "KOPI SHOP", "POS"],
        ["2025-01-06", 1.2, "INTEREST", "INT"],
    ]


def test_a_path_and_an_uploaded_file_give_the_same_result():
    from_path = transform(extract(str(SAMPLE_CSV)))
    from_upload = transform(extract(io.BytesIO(SAMPLE_CSV.read_bytes())))
    assert from_path.equals(from_upload)
    assert len(from_path) == 13


@pytest.mark.parametrize(
    "text", ["CAFÉ O'BRIEN'S", "麥當勞 🍜", "\"QUOTED\", WITH COMMA", "<B>BOLD</B>", "NA", "NULL", "NONE"]
)
def test_unusual_descriptions_are_kept_as_they_are(text):
    assert one("2025-01-05", text, "5.00", "", "POS")["description"] == text


def test_a_blank_description_still_gets_a_name():
    row = one("2025-01-05", "   ", "5.00", "", "POS")
    assert row["description"].strip()
    assert row["merchant_name"].strip()


def test_very_long_descriptions_are_kept_but_the_merchant_name_stays_short():
    row = one("2025-01-05", "KOPI " * 400, "5.00", "", "POS")
    assert len(row["description"]) == len(("KOPI " * 400).strip())
    assert 0 < len(row["merchant_name"]) <= 60


def test_codes_are_tidied_and_an_empty_code_means_none():
    result = clean_rows(
        ("2025-01-05", "A", "1", "", " pos "),
        ("2025-01-05", "B", "1", "", ""),
        ("2025-01-05", "C", "1", "", "NA"),
    )
    codes = result["transaction_code"].tolist()
    assert codes[0] == "POS"
    assert not isinstance(codes[1], str)
    assert codes[2] == "NA"


def test_ocbc_and_uob_statements_are_read():
    ocbc = clean(
        b"Transaction Date,Description,Withdrawals,Deposits\n"
        b"05/01/2025,KOPI SHOP,5.00,\n06/01/2025,REFUND,,2.00\n"
    )
    uob = clean(
        b"Transaction Date,Transaction Desc,Withdrawal,Deposit\n"
        b"05/01/2025,KOPI SHOP,5.00,\n06/01/2025,REFUND,,2.00\n"
    )
    for result in (ocbc, uob):
        assert result[["transaction_date", "description", "amount"]].values.tolist() == [
            ["2025-01-05", "KOPI SHOP", -5.0],
            ["2025-01-06", "REFUND", 2.0],
        ]
        assert not any(isinstance(code, str) for code in result["transaction_code"])


# ------------------------------------------------------------- rejected files

@pytest.mark.parametrize(
    "content, reason",
    [
        pytest.param(b"", None, id="empty"),
        pytest.param(b"  \n \n", None, id="only spaces"),
        pytest.param(b"name,age\nAnn,30\n", "(?i)unsupported", id="another kind of csv"),
        pytest.param(b"Dear customer, thank you.\n", "(?i)unsupported", id="plain text"),
        pytest.param(
            b"Transaction Date,Description,Withdrawal Amount,Transaction Code\n2025-01-05,A,1,POS\n",
            "(?i)deposit",
            id="missing column",
        ),
        pytest.param(statement(), "(?i)no transactions", id="heading only"),
        pytest.param(
            statement(("2025-01-05", "NOTHING", "", "", ""), ("2025-01-06", "ZERO", "0", "0", "")),
            "(?i)no transactions",
            id="no amounts",
        ),
        pytest.param(bytes(range(128, 256)) * 20, None, id="not text"),
    ],
)
def test_files_that_are_not_statements_are_rejected_with_a_reason(content, reason):
    """The dashboard shows a ValueError to the user as the reason."""
    with pytest.raises(ValueError, match=reason) as caught:
        clean(content)
    assert str(caught.value).strip()


def test_when_no_row_is_readable_the_reason_names_the_lines():
    with pytest.raises(ValueError, match=r"(?i)no transactions.*\b2\b.*\b3\b"):
        clean_rows(("soon", "A", "1", "", "POS"), ("2025-01-05", "B", "abc", "", "POS"))


def test_rows_longer_than_the_heading_are_not_shifted_into_the_wrong_columns():
    raw = statement(("2025-01-05", "KOPI", "5.00", "", "POS", "EXTRA"))
    with pytest.raises(ValueError):
        clean(raw)


# ---------------------------------------------------- telling transactions apart

def hashes(*rows):
    return clean_rows(*rows)["transaction_hash"].tolist()


def test_the_same_transaction_always_gets_the_same_fingerprint():
    written_one_way = hashes(("2025-01-05", "Kopi Shop", "1,234.50", "", "POS"))
    written_another = hashes(("05/01/2025", " KOPI SHOP ", "1234.5", "", "pos"))
    assert written_one_way == written_another


def test_different_transactions_get_different_fingerprints():
    result = hashes(
        ("2025-01-05", "KOPI", "5.00", "", "POS"),
        ("2025-01-06", "KOPI", "5.00", "", "POS"),  # another day
        ("2025-01-05", "KOPI", "5.01", "", "POS"),  # one cent more
        ("2025-01-05", "TEH", "5.00", "", "POS"),  # another shop
        ("2025-01-05", "KOPI", "", "5.00", "POS"),  # money in, not out
        ("2025-01-05", "KOPI", "5.00", "", "POS"),  # bought twice on one day
    )
    assert len(set(result)) == 6


def test_the_order_of_the_rows_does_not_change_the_fingerprints():
    rows = [
        ("2025-01-05", "KOPI", "5.00", "", "POS"),
        ("2025-01-05", "KOPI", "5.00", "", "POS"),
        ("2025-01-06", "TEH", "3.00", "", "POS"),
    ]
    assert set(hashes(*rows)) == set(hashes(*reversed(rows)))
