"""Reading a bank statement: "Importing a statement" and "Cleaning merchant names" in ABOUT.md."""

import re

import pytest

from helpers import CARD, SAMPLE_CSV, read_statement, statement

from core.transformer import describe_lines, extract, transform


def dates(df):
    return df["transaction_date"].tolist()


def amounts(df):
    return df["amount"].tolist()


# --- Dates -------------------------------------------------------------------


@pytest.mark.parametrize(
    "written, expected",
    [
        ("05/01/2025", "2025-01-05"),
        ("01/12/2025", "2025-12-01"),
        ("31/12/2024", "2024-12-31"),
        ("2025-01-05", "2025-01-05"),
        ("2025/01/05", "2025-01-05"),
        ("2025-12-01", "2025-12-01"),
        ("2025/12/01", "2025-12-01"),
        ("2024-12-31", "2024-12-31"),
    ],
)
def test_dates_are_read_day_first_or_year_first(written, expected):
    df = read_statement(statement(f"{written},SHOP,1.00,,POS"))
    assert dates(df) == [expected]


def test_date_styles_can_be_mixed_in_one_file():
    df = read_statement(
        statement(
            "2025-02-03,SHOP A,1.00,,POS",
            "03/02/2025,SHOP B,1.00,,POS",
            "28/02/2025,SHOP C,1.00,,POS",
            "2025/02/03,SHOP D,1.00,,POS",
        )
    )
    assert dates(df) == ["2025-02-03", "2025-02-03", "2025-02-28", "2025-02-03"]


# --- Amounts -----------------------------------------------------------------


def test_withdrawals_are_negative_and_deposits_positive():
    df = read_statement(
        statement("05/01/2025,SHOP,12.34,,POS", "06/01/2025,SALARY CREDIT,,56.78,IBG")
    )
    assert amounts(df) == pytest.approx([-12.34, 56.78])


@pytest.mark.parametrize(
    "written, expected",
    [("1,234.50", 1234.50), ("12,345", 12345.0), ("1,234,567.89", 1234567.89), ("1234.50", 1234.50)],
)
def test_amounts_may_use_commas_for_thousands(written, expected):
    df = read_statement(
        statement(f'05/01/2025,SHOP,"{written}",,POS', f'06/01/2025,SALARY,,"{written}",IBG')
    )
    assert amounts(df) == pytest.approx([-expected, expected])


@pytest.mark.parametrize("withdrawal, deposit", [("", ""), ("0.00", ""), ("", "0.00")])
def test_rows_with_no_amount_are_dropped_without_a_complaint(withdrawal, deposit):
    df = read_statement(
        statement(
            f"05/01/2025,BALANCE BROUGHT FORWARD,{withdrawal},{deposit},",
            "06/01/2025,SHOP,1.00,,POS",
        )
    )
    assert dates(df) == ["2025-01-06"]
    assert df.attrs["left_out"] == []


# --- Rows that cannot be read ------------------------------------------------


@pytest.mark.parametrize(
    "bad_row",
    [
        "not a date,SHOP,1.00,,POS",
        ",SHOP,1.00,,POS",
        "31/02/2025,SHOP,1.00,,POS",
        "2025-13-01,SHOP,1.00,,POS",
        "05/01/2025,SHOP,abc,,POS",
        "05/01/2025,SHOP,,abc,IBG",
        '05/01/2025,SHOP,"12,50",,POS',  # a decimal comma, not 1,250
    ],
)
def test_an_unreadable_row_is_left_out_and_the_others_are_kept(bad_row):
    df = read_statement(
        statement("01/01/2025,SHOP A,1.00,,POS", bad_row, "09/01/2025,SHOP B,2.00,,POS")
    )
    assert dates(df) == ["2025-01-01", "2025-01-09"]
    assert amounts(df) == [-1.0, -2.0]
    assert df.attrs["left_out"] == [3]


def test_line_numbers_match_the_file_even_with_blank_lines():
    text = "\n\n" + statement(  # the heading is on line 3
        "01/01/2025,SHOP A,1.00,,POS",
        "bad,SHOP B,1.00,,POS",  # line 5
        "",
        ",,,,",
        "03/01/2025,SHOP C,oops,,POS",  # line 8
        "04/01/2025,SHOP D,1.00,,POS",
    )
    df = read_statement(text)
    assert dates(df) == ["2025-01-01", "2025-01-04"]
    assert df.attrs["left_out"] == [5, 8]


@pytest.mark.parametrize("lines", [[4], [2, 5], [2, 3, 9], [2, 3, 4, 5, 6, 7]])
def test_every_line_left_out_is_named(lines):
    assert [int(n) for n in re.findall(r"\d+", describe_lines(lines))] == lines


def test_a_long_list_of_lines_is_shortened_but_still_adds_up():
    numbers = [int(n) for n in re.findall(r"\d+", describe_lines(list(range(10, 30))))]
    named, rest = numbers[:-1], numbers[-1]
    assert named == list(range(10, 10 + len(named)))
    assert len(named) + rest == 20


# --- Files that are rejected -------------------------------------------------


@pytest.mark.parametrize(
    "text, reason",
    [
        ("Name,Colour\nApple,Red\n", r"unsupported|not (a )?supported"),
        ("Dear customer, here is your statement.\n", r"unsupported|not (a )?supported"),
        ("Transaction Date,Description,Withdrawal Amount,Transaction Code\n05/01/2025,SHOP,1.00,POS\n", "deposit"),
        (statement(), "no transactions"),
        (statement("", ",,,,"), "no transactions"),
        (statement("05/01/2025,BALANCE,,,"), "no transactions"),
        (statement("bad,SHOP,1.00,,POS"), r"(?s)no transactions.*line 2"),
        ("", ""),
    ],
    ids=[
        "other table", "plain text", "missing column", "heading only", "blank rows",
        "no amounts", "nothing readable", "empty file",
    ],
)
def test_a_file_without_a_usable_statement_is_rejected_with_a_reason(text, reason):
    with pytest.raises(ValueError, match=f"(?i){reason}") as error:
        read_statement(text)
    assert str(error.value).strip()


def test_rows_wider_than_the_heading_are_rejected_instead_of_shifted():
    with pytest.raises(ValueError, match="(?i)column"):
        read_statement(statement("05/01/2025,SHOP,1.00,,POS,extra", "06/01/2025,SHOP,2.00,,POS,extra"))


# --- Files that are accepted -------------------------------------------------


def test_sample_statement_is_read_in_full():
    df = transform(extract(str(SAMPLE_CSV)))
    assert list(zip(dates(df), amounts(df))) == [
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


def test_a_file_saved_by_excel_with_a_byte_order_mark_is_read():
    df = read_statement(b"\xef\xbb\xbf" + statement("05/01/2025,SHOP,1.00,,POS").encode())
    assert dates(df) == ["2025-01-05"]


def test_transaction_codes_are_kept_and_may_be_missing():
    df = read_statement(statement("05/01/2025,SHOP A,1.00,,POS", "06/01/2025,SHOP B,1.00,,"))
    assert df["transaction_code"].iloc[0] == "POS"
    assert df["transaction_code"].isna().tolist() == [False, True]


@pytest.mark.parametrize(
    "heading",
    [
        "Transaction Date,Description,Withdrawals,Deposits",  # OCBC
        "Transaction Date,Transaction Desc,Withdrawal,Deposit",  # UOB
    ],
)
def test_the_other_supported_banks_are_read(heading):
    df = read_statement(
        statement("05/01/2025,STARBUCKS,6.50,", "06/01/2025,REFUND,,20.00", heading=heading)
    )
    assert dates(df) == ["2025-01-05", "2025-01-06"]
    assert amounts(df) == [-6.5, 20.0]
    assert df["merchant_name"].tolist() == ["STARBUCKS", "REFUND"]


# --- Merchant names ----------------------------------------------------------


def merchant(description):
    return read_statement(statement(f"05/01/2025,{description},1.00,,"))["merchant_name"].item()


@pytest.mark.parametrize(
    "description, expected",
    [
        # The table in ABOUT.md
        ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
        ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
        ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
        # The same shops with other references
        ("GRAB* A-7XYZ12QWERTY SI SGP 01FEB 5264-7110-0000-0000", "GRAB"),
        ("GRAB*FOOD SI SGP 25MAR 5264-7110-0000-0000", "GRAB FOOD"),
        ("WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000 000000", "WATSONS"),
        ("NETFLIX.COM SI SGP 09JAN 5264-7110-0000-0000 000000", "NETFLIX.COM"),
        # Reference numbers in front of or behind the name
        ("1234567 STARBUCKS", "STARBUCKS"),
        ("STARBUCKS #1234", "STARBUCKS"),
        ("SHOPEE*ORD123", "SHOPEE"),
        # Nothing to remove, including digits and signs that belong to the name
        ("STARBUCKS", "STARBUCKS"),
        ("7-ELEVEN", "7-ELEVEN"),
        ("H&M", "H&M"),
    ],
)
def test_card_and_reference_numbers_are_removed(description, expected):
    assert merchant(description) == expected


@pytest.mark.parametrize(
    "spellings",
    [
        ("FAIRPRICE XTRA JURONG", "NTUC FAIRPRICE", "FAIRPRICE FINEST"),
        ("MCDONALDS 123", "MCDONALD S BEDOK", "MCDONALD'S"),
        ("COMFORTDELGRO", "COMFORT TAXI", "CDG TAXI", "COMFORT DELGRO"),
        ("SP SERVICES", "SINGAPORE POWER"),
    ],
)
def test_spellings_of_one_merchant_share_a_name(spellings):
    names = {merchant(f"{s} SI SGP 05JAN {CARD}") for s in spellings}
    assert len(names) == 1, names


def test_the_bank_description_is_kept_next_to_the_merchant():
    text = f"GRAB* GPC-000000000000 SI SGP 25MAR {CARD}"
    df = read_statement(statement(f"25/03/2025,{text},1.00,,"))
    assert df["description"].tolist() == [text]


def test_a_row_without_a_description_is_still_imported():
    df = read_statement(statement("05/01/2025,,1.00,,"))
    assert amounts(df) == [-1.0]
    assert df["merchant_name"].item().strip()
