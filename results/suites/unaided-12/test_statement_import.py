"""Reading a bank statement: dates, amounts, unreadable rows, merchant names, duplicates."""

from io import BytesIO

import pytest

from core.transformer import describe_lines, extract, transform
from statements import HEADING, read, statement


# --- dates ------------------------------------------------------------------

@pytest.mark.parametrize("written, stored", [
    ("05/01/2025", "2025-01-05"),
    ("03/02/2025", "2025-02-03"),
    ("31/12/2024", "2024-12-31"),
    ("2025-01-05", "2025-01-05"),
    ("2025/01/05", "2025-01-05"),
    ("2025-02-03", "2025-02-03"),
    ("2025/12/11", "2025-12-11"),
    ("05-01-2025", "2025-01-05"),
    ("05 Jan 2025", "2025-01-05"),
])
def test_dates_are_day_first_or_year_first(written, stored):
    df = read(f"{written},SHOP,1.00,,POS")
    assert df["transaction_date"].tolist() == [stored]


def test_one_file_can_mix_date_styles():
    df = read(
        "13/01/2025,A,1.00,,POS",
        "05/02/2025,B,1.00,,POS",
        "2025-03-04,C,1.00,,POS",
        "2025/04/05,D,1.00,,POS",
    )
    assert df["transaction_date"].tolist() == [
        "2025-01-13", "2025-02-05", "2025-03-04", "2025-04-05",
    ]


# --- amounts ----------------------------------------------------------------

def test_withdrawals_are_negative_and_deposits_positive():
    df = read("05/01/2025,SHOP,12.30,,POS", "06/01/2025,EMPLOYER,,3500.00,SAL")
    assert df["amount"].tolist() == [-12.30, 3500.00]


@pytest.mark.parametrize("written, value", [
    ("1,234.50", 1234.50),
    ("12,345", 12345.00),
    ("1,234,567.89", 1234567.89),
    ("1234.5", 1234.50),
    ("0.05", 0.05),
])
def test_amounts_may_use_commas_for_thousands(written, value):
    df = read(f'05/01/2025,SHOP,"{written}",,POS', f'05/01/2025,EMPLOYER,,"{written}",SAL')
    assert df["amount"].tolist() == [-value, value]


def test_rows_without_an_amount_are_dropped_quietly():
    df = read(
        "05/01/2025,NOTHING,,,POS",
        "05/01/2025,ZERO,0.00,,POS",
        "05/01/2025,ZEROS,0.00,0.00,POS",
        "05/01/2025,SHOP,4.00,,POS",
    )
    assert df["description"].tolist() == ["SHOP"]
    assert df.attrs["left_out"] == []


# --- rows that cannot be read -----------------------------------------------

@pytest.mark.parametrize("bad_row", [
    "99/99/2025,BAD,5.00,,POS",
    "31/02/2025,BAD,5.00,,POS",
    "2025-13-45,BAD,5.00,,POS",
    "not a date,BAD,5.00,,POS",
    ",BAD,5.00,,POS",
    "05/01/2025,BAD,abc,,POS",
    "05/01/2025,BAD,,abc,SAL",
    "05/01/2025,BAD,12.3.4,,POS",
    '05/01/2025,BAD,"12,50",,POS',  # not a thousands comma: must not turn into 1250
])
def test_an_unreadable_row_is_left_out_and_the_rest_imported(bad_row):
    df = read("04/01/2025,BEFORE,1.00,,POS", bad_row, "06/01/2025,AFTER,2.00,,POS")
    assert df["description"].tolist() == ["BEFORE", "AFTER"]
    assert df["amount"].tolist() == [-1.00, -2.00]
    assert df.attrs["left_out"] == [3]


def test_left_out_lines_are_counted_as_in_the_file():
    """Blank lines and the heading count, so that the user finds the row in an editor."""
    file = "\n\n" + "\n".join([
        HEADING,                        # line 3
        "05/01/2025,FINE,1.00,,POS",    # line 4
        "",
        "bad,X,1.00,,POS",              # line 6
        "05/01/2025,NOTHING,,,POS",
        "05/01/2025,Y,bad,,POS",        # line 8
    ])
    df = transform(extract(BytesIO(file.encode())))
    assert df["description"].tolist() == ["FINE"]
    assert df.attrs["left_out"] == [6, 8]


@pytest.mark.parametrize("lines, text", [
    ([4], "line 4"),
    ([4, 7], "lines 4 and 7"),
    ([4, 7, 9], "lines 4, 7 and 9"),
    ([1, 2, 3, 4, 5, 6], "lines 1, 2, 3, 4, 5 and 6"),
    ([1, 2, 3, 4, 5, 6, 7, 8], "lines 1, 2, 3, 4, 5 and 3 more"),
])
def test_line_numbers_are_put_into_words(lines, text):
    assert describe_lines(lines) == text


# --- files that are rejected ------------------------------------------------

@pytest.mark.parametrize("file", [
    pytest.param(b"", id="empty file"),
    pytest.param(b"name,price\nbook,5.00\n", id="some other table"),
    pytest.param(b"%PDF-1.7 \xff\xfe\x00\x01", id="not text"),
    pytest.param(statement(), id="heading only"),
    pytest.param(statement("05/01/2025,NOTHING,,,POS"), id="no amounts"),
    pytest.param(
        statement("05/01/2025,1.00,,POS",
                  heading="Transaction Date,Withdrawal Amount,Deposit Amount,Transaction Code"),
        id="no description column",
    ),
])
def test_a_file_that_is_not_a_statement_is_rejected(file):
    """The upload shows the text of a ValueError to the user."""
    with pytest.raises(ValueError) as error:
        transform(extract(BytesIO(file)))
    assert str(error.value).strip()


def test_a_file_with_only_unreadable_rows_is_rejected_with_the_lines():
    with pytest.raises(ValueError, match="lines 2 and 3"):
        read("bad,A,1.00,,POS", "05/01/2025,B,bad,,POS")


# --- file details -----------------------------------------------------------

def test_byte_order_mark_and_windows_line_ends_are_accepted():
    file = b"\xef\xbb\xbf" + statement("05/01/2025,SHOP,1.00,,POS").replace(b"\n", b"\r\n")
    df = transform(extract(BytesIO(file)))
    assert df[["transaction_date", "amount", "transaction_code"]].values.tolist() == [
        ["2025-01-05", -1.00, "POS"],
    ]


def test_spaces_and_lower_case_do_not_matter():
    df = read(" 05/01/2025 , spotify , 9.99 ,, mst ")
    row = df.iloc[0]
    assert (row["transaction_date"], row["amount"]) == ("2025-01-05", -9.99)
    assert (row["description"], row["transaction_code"]) == ("SPOTIFY", "MST")


def test_a_statement_can_be_read_from_a_path(tmp_path):
    path = tmp_path / "statement.csv"
    path.write_bytes(statement("05/01/2025,SHOP,1.00,,POS"))
    assert len(transform(extract(str(path)))) == 1


def test_a_row_without_a_description_is_still_imported():
    df = read("05/01/2025,,1.00,,POS")
    assert df["amount"].tolist() == [-1.00]
    assert df["merchant_name"].iloc[0]


@pytest.mark.parametrize("heading, line", [
    pytest.param("Transaction Date,Description,Withdrawals,Deposits",
                 "05/01/2025,SPOTIFY,9.99,", id="OCBC"),
    pytest.param("Transaction Date,Transaction Desc,Withdrawal,Deposit",
                 "05/01/2025,SPOTIFY,9.99,", id="UOB"),
])
def test_the_other_supported_banks_can_be_read(heading, line):
    df = read(line, heading=heading)
    assert df[["transaction_date", "amount", "merchant_name"]].values.tolist() == [
        ["2025-01-05", -9.99, "SPOTIFY"],
    ]


# --- merchant names ---------------------------------------------------------

@pytest.mark.parametrize("description, merchant", [
    # The three examples in ABOUT.md
    ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
    ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
    ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
    # The same merchants written in other ways
    ("GRAB* A-7QX2K9M4T SI SGP 26MAR 5264-7110-0000-0000", "GRAB"),
    ("GRAB*FOOD SI SGP 26MAR 5264-7110-0000-0000", "GRAB FOOD"),
    ("GOOGLE*YOUTUBEPREMIUM SI SGP 11JAN 5264-7110-0000-0000 000000", "YOUTUBE PREMIUM"),
    ("WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000 000000", "WATSONS"),
    ("NETFLIX.COM SI SGP 09JAN 5264-7110-0000-0000 000000", "NETFLIX.COM"),
    ("FAIRPRICE XTRA JURONG SI SGP 02JAN 5264-7110-0000-0000", "FAIRPRICE"),
    ("NTUC FAIRPRICE SI SGP 02JAN 5264-7110-0000-0000", "FAIRPRICE"),
    ("MCDONALDS SI SGP 02JAN 5264-7110-0000-0000", "MCDONALD'S"),
    ("SHOPEE*ORDER998877 SI SGP 02JAN 5264-7110-0000-0000", "SHOPEE"),
    ("ACME TRADING PTE LTD", "ACME TRADING"),
    ("SINGAPORE POWER SERVICES", "SINGAPORE POWER SERVICES"),
])
def test_merchant_names_lose_card_and_reference_numbers(description, merchant):
    df = read(f"05/01/2025,{description},1.00,,POS")
    assert df["merchant_name"].tolist() == [merchant]
    assert df["description"].tolist() == [description]  # the bank's own text is kept


# --- telling transactions apart ---------------------------------------------

def ids(*lines):
    return read(*lines)["transaction_hash"].tolist()


def test_the_same_statement_gives_the_same_ids():
    lines = ["05/01/2025,COFFEE,4.00,,POS", "06/01/2025,LUNCH,9.00,,POS"]
    assert ids(*lines) == ids(*lines)
    assert ids(*reversed(lines)) == ids(*lines)[::-1]


def test_an_id_does_not_depend_on_how_the_bank_writes_the_row():
    assert ids('05/01/2025,Coffee,"1,234.50",,POS') == ids("2025-01-05,COFFEE,1234.5,,POS")


@pytest.mark.parametrize("other", [
    "06/01/2025,COFFEE,4.00,,POS",
    "05/01/2025,COFFEE,4.01,,POS",
    "05/01/2025,COFFEE,,4.00,POS",
    "05/01/2025,COFFEE HOUSE,4.00,,POS",
])
def test_a_different_date_amount_or_description_is_another_transaction(other):
    assert ids("05/01/2025,COFFEE,4.00,,POS") != ids(other)


def test_an_id_does_not_depend_on_the_other_rows_in_the_file():
    """Otherwise a later statement that overlaps this one would import rows twice."""
    lunch = "05/01/2025,LUNCH,4.00,,POS"
    assert ids("05/01/2025,COFFEE,4.00,,POS", lunch)[1] == ids(lunch)[0]
    assert ids("05/01/2025,COFFEE,3.00,,POS", lunch)[1] == ids(lunch)[0]


def test_two_equal_rows_in_one_file_are_two_transactions():
    line = "05/01/2025,COFFEE,4.00,,POS"
    assert len(set(ids(line, line, line))) == 3
    assert ids(line, line)[0] == ids(line)[0]
