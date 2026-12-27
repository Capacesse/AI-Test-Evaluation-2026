"""Reading a bank statement: formats, dates, amounts, merchant names, duplicates."""

import pytest

from helpers import HEADER, PROJECT, read_statement, statement

from core.transformer import describe_lines, extract, transform

# Known gaps, left out on purpose because the app gets them wrong today:
#   * 01/25/2025 is read as 25 January instead of being reported as unreadable.
#   * A year outside 1677-2262 (a typo such as 3025) rejects the whole file.
#   * An amount of "inf" is accepted.


def one(date="05/01/2025", description="CORNER SHOP", out="10.00", into="", code="POS"):
    """Clean a one-line statement and return that line."""
    return read_statement(statement((date, description, out, into, code))).iloc[0]


# ---- dates -----------------------------------------------------------------------
@pytest.mark.parametrize(
    "written, stored",
    [
        ("05/01/2025", "2025-01-05"),
        ("5/1/2025", "2025-01-05"),
        ("2025-01-05", "2025-01-05"),
        ("2025/01/05", "2025-01-05"),
        ("12/11/2025", "2025-11-12"),
        ("2025-11-12", "2025-11-12"),
        ("2025/11/12", "2025-11-12"),
        ("31/12/2024", "2024-12-31"),
        ("29/02/2024", "2024-02-29"),
    ],
)
def test_dates_are_day_first_or_year_first(written, stored):
    row = one(date=written)
    assert row["transaction_date"] == stored
    assert row["year_month"] == stored[:7]


def test_date_formats_can_be_mixed_in_one_file():
    df = read_statement(
        statement(
            ("03/04/2025", "A", "1", "", "POS"),
            ("2025-04-03", "B", "1", "", "POS"),
            ("25/04/2025", "C", "1", "", "POS"),
            ("2025/04/03", "D", "1", "", "POS"),
        )
    )
    assert df["transaction_date"].tolist() == [
        "2025-04-03", "2025-04-03", "2025-04-25", "2025-04-03",
    ]


@pytest.mark.parametrize("written", ["2025-01-05T00:00:00+08:00", "2025-01-05 23:59:59"])
def test_time_or_time_zone_does_not_move_the_day(written):
    assert one(date=written)["transaction_date"] == "2025-01-05"


# ---- amounts ---------------------------------------------------------------------
@pytest.mark.parametrize(
    "withdrawal, deposit, amount",
    [
        ("45.30", "", -45.30),
        ("", "3500.00", 3500.00),
        ("1,234.50", "", -1234.50),
        ("", "1,234.50", 1234.50),
        ("", "12,345,678.90", 12345678.90),
        ("1,234", "", -1234.0),
        ("0.01", "", -0.01),
        (" 7.25 ", "", -7.25),
        ("0.00", "8.00", 8.00),
        ("9.00", "0.00", -9.00),
    ],
)
def test_withdrawals_are_negative_and_deposits_positive(withdrawal, deposit, amount):
    assert one(out=withdrawal, into=deposit)["amount"] == pytest.approx(amount)


def test_rows_with_no_amount_are_dropped_without_a_complaint():
    df = read_statement(
        statement(
            ("05/01/2025", "BALANCE BROUGHT FORWARD", "", "", ""),
            ("05/01/2025", "ZERO", "0.00", "", "POS"),
            ("05/01/2025", "ZERO BOTH", "0", "0.00", "POS"),
            ("05/01/2025", "KEPT", "5.00", "", "POS"),
        )
    )
    assert df["description"].tolist() == ["KEPT"]
    assert df.attrs["left_out"] == []


# ---- rows that cannot be read ----------------------------------------------------
@pytest.mark.parametrize(
    "bad_row",
    [
        ("not a date", "BAD", "1.00", "", "POS"),
        ("", "BAD", "1.00", "", "POS"),
        ("31/02/2025", "BAD", "1.00", "", "POS"),
        ("2025-02-30", "BAD", "1.00", "", "POS"),
        ("2025-13-01", "BAD", "1.00", "", "POS"),
        ("29/02/2025", "BAD", "1.00", "", "POS"),
        ("05/01/2025", "BAD", "abc", "", "POS"),
        ("05/01/2025", "BAD", "", "abc", "POS"),
        ("05/01/2025", "BAD", "12,34.50", "", "POS"),
        ("05/01/2025", "BAD", "1.234,50", "", "POS"),
        ("05/01/2025", "BAD", "(5.00)", "", "POS"),
    ],
)
def test_unreadable_row_is_left_out_and_its_line_is_reported(bad_row):
    df = read_statement(
        statement(
            ("05/01/2025", "FIRST", "1.00", "", "POS"),
            bad_row,
            ("06/01/2025", "LAST", "2.00", "", "POS"),
        )
    )
    assert df["description"].tolist() == ["FIRST", "LAST"]
    assert df["amount"].tolist() == [-1.0, -2.0]
    assert df.attrs["left_out"] == [3]  # the heading is line 1


def test_line_numbers_count_blank_lines_as_a_text_editor_does():
    text = (
        "\n\n" + HEADER + "\n"          # heading on line 3
        "bad,A,1.00,,POS\n"             # line 4
        "\n"                            # line 5
        ",,,,\n"                        # line 6
        "05/01/2025,GOOD,1.00,,POS\n"   # line 7
        "05/01/2025,B,oops,,POS\n"      # line 8
    )
    df = read_statement(text)
    assert df["description"].tolist() == ["GOOD"]
    assert df.attrs["left_out"] == [4, 8]


@pytest.mark.parametrize(
    "lines, words",
    [
        ([4], "line 4"),
        ([4, 8], "lines 4 and 8"),
        ([2, 3, 4], "lines 2, 3 and 4"),
        ([2, 3, 4, 5, 6, 7], "lines 2, 3, 4, 5, 6 and 7"),
        ([2, 3, 4, 5, 6, 7, 8], "lines 2, 3, 4, 5, 6 and 2 more"),
    ],
)
def test_line_numbers_are_described_in_words(lines, words):
    assert describe_lines(lines) == words


# ---- files that are rejected -----------------------------------------------------
@pytest.mark.parametrize(
    "content, reason",
    [
        (b"", None),
        (b" \n \n", None),
        (b"Name,Price\nTea,2\n", "Unsupported CSV format"),
        (b"just some words", "Unsupported CSV format"),
        (HEADER.encode() + b"\n", "no transactions"),
        (statement(("05/01/2025", "ZERO", "", "", "POS")).encode(), "no transactions"),
        (b"\x89PNG\r\n\x1a\n\x00\x00\xff\xfe", None),
        (HEADER.encode() + b"\n05/01/2025,TEA,1.00,,POS,\n", "more columns than the heading"),
        (b"Transaction Date,Withdrawal Amount,Deposit Amount,Transaction Code\n"
         b"05/01/2025,1.00,,POS\n", "description"),
    ],
    ids=["empty", "blank", "other-csv", "text", "heading-only", "no-amounts", "binary",
         "extra-column", "missing-column"],
)
def test_unusable_file_is_rejected_with_a_reason(content, reason):
    # The upload form shows the text of a ValueError to the user.
    with pytest.raises(ValueError) as error:
        read_statement(content)
    assert str(error.value).strip()
    if reason:
        assert reason in str(error.value)


def test_file_with_only_unreadable_rows_is_rejected_and_names_the_lines():
    text = statement(("bad", "A", "1", "", "POS"), ("05/01/2025", "B", "x", "", "POS"))
    with pytest.raises(ValueError, match=r"no transactions.*lines 2 and 3"):
        read_statement(text)


# ---- file details that differ between banks and computers ------------------------
def test_byte_order_mark_and_windows_line_ends_are_accepted():
    text = "\ufeff" + statement(("05/01/2025", "TEA", "1.00", "", "POS")).replace("\n", "\r\n")
    df = read_statement(text)
    assert df[["transaction_date", "description", "amount"]].values.tolist() == [
        ["2025-01-05", "TEA", -1.0]
    ]


def test_statement_can_be_read_from_a_path():
    df = transform(extract(str(PROJECT / "bank_export_sample.csv")))
    assert len(df) == 13
    assert df["amount"].sum() == pytest.approx(2952.75)


@pytest.mark.parametrize(
    "text",
    [
        "Transaction Date,Description,Withdrawals,Deposits\n05/01/2025,TEA,1.50,\n06/01/2025,PAY,,20\n",
        "Transaction Date,Transaction Desc,Withdrawal,Deposit\n05/01/2025,TEA,1.50,\n06/01/2025,PAY,,20\n",
    ],
    ids=["OCBC", "UOB"],
)
def test_other_supported_banks_are_read_the_same_way(text):
    df = read_statement(text)
    assert df[["transaction_date", "description", "amount"]].values.tolist() == [
        ["2025-01-05", "TEA", -1.5], ["2025-01-06", "PAY", 20.0],
    ]


def test_transaction_code_is_trimmed_and_upper_case_and_may_be_missing():
    df = read_statement(
        statement(
            ("05/01/2025", "A", "1", "", " pos "),
            ("05/01/2025", "B", "1", "", ""),
        )
    )
    assert df["transaction_code"].iloc[0] == "POS"
    assert not isinstance(df["transaction_code"].iloc[1], str)


# ---- descriptions and merchant names ---------------------------------------------
@pytest.mark.parametrize(
    "description, merchant",
    [
        ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
        ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
        ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
        ("GRAB*A-7XK29QWE SI SGP 01FEB 5264-7110-0000-0000", "GRAB"),
        ("GRAB*FOOD A-123 SGP 01JAN 5264-7110-0000-0000", "GRAB FOOD"),
        ("NTUC FAIRPRICE JURONG SI SGP 02JAN 5264-7110-0000-0000", "FAIRPRICE"),
        ("WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000 000000", "WATSONS"),
        ("SINGAPORE POOLS PTE LTD", "SINGAPORE POOLS"),
        ("8812345 TOAST BOX", "TOAST BOX"),
        ("grab* gpc-000000000000 si sgp 25mar 5264-7110-0000-0000", "GRAB"),
    ],
)
def test_merchant_name_without_card_or_reference_numbers(description, merchant):
    row = one(description=description)
    assert row["merchant_name"] == merchant
    assert row["description"] == description.upper()  # the bank's text is kept for searching


def test_same_merchant_on_different_days_gets_one_name():
    df = read_statement(
        statement(
            ("25/03/2025", "GRAB* GPC-111111111111 SI SGP 25MAR 5264-7110-0000-0000", "5", "", ""),
            ("26/03/2025", "GRAB* GPC-222222222222 SI SGP 26MAR 5264-7110-0000-1111", "6", "", ""),
        )
    )
    assert df["merchant_name"].unique().tolist() == ["GRAB"]


@pytest.mark.parametrize(
    "text",
    ["STUFF'D", "CAFÉ NOÉ", "BUBBLE TEA 🧋", "海底捞", "A & B \"DELI\"", "TOM, DICK AND HARRY",
     "<B>BOLD</B>", "'); DROP TABLE TRANSACTIONS;--", "NA", "NULL", "NAN"],
)
def test_unusual_text_survives(text):
    row = one(description=text)
    assert row["description"] == text
    assert row["merchant_name"] == text


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_description_still_gets_a_readable_name(blank):
    row = one(description=blank)
    assert row["description"].strip()
    assert row["merchant_name"].strip()


def test_very_long_description_is_kept_in_full():
    long_text = "LONG NAME " * 200
    row = one(description=long_text)
    assert row["description"] == long_text.strip()
    assert row["merchant_name"].startswith("LONG NAME")


# ---- recognising duplicates ------------------------------------------------------
def test_identical_purchases_on_one_day_are_separate_transactions():
    df = read_statement(statement(*[("05/01/2025", "KOPI", "1.50", "", "POS")] * 3))
    assert len(df) == 3
    assert df["transaction_hash"].nunique() == 3


def test_fingerprint_does_not_depend_on_the_rest_of_the_file():
    tea = ("05/01/2025", "TEA", "1.50", "", "POS")
    alone = read_statement(statement(tea))
    among = read_statement(
        statement(("04/01/2025", "BUN", "2", "", "POS"), tea, ("06/01/2025", "PIE", "3", "", "POS"))
    )
    assert alone["transaction_hash"].iloc[0] == among["transaction_hash"].iloc[1]


@pytest.mark.parametrize(
    "other",
    [
        ("06/01/2025", "TEA", "1.50", "", "POS"),
        ("05/01/2025", "BUN", "1.50", "", "POS"),
        ("05/01/2025", "TEA", "1.51", "", "POS"),
        ("05/01/2025", "TEA", "", "1.50", "POS"),
    ],
    ids=["date", "description", "amount", "direction"],
)
def test_fingerprint_changes_with_each_part_of_a_transaction(other):
    df = read_statement(statement(("05/01/2025", "TEA", "1.50", "", "POS"), other))
    assert df["transaction_hash"].nunique() == 2


def test_fingerprints_match_those_already_stored_in_existing_databases():
    # If this changes, every statement that a user imports again is added twice.
    df = read_statement(statement(*[("05/01/2025", "CAFE", "1.00", "", "POS")] * 2))
    assert df["transaction_hash"].tolist() == ["5cccbc5a845b3870", "213e88f8a6b9fc4a"]
