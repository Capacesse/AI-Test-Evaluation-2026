"""Reading a bank statement: dates, amounts, unreadable rows and rejected files."""

import pytest

from helpers import HEADING, PROJECT, read_statement, statement

from core.transformer import extract, transform


def dates(table) -> list[str]:
    return table["transaction_date"].tolist()


def amounts(table) -> list[float]:
    return table["amount"].tolist()


# --- dates -----------------------------------------------------------------

@pytest.mark.parametrize("written, meant", [
    ("05/01/2025", "2025-01-05"),
    ("31/12/2025", "2025-12-31"),
    ("2025-01-05", "2025-01-05"),
    ("2025/01/05", "2025-01-05"),
    ("2025-12-11", "2025-12-11"),
    ("2025/12/31", "2025-12-31"),
    ("29/02/2024", "2024-02-29"),
])
def test_dates_are_day_first_or_year_first(written, meant):
    assert dates(read_statement(statement(f"{written},SHOP,5.00,,POS"))) == [meant]


def test_one_file_can_mix_date_styles():
    table = read_statement(statement(
        "2025-03-04,A,1.00,,POS",
        "05/04/2025,B,2.00,,POS",
        "2025/05/06,C,3.00,,POS",
        "25/12/2025,D,4.00,,POS",
    ))
    assert dates(table) == ["2025-03-04", "2025-04-05", "2025-05-06", "2025-12-25"]
    assert table.attrs["left_out"] == []


# --- amounts ---------------------------------------------------------------

def test_withdrawals_are_negative_and_deposits_positive():
    table = read_statement(statement(
        "05/01/2025,SHOP,45.30,,POS",
        "06/01/2025,EMPLOYER,,3500.00,SAL",
    ))
    assert amounts(table) == [-45.30, 3500.00]


@pytest.mark.parametrize("withdrawal, deposit, meant", [
    ('"1,234.50"', "", -1234.50),
    ("", '"1,234.50"', 1234.50),
    ('"1,234,567.89"', "", -1234567.89),
    ('"12,000"', "", -12000.0),
])
def test_commas_separate_thousands(withdrawal, deposit, meant):
    table = read_statement(statement(f"05/01/2025,SHOP,{withdrawal},{deposit},POS"))
    assert amounts(table) == [meant]


def test_rows_without_an_amount_are_dropped_and_not_called_unreadable():
    table = read_statement(statement(
        "05/01/2025,BALANCE BROUGHT FORWARD,,,ADV",
        "05/01/2025,SHOP,5.00,,POS",
    ))
    assert table["description"].tolist() == ["SHOP"]
    assert table.attrs["left_out"] == []


def test_spaces_around_values_are_ignored():
    table = read_statement(statement(" 05/01/2025 , spotify , 9.90 , , mst "))
    row = table.iloc[0]
    assert (row["transaction_date"], row["amount"]) == ("2025-01-05", -9.90)
    assert (row["merchant_name"], row["transaction_code"]) == ("SPOTIFY", "MST")


def test_a_blank_description_does_not_lose_the_transaction():
    table = read_statement(statement("05/01/2025,,5.00,,POS"))
    assert amounts(table) == [-5.00]
    assert table["merchant_name"].iloc[0]


# --- unreadable rows -------------------------------------------------------

@pytest.mark.parametrize("bad_row", [
    "not a date,SHOP,5.00,,POS",
    ",SHOP,5.00,,POS",
    "31/02/2025,SHOP,5.00,,POS",
    "2025-02-30,SHOP,5.00,,POS",
    "2025-13-01,SHOP,5.00,,POS",
    "05/01/2025,SHOP,five,,POS",
    "05/01/2025,SHOP,N/A,,POS",
    "05/01/2025,SHOP,,five,POS",
])
def test_an_unreadable_row_is_left_out_and_reported(bad_row):
    table = read_statement(statement(
        "04/01/2025,BEFORE,1.00,,POS",
        bad_row,
        "06/01/2025,AFTER,2.00,,POS",
    ))
    assert table["description"].tolist() == ["BEFORE", "AFTER"]
    assert table.attrs["left_out"] == [3]


def test_line_numbers_match_the_file_when_it_has_blank_lines():
    text = "\n\n" + statement(
        "05/01/2025,GOOD,1.00,,POS",     # line 4
        "",
        "bad,ONE,1.00,,POS",             # line 6
        "",
        "",
        "05/01/2025,TWO,bad,,POS",       # line 9
        "06/01/2025,GOOD,2.00,,POS",
    )
    table = read_statement(text)
    assert table.attrs["left_out"] == [6, 9]
    assert amounts(table) == [-1.00, -2.00]


# --- supported and rejected files -------------------------------------------

def test_the_sample_statement_is_read_in_full():
    table = transform(extract(str(PROJECT / "bank_export_sample.csv")))
    assert len(table) == 13
    assert table.attrs["left_out"] == []
    assert round(table["amount"].sum(), 2) == 2952.75


def test_a_windows_export_with_a_byte_order_mark_is_read():
    text = "\ufeff" + statement(
        "05/01/2025,SHOP,5.00,,POS",
        "bad,SHOP,5.00,,POS",
    ).replace("\n", "\r\n")
    table = read_statement(text)
    assert (dates(table), amounts(table)) == (["2025-01-05"], [-5.00])
    assert table.attrs["left_out"] == [3]


@pytest.mark.parametrize("heading", [
    "Transaction Date,Description,Withdrawals,Deposits",
    "Transaction Date,Transaction Desc,Withdrawal,Deposit",
], ids=["OCBC", "UOB"])
def test_ocbc_and_uob_statements_are_read(heading):
    table = read_statement(
        f"{heading}\n05/01/2025,SPOTIFY,9.90,\n06/01/2025,EMPLOYER,,\"3,000.00\"\n"
    )
    assert dates(table) == ["2025-01-05", "2025-01-06"]
    assert amounts(table) == [-9.90, 3000.00]
    assert table["merchant_name"].tolist() == ["SPOTIFY", "EMPLOYER"]


@pytest.mark.parametrize("text", [
    "",
    "\n\n",
    "hello world",
    "Name,Age\nAnn,30\n",
    "Transaction Date,Withdrawal Amount,Deposit Amount,Transaction Code\n05/01/2025,5.00,,POS\n",
    HEADING,
    HEADING + "\n",
    statement("05/01/2025,NO AMOUNT,,,POS"),
    statement("bad,SHOP,5.00,,POS", "05/01/2025,SHOP,bad,,POS"),
], ids=[
    "empty", "blank lines", "text", "another table", "no description column",
    "heading only", "heading and newline", "no amounts", "nothing readable",
])
def test_files_that_are_not_statements_or_have_no_transactions_are_rejected(text):
    with pytest.raises(ValueError) as error:
        read_statement(text)
    assert str(error.value).strip()


def test_a_picture_named_csv_is_rejected(tmp_path):
    picture = tmp_path / "picture.csv"
    picture.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\xff\xfe")
    with pytest.raises(ValueError):
        transform(extract(str(picture)))


def test_a_file_with_only_unreadable_rows_says_which_lines():
    with pytest.raises(ValueError, match=r"\b2\b.*\b4\b"):
        read_statement(statement("bad,A,5.00,,POS", "", "bad,B,5.00,,POS"))


# --- telling transactions apart -----------------------------------------------

def test_transactions_that_differ_get_different_identities():
    table = read_statement(statement(
        "05/01/2025,SHOP,5.00,,POS",
        "06/01/2025,SHOP,5.00,,POS",
        "05/01/2025,SHOP,5.01,,POS",
        "05/01/2025,SHOP,,5.00,POS",
        "05/01/2025,OTHER,5.00,,POS",
        "05/01/2025,SHOP,5.00,,POS",     # a second, equal purchase that day
    ))
    assert table["transaction_hash"].is_unique


def test_reading_a_statement_twice_gives_the_same_identities():
    text = statement("05/01/2025,SHOP,5.00,,POS", "05/01/2025,SHOP,5.00,,POS")
    first, second = read_statement(text), read_statement(text)
    assert first["transaction_hash"].tolist() == second["transaction_hash"].tolist()


# --- merchant names -------------------------------------------------------------

@pytest.mark.parametrize("description, merchant", [
    # The examples in ABOUT.md
    ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
    ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
    ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
    # Other card payments
    ("GRAB* A-4KDLX9WWWWAV SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
    ("GRAB*FOOD SI SGP 25MAR 5264-7110-0000-0000", "GRAB FOOD"),
    ("NETFLIX.COM SI SGP 09JAN 5264-7110-0000-0000 000000", "NETFLIX.COM"),
    ("WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000 000000", "WATSONS"),
    # Reference numbers in other places
    ("1234567 CORNER STORE", "CORNER STORE"),
    ("CORNER STORE #12", "CORNER STORE"),
    ("SHOPEE*ORDER123", "SHOPEE"),
    # Company endings
    ("ACME TRADING PTE LTD", "ACME TRADING"),
    # One name for a merchant that the bank writes in several ways
    ("FAIRPRICE XTRA JURONG SI SGP 02JAN 5264-7110-0000-0000 000000", "FAIRPRICE"),
    ("NTUC FAIRPRICE", "FAIRPRICE"),
    ("FAIRPRICE FINEST", "FAIRPRICE"),
    ("APPLE.COM/BILL SI SGP 01JAN 5264-7110-0000-0000", "APPLE.COM"),
    ("MCDONALDS", "MCDONALD'S"),
    ("COMFORTDELGRO", "COMFORT DELGRO"),
    ("SP SERVICES", "SINGAPORE POWER"),
    ("AMZNPRIMESG SI SGP 01JAN 5264-7110-0000-0000", "AMAZON PRIME"),
    # Nothing to remove
    ("CORNER STORE", "CORNER STORE"),
    ("corner store", "CORNER STORE"),
])
def test_merchant_names(description, merchant):
    table = read_statement(statement(f"05/01/2025,{description},5.00,,POS"))
    assert table["merchant_name"].tolist() == [merchant]


def test_no_card_number_survives_in_a_merchant_name():
    table = transform(extract(str(PROJECT / "bank_export_sample.csv")))
    assert table["description"].str.contains("5264-7110").any()
    assert not table["merchant_name"].str.contains("5264|7110|0000-0000").any()
