"""Reading and cleaning a bank statement: core/transformer.py."""

import pytest

from helpers import SAMPLE_FILE, clean, clean_row, statement
from core.transformer import describe_lines, extract, transform

CARD = "5264-7110-0000-0000"


# Dates -----------------------------------------------------------------------

@pytest.mark.parametrize("written, expected", [
    ("05/01/2025", "2025-01-05"),   # day first, though it could be read as 1 May
    ("5/1/2025", "2025-01-05"),
    ("12/11/2025", "2025-11-12"),
    ("31/12/2024", "2024-12-31"),
    ("29/02/2024", "2024-02-29"),
    ("05-01-2025", "2025-01-05"),
    ("05 Jan 2025", "2025-01-05"),
    ("2025-01-05", "2025-01-05"),
    ("2025/01/05", "2025-01-05"),
    ("2025-11-12", "2025-11-12"),   # year first is never read as 11 December
    ("2025/11/12", "2025-11-12"),
    (" 05/01/2025 ", "2025-01-05"),
])
def test_dates_are_read_day_first_or_year_first(written, expected):
    row = clean_row(date=written)
    assert row["transaction_date"] == expected
    assert row["year_month"] == expected[:7]


def test_each_row_can_use_its_own_date_style():
    result = clean(statement(
        ("03/02/2025", "A", "1", "", ""),
        ("2025-02-04", "B", "1", "", ""),
        ("2025/02/05", "C", "1", "", ""),
        ("28/02/2025", "D", "1", "", ""),
    ))
    assert list(result["transaction_date"]) == ["2025-02-03", "2025-02-04", "2025-02-05", "2025-02-28"]


@pytest.mark.parametrize("written", [
    "", "   ", "yesterday", "31/02/2025", "29/02/2025", "2025-02-30", "2025-13-01", "45/01/2025",
])
def test_a_row_with_an_unreadable_date_is_left_out(written):
    result = clean(statement(
        ("01/01/2025", "BEFORE", "1", "", ""),
        (written, "BAD DATE", "2", "", ""),
        ("02/01/2025", "AFTER", "3", "", ""),
    ))
    assert list(result["description"]) == ["BEFORE", "AFTER"]
    assert result.attrs["left_out"] == [3]


# Amounts ---------------------------------------------------------------------

@pytest.mark.parametrize("withdrawal, deposit, expected", [
    ("45.30", "", -45.30),
    ("", "3500.00", 3500.00),
    ("1,234.50", "", -1234.50),
    ("", "1,234.50", 1234.50),
    ("", "12,345,678.90", 12345678.90),
    ("1,000", "", -1000.00),
    ("0.01", "", -0.01),
    (" 45.30 ", "  ", -45.30),
    ("45.30", "0.00", -45.30),
    ("0", "12", 12.00),
])
def test_withdrawals_are_negative_and_deposits_positive(withdrawal, deposit, expected):
    assert clean_row(withdrawal=withdrawal, deposit=deposit)["amount"] == pytest.approx(expected)


@pytest.mark.parametrize("withdrawal, deposit", [
    ("abc", ""), ("12.3.4", ""), ("", "n/a"), ("nan", ""), ("12 34", ""),
    ("12,50", ""),        # not a thousands comma: 1250 would be a guess
    ("abc", "20.00"),     # half of the row can be read, but not all of it
])
def test_a_row_with_an_unreadable_amount_is_left_out(withdrawal, deposit):
    result = clean(statement(
        ("01/01/2025", "BEFORE", "1", "", ""),
        ("02/01/2025", "BAD AMOUNT", withdrawal, deposit, ""),
        ("03/01/2025", "AFTER", "3", "", ""),
    ))
    assert list(result["description"]) == ["BEFORE", "AFTER"]
    assert list(result["amount"]) == [-1, -3]
    assert result.attrs["left_out"] == [3]


@pytest.mark.parametrize("withdrawal, deposit", [("", ""), ("0", ""), ("0.00", "0.00"), (" ", " ")])
def test_a_row_with_no_amount_is_dropped_without_a_complaint(withdrawal, deposit):
    result = clean(statement(
        ("01/01/2025", "CARD CHECK", withdrawal, deposit, ""),
        ("02/01/2025", "REAL", "3", "", ""),
    ))
    assert list(result["description"]) == ["REAL"]
    assert result.attrs["left_out"] == []


# The lines reported to the user ------------------------------------------------

def test_reported_lines_match_the_lines_of_the_file():
    result = clean(statement(
        ("bad", "LINE 2", "1", "", ""),
        ("01/01/2025", "LINE 3", "1", "", ""),
        ("01/01/2025", "LINE 4", "bad", "", ""),
        ("01/01/2025", "LINE 5", "", "", ""),
        ("01/01/2025", "LINE 6", "", "bad", ""),
    ))
    assert result.attrs["left_out"] == [2, 4, 6]


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"])
def test_blank_lines_do_not_shift_the_reported_lines(newline):
    lines = [
        b"", b"",
        b"Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code",
        b"01/01/2025,LINE 4,1,,",
        b"",
        b"bad,LINE 6,1,,",
    ]
    result = clean(newline.join(lines) + newline)
    assert list(result["description"]) == ["LINE 4"]
    assert result.attrs["left_out"] == [6]


@pytest.mark.parametrize("lines, expected", [
    ([4], "line 4"),
    ([4, 7], "lines 4 and 7"),
    ([2, 3, 9], "lines 2, 3 and 9"),
    ([1, 2, 3, 4, 5, 6], "lines 1, 2, 3, 4, 5 and 6"),
    ([1, 2, 3, 4, 5, 6, 7], "lines 1, 2, 3, 4, 5 and 2 more"),
    (list(range(1, 101)), "lines 1, 2, 3, 4, 5 and 95 more"),
])
def test_lines_are_described_in_words(lines, expected):
    assert describe_lines(lines) == expected


# Files that must be rejected ---------------------------------------------------

DBS = b"Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code\n"


@pytest.mark.parametrize("content", [
    pytest.param(b"", id="empty file"),
    pytest.param(b"\n\n  \n", id="only blank lines"),
    pytest.param(DBS, id="only a heading"),
    pytest.param(DBS + b",,,,\n,,,,\n", id="only empty rows"),
    pytest.param(DBS + b"01/01/2025,CARD CHECK,0.00,,POS\n", id="only zero amounts"),
    pytest.param(DBS + b"bad,X,1,,POS\n", id="only unreadable rows"),
    pytest.param(b"name,age\nann,30\n", id="another kind of csv"),
    pytest.param(b"Dear customer, your statement is ready.\n", id="a letter"),
    pytest.param(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe\x00", id="a picture"),
    pytest.param(b"Transaction Date,Withdrawal Amount,Deposit Amount,Transaction Code\n01/01/2025,1,,POS\n",
                 id="no description column"),
    pytest.param(b"Description,Withdrawal Amount,Deposit Amount,Transaction Code\nX,1,,POS\n",
                 id="no date column"),
    pytest.param(DBS + b"01/01/2025,ACME, LTD,5.00,,POS\n", id="an unquoted comma shifts the columns"),
])
def test_a_file_that_cannot_be_imported_is_rejected_with_a_reason(content):
    with pytest.raises(ValueError) as error:
        clean(content)
    assert str(error.value).strip()


def test_the_rejection_names_the_unreadable_lines():
    with pytest.raises(ValueError, match="line 2"):
        clean(DBS + b"bad,X,1,,POS\n")


# What a file may look like -----------------------------------------------------

def test_a_file_saved_by_excel_with_a_byte_order_mark_is_read():
    result = clean(b"\xef\xbb\xbf" + statement(("01/01/2025", "KOPI", "1.20", "", "POS")))
    assert list(result["description"]) == ["KOPI"]


def test_a_file_can_be_read_from_a_path(tmp_path):
    path = tmp_path / "statement.csv"
    path.write_bytes(statement(("01/01/2025", "KOPI", "1.20", "", "POS")))
    assert list(transform(extract(str(path)))["amount"]) == [-1.20]


def test_columns_may_come_in_any_order():
    result = clean(
        b"Transaction Code,Deposit Amount,Withdrawal Amount,Description,Transaction Date\n"
        b"POS,,7.00,KOPI,05/01/2025\n"
    )
    assert result.iloc[0][["transaction_date", "amount", "transaction_code"]].tolist() == ["2025-01-05", -7.0, "POS"]


def test_the_code_is_tidied_and_may_be_missing():
    result = clean(statement(
        ("01/01/2025", "A", "1", "", " pos "),
        ("01/01/2025", "B", "1", "", ""),
    ))
    assert result["transaction_code"].iloc[0] == "POS"
    assert result["transaction_code"].isna().tolist() == [False, True]


@pytest.mark.parametrize("text", [
    "MCDONALD'S JURONG", 'THE "BEST" SHOP', "CAFÉ CRÈME", "拉面馆", "NOODLES 🍜", "NULL", "NA", "A, B & CO",
    "<SCRIPT>ALERT(1)</SCRIPT>", "'); DROP TABLE TRANSACTIONS;--", "LONG " * 400 + "END",
])
def test_unusual_descriptions_are_kept_as_written(text):
    assert clean_row(description=text)["description"] == text


@pytest.mark.parametrize("text", ["", "    "])
def test_a_blank_description_gets_a_name(text):
    row = clean_row(description=text)
    assert row["description"].strip()
    assert row["merchant_name"].strip()


# Merchant names ----------------------------------------------------------------

@pytest.mark.parametrize("description, merchant", [
    # From ABOUT.md
    (f"GRAB* GPC-000000000000 SI SGP 25MAR {CARD}", "GRAB"),
    (f"GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV {CARD}", "YOUTUBE PREMIUM"),
    (f"FP*FOOD PANDA SINGAPORE SGP 22APR {CARD}", "FOOD PANDA"),
    # From the sample statement
    (f"FAIRPRICE XTRA JURONG SI SGP 02JAN {CARD} 000000", "FAIRPRICE"),
    (f"WATSONS SINGAPORE SI SGP 08JAN {CARD} 000000", "WATSONS"),
    (f"NETFLIX.COM SI SGP 09JAN {CARD} 000000", "NETFLIX.COM"),
    (f"GOOGLE*YOUTUBEPREMIUM SI SGP 11JAN {CARD} 000000", "YOUTUBE PREMIUM"),
    # Reference numbers in other places
    ("GRAB* A-8XK2PQ7WWX SI SGP 25MAR " + CARD, "GRAB"),
    ("SHOPEE*REF12345", "SHOPEE"),
    ("SHOPEE #98765", "SHOPEE"),
    ("1234567 KOPITIAM", "KOPITIAM"),
    # One merchant written in several ways
    ("GRAB*FOOD SI SGP 25MAR " + CARD, "GRAB FOOD"),
    ("GRABFOOD", "GRAB FOOD"),
    ("NTUC FAIRPRICE", "FAIRPRICE"),
    ("FAIRPRICE FINEST", "FAIRPRICE"),
    ("MCDONALDS", "MCDONALD'S"),
    ("COMFORTDELGRO", "COMFORT DELGRO"),
    ("CDG TAXI", "COMFORT DELGRO"),
    ("SP SERVICES", "SINGAPORE POWER"),
    ("APPLE.COM/BILL", "APPLE.COM"),
    ("GRAB TAXI", "GRAB TRANSPORT"),
    ("ACME PTE LTD", "ACME"),
])
def test_merchant_names_are_cleaned(description, merchant):
    assert clean_row(description=description)["merchant_name"] == merchant


def test_card_numbers_never_reach_the_merchant_names():
    merchants = transform(extract(str(SAMPLE_FILE)))["merchant_name"]
    assert len(merchants) == 13
    assert not merchants.str.contains("5264|SGP").any()


def test_visits_on_different_days_share_one_merchant():
    result = clean(statement(
        (("25/03/2025"), f"GRAB* GPC-111111111111 SI SGP 25MAR {CARD}", "5", "", ""),
        (("26/03/2025"), f"GRAB* GPC-222222222222 SI SGP 26MAR {CARD}", "6", "", ""),
    ))
    assert result["merchant_name"].nunique() == 1


# Telling transactions apart ------------------------------------------------------

def test_different_transactions_have_different_ids():
    result = clean(statement(
        ("01/01/2025", "KOPI", "1.20", "", "POS"),
        ("02/01/2025", "KOPI", "1.20", "", "POS"),    # another day
        ("01/01/2025", "KOPI", "1.30", "", "POS"),    # another amount
        ("01/01/2025", "TEH", "1.20", "", "POS"),     # another description
        ("01/01/2025", "KOPI", "", "1.20", "POS"),    # money back
        ("01/01/2025", "KOPI", "1.20", "", "POS"),    # a second cup
        ("01/01/2025", "KOPI", "1.20", "", "POS"),    # and a third
    ))
    assert len(result) == 7
    assert result["transaction_hash"].is_unique


def test_the_id_does_not_depend_on_how_the_date_or_amount_is_written():
    a = clean_row(date="05/01/2025", withdrawal="1,234.50")
    b = clean_row(date="2025-01-05", withdrawal="1234.5")
    assert a["transaction_hash"] == b["transaction_hash"]
