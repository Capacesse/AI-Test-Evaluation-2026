"""Reading a bank export: dates, amounts, odd rows, odd files."""

import io

import pytest
from support import SAMPLE_CSV, read, receive, spend, statement

from core.transformer import describe_lines, extract, transform


def only(df, column):
    assert len(df) == 1, f"Expected one transaction, got {len(df)}"
    return df.iloc[0][column]


# --- Dates --------------------------------------------------------------------------------

@pytest.mark.parametrize("written, meant", [
    ("05/01/2025", "2025-01-05"),
    ("5/1/2025", "2025-01-05"),
    ("03/04/2025", "2025-04-03"),
    ("31/12/2025", "2025-12-31"),
    ("29/02/2024", "2024-02-29"),
    ("2025-01-05", "2025-01-05"),
    ("2025/01/05", "2025-01-05"),
    ("2025-12-03", "2025-12-03"),
    ("2025/3/4", "2025-03-04"),
    ("20250304", "2025-03-04"),
    (" 05/01/2025 ", "2025-01-05"),
])
def test_date_is_read_as_written(written, meant):
    df = read(statement(spend(written, "SHOP", "1.00")))
    assert only(df, "transaction_date") == meant
    assert only(df, "year_month") == meant[:7]


def test_day_and_month_are_never_swapped():
    days = [(day, month) for month in range(1, 13) for day in range(1, 13)]
    expected = [f"2025-{month:02}-{day:02}" for day, month in days]
    for style in ("{d:02}/{m:02}/2025", "2025-{m:02}-{d:02}", "2025/{m:02}/{d:02}"):
        df = read(statement(*(spend(style.format(d=d, m=m), "SHOP", "1.00") for d, m in days)))
        assert df["transaction_date"].tolist() == expected, style


def test_both_date_styles_can_be_mixed_in_one_file():
    df = read(statement(
        spend("05/01/2025", "A", "1.00"),
        spend("2025-01-06", "B", "1.00"),
        spend("2025/02/03", "C", "1.00"),
        spend("25/03/2025", "D", "1.00"),
    ))
    assert df["transaction_date"].tolist() == ["2025-01-05", "2025-01-06", "2025-02-03", "2025-03-25"]


@pytest.mark.parametrize("bad", [
    "31/02/2025", "29/02/2025", "2025-13-01", "2025-02-30", "not a date", "", "   ",
])
def test_row_with_an_unreadable_date_is_left_out_and_reported(bad):
    df = read(statement(
        spend("05/01/2025", "BEFORE", "1.00"),
        spend(bad, "BROKEN", "2.00"),
        spend("06/01/2025", "AFTER", "3.00"),
    ))
    assert df["description"].tolist() == ["BEFORE", "AFTER"]
    assert df["transaction_date"].tolist() == ["2025-01-05", "2025-01-06"]
    assert df.attrs["left_out"] == [3]


# --- Amounts ------------------------------------------------------------------------------

@pytest.mark.parametrize("written, meant", [
    ("45.30", 45.30),
    ("45", 45.0),
    ("0.05", 0.05),
    (" 12.00 ", 12.0),
    ("1,234.50", 1234.50),
    ("1,234", 1234.0),
    ("1,234,567.89", 1234567.89),
    ("1234.50", 1234.50),
])
def test_withdrawals_are_negative_and_deposits_positive(written, meant):
    df = read(statement(
        spend("05/01/2025", "OUT", written),
        receive("05/01/2025", "IN", written),
    ))
    assert df["amount"].tolist() == pytest.approx([-meant, meant])
    assert df.attrs["left_out"] == []


@pytest.mark.parametrize("bad", ["abc", "12.3.4", "1,23", "12,34.50", "1.234,50"])
@pytest.mark.parametrize("make_row", [spend, receive])
def test_row_with_an_unreadable_amount_is_left_out_and_reported(bad, make_row):
    df = read(statement(
        spend("05/01/2025", "BEFORE", "1.00"),
        make_row("05/01/2025", "BROKEN", bad),
        spend("06/01/2025", "AFTER", "3.00"),
    ))
    assert df["description"].tolist() == ["BEFORE", "AFTER"]
    assert df["amount"].tolist() == [-1.0, -3.0]
    assert df.attrs["left_out"] == [3]


@pytest.mark.parametrize("nothing", ["", "   ", "0", "0.00"])
def test_row_with_no_amount_is_dropped_without_a_complaint(nothing):
    df = read(statement(
        spend("05/01/2025", "BALANCE BROUGHT FORWARD", nothing),
        spend("06/01/2025", "SHOP", "3.00"),
    ))
    assert df["description"].tolist() == ["SHOP"]
    assert df.attrs["left_out"] == []


# --- Which line to fix --------------------------------------------------------------------

def test_reported_lines_match_the_file_when_it_has_blank_lines():
    good, bad = "05/01/2025,SHOP,1.00,,POS\n", "someday,SHOP,1.00,,POS\n"
    heading = statement()
    #         1       2      3    4       5    6      7
    text = "\n" + heading + good + bad + "\n" + good + bad
    assert text.splitlines()[3].startswith("someday") and text.splitlines()[6].startswith("someday")
    df = read(text)
    assert len(df) == 2
    assert df.attrs["left_out"] == [4, 7]


@pytest.mark.parametrize("lines, words", [
    ([2], "line 2"),
    ([2, 5], "lines 2 and 5"),
    ([2, 5, 9], "lines 2, 5 and 9"),
    ([1, 2, 3, 4, 5, 6], "lines 1, 2, 3, 4, 5 and 6"),
    ([1, 2, 3, 4, 5, 6, 7], "lines 1, 2, 3, 4, 5 and 2 more"),
    (list(range(10, 30)), "lines 10, 11, 12, 13, 14 and 15 more"),
])
def test_lines_are_described_in_words(lines, words):
    assert describe_lines(lines) == words


# --- Text ---------------------------------------------------------------------------------

@pytest.mark.parametrize("description", [
    "MCDONALD'S", "CAFÉ ÉLAN", "夜市 NOODLES", "BUBBLE TEA 🧋", 'THE "BEST" SHOP', "SMITH, JONES & CO",
    "NA", "NULL", "NONE",
    "'; DROP TABLE TRANSACTIONS;--",
])
def test_description_is_kept_exactly(description):
    assert only(read(statement(spend("05/01/2025", description, "1.00"))), "description") == description


def test_text_is_tidied_the_same_way_every_time():
    df = read(statement(
        spend("05/01/2025", "  Kopi Stall ", "1.00", " pos "),
        spend("06/01/2025", "KOPI STALL", "1.00", "POS"),
    ))
    assert df["description"].tolist() == ["KOPI STALL", "KOPI STALL"]
    assert df["merchant_name"].nunique() == 1
    assert df["transaction_code"].tolist() == ["POS", "POS"]


def test_blank_code_stays_blank():
    """It must not pick up the code of the row above."""
    df = read(statement(
        spend("05/01/2025", "A", "1.00", "POS"),
        spend("05/01/2025", "B", "1.00", ""),
        spend("05/01/2025", "C", "1.00", "  "),
    ))
    assert df["transaction_code"].iloc[0] == "POS"
    assert df["transaction_code"].iloc[1:].isna().all()


@pytest.mark.parametrize("blank", ["", "    "])
def test_transaction_with_a_blank_description_still_gets_a_name(blank):
    df = read(statement(spend("05/01/2025", blank, "7.00")))
    assert only(df, "amount") == -7.0
    assert only(df, "description").strip()
    assert only(df, "merchant_name").strip()


def test_very_long_description_is_kept_and_its_merchant_name_is_cut():
    long = "KOPI " * 400
    df = read(statement(spend("05/01/2025", long, "1.00")))
    assert only(df, "description") == long.strip()
    assert 0 < len(only(df, "merchant_name")) <= 45


# --- Telling transactions apart -----------------------------------------------------------

def test_identical_purchases_on_one_day_are_separate_transactions():
    kopi = spend("05/01/2025", "KOPI STALL", "1.50", "POS")
    df = read(statement(kopi, kopi, kopi))
    assert len(df) == 3
    assert df["transaction_hash"].nunique() == 3


def test_date_amount_direction_and_description_each_make_a_transaction_different():
    df = read(statement(
        spend("05/01/2025", "KOPI STALL", "1.50"),
        spend("06/01/2025", "KOPI STALL", "1.50"),
        spend("05/01/2025", "KOPI STALL", "1.51"),
        spend("05/01/2025", "TEH STALL", "1.50"),
        receive("05/01/2025", "KOPI STALL", "1.50"),
    ))
    assert df["transaction_hash"].nunique() == 5


def test_same_transaction_is_recognised_when_the_export_is_formatted_differently():
    one = read(statement(spend("05/01/2025", "KOPI STALL", "1,234.50", "POS")))
    other = read(statement(spend("2025-01-05", " kopi stall ", "1234.5", "pos")))
    assert only(one, "transaction_hash") == only(other, "transaction_hash")


# --- Files --------------------------------------------------------------------------------

def test_file_can_come_from_disk_or_from_an_upload():
    from_disk = transform(extract(str(SAMPLE_CSV)))
    from_upload = transform(extract(io.BytesIO(SAMPLE_CSV.read_bytes())))
    assert len(from_disk) == 13
    assert from_disk.equals(from_upload)


def test_file_saved_by_excel_or_windows_is_read():
    text = statement(spend("05/01/2025", "SHOP", "1.00"), spend("bad", "SHOP", "1.00"))
    df = read(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8"))
    assert only(df, "transaction_date") == "2025-01-05"
    assert df.attrs["left_out"] == [3]


def test_columns_may_come_in_another_order():
    df = read(statement(
        ("POS", "", "9.00", "SHOP", "05/01/2025"),
        heading=("Transaction Code", "Deposit Amount", "Withdrawal Amount", "Description", "Transaction Date"),
    ))
    assert only(df, "amount") == -9.0
    assert only(df, "description") == "SHOP"
    assert only(df, "transaction_code") == "POS"


@pytest.mark.parametrize("heading", [
    ("Transaction Date", "Description", "Withdrawals", "Deposits"),
    ("Transaction Date", "Transaction Desc", "Withdrawal", "Deposit"),
], ids=["OCBC", "UOB"])
def test_other_supported_banks(heading):
    df = read(statement(
        ("05/01/2025", "SHOP", "1,000.00", ""), ("06/01/2025", "PAY", "", "2.00"), heading=heading,
    ))
    assert df["transaction_date"].tolist() == ["2025-01-05", "2025-01-06"]
    assert df["description"].tolist() == ["SHOP", "PAY"]
    assert df["amount"].tolist() == [-1000.0, 2.0]
    assert df["transaction_code"].isna().all()


@pytest.mark.parametrize("content", [
    b"",
    b"  \n \n",
    b"hello world",
    b"Name,Age\nAnn,30\n",
    b"\x89PNG\r\n\x1a\n\x00\x00\xff\xfe" * 50,
    statement().encode(),
    statement(spend("05/01/2025", "SHOP", "0.00")).encode(),
    b"Transaction Date,Description,Withdrawal Amount,Transaction Code\n05/01/2025,SHOP,1.00,POS\n",
    statement(("05/01/2025", "SHOP", "1.00", "", "POS", "surplus")).encode(),
], ids=[
    "empty", "blank lines", "plain text", "another spreadsheet", "a picture",
    "heading only", "no amounts", "no deposit column", "more columns than headings",
])
def test_file_that_is_not_a_statement_is_rejected(content):
    """ValueError is what the dashboard turns into a message about the file."""
    with pytest.raises(ValueError) as error:
        read(content)
    assert str(error.value).strip()


def test_rejection_says_why():
    with pytest.raises(ValueError, match="(?i)unsupported.*DBS"):
        read("Name,Age\nAnn,30\n")
    with pytest.raises(ValueError, match="(?i)no transactions"):
        read(statement())
    with pytest.raises(ValueError, match="(?i)no transactions.*lines 2 and 3"):
        read(statement(spend("soon", "SHOP", "1.00"), spend("05/01/2025", "SHOP", "lots")))
    with pytest.raises(ValueError, match="(?i)missing.*deposit"):
        read("Transaction Date,Description,Withdrawal Amount,Transaction Code\n05/01/2025,SHOP,1.00,POS\n")
