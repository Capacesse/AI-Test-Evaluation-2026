"""Reading and cleaning a bank export (core/transformer.py)."""

import io

import pytest

from helpers import DBS_HEADING, SAMPLE_CSV, clean, statement

from core.transformer import describe_lines, extract, transform

GOOD_ROW = ("09/01/2025", "KEEP ME", "1.00", "", "POS")


def only_row(*row):
    """Clean a statement with one row, and return that row."""
    df = clean(statement(row))
    assert len(df) == 1
    return df.iloc[0]


# ---------------------------------------------------------------- the sample file

def test_every_row_of_the_sample_file_is_read_correctly():
    df = transform(extract(str(SAMPLE_CSV)))

    assert list(zip(df["transaction_date"], df["amount"])) == [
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
    assert df.attrs["left_out"] == []


# ---------------------------------------------------------------- dates

@pytest.mark.parametrize("written, expected", [
    ("05/01/2025", "2025-01-05"),   # day first, also when it could be read month first
    ("03/04/2025", "2025-04-03"),
    ("5/1/2025", "2025-01-05"),
    ("25/03/2025", "2025-03-25"),
    ("31/12/2024", "2024-12-31"),
    ("05-01-2025", "2025-01-05"),
    ("05 Jan 2025", "2025-01-05"),
    ("2025-01-05", "2025-01-05"),   # year first is always year, month, day
    ("2025/01/05", "2025-01-05"),
    ("2025-04-03", "2025-04-03"),
    ("2025/04/03", "2025-04-03"),
    ("2025-12-31", "2025-12-31"),
    ("29/02/2024", "2024-02-29"),
])
def test_dates_are_read_day_first_or_year_first(written, expected):
    row = only_row(written, "SHOP", "1.00", "", "POS")

    assert row["transaction_date"] == expected
    assert row["year_month"] == expected[:7]


def test_both_date_styles_can_be_used_in_one_file():
    df = clean(statement(
        ("2025-02-03", "A", "1.00", "", "POS"),
        ("03/02/2025", "B", "1.00", "", "POS"),
        ("2025/02/03", "C", "1.00", "", "POS"),
        ("13/02/2025", "D", "1.00", "", "POS"),
        ("04/02/2025", "E", "1.00", "", "POS"),
    ))

    assert df["transaction_date"].tolist() == [
        "2025-02-03", "2025-02-03", "2025-02-03", "2025-02-13", "2025-02-04",
    ]


# ---------------------------------------------------------------- amounts

def test_withdrawals_are_negative_and_deposits_are_positive():
    df = clean(statement(
        ("05/01/2025", "SHOP", "12.34", "", "POS"),
        ("05/01/2025", "REFUND", "", "56.78", "POS"),
        ("05/01/2025", "PADDED WITH ZERO", "3.00", "0.00", "POS"),
    ))

    assert df["amount"].tolist() == [-12.34, 56.78, -3.00]


@pytest.mark.parametrize("written, expected", [
    ("1,234.50", 1234.50),
    ("1,234,567.89", 1234567.89),
    ("1,234", 1234.0),
    ("1234.5", 1234.5),
    (" 7.00 ", 7.0),
    ("0.05", 0.05),
])
def test_amounts_may_use_commas_for_thousands(written, expected):
    assert only_row("05/01/2025", "SHOP", written, "", "POS")["amount"] == -expected
    assert only_row("05/01/2025", "PAY", "", written, "POS")["amount"] == expected


def test_rows_with_no_amount_are_dropped_without_a_warning():
    df = clean(statement(
        ("05/01/2025", "BLANK", "", "", "POS"),
        ("05/01/2025", "ZERO", "0.00", "", "POS"),
        ("05/01/2025", "BOTH ZERO", "0.00", "0.00", "POS"),
        GOOD_ROW,
    ))

    assert df["description"].tolist() == ["KEEP ME"]
    assert df.attrs["left_out"] == []


# ---------------------------------------------------------------- rows that cannot be read

@pytest.mark.parametrize("bad_row", [
    ("someday", "SHOP", "1.00", "", "POS"),
    ("", "SHOP", "1.00", "", "POS"),
    ("31/02/2025", "SHOP", "1.00", "", "POS"),
    ("2025-02-30", "SHOP", "1.00", "", "POS"),
    ("2025-13-01", "SHOP", "1.00", "", "POS"),
    ("05/01/2025", "SHOP", "abc", "", "POS"),
    ("05/01/2025", "SHOP", "", "abc", "POS"),
    ("05/01/2025", "SHOP", "12,34", "", "POS"),      # not a thousands comma
    ("05/01/2025", "SHOP", "1.00.00", "", "POS"),
])
def test_a_row_that_cannot_be_read_is_left_out_and_reported(bad_row):
    df = clean(statement(GOOD_ROW, bad_row, ("10/01/2025", "ME TOO", "2.00", "", "POS")))

    assert df["description"].tolist() == ["KEEP ME", "ME TOO"]
    assert df["amount"].tolist() == [-1.00, -2.00]
    assert df.attrs["left_out"] == [3]


def test_reported_lines_are_the_lines_of_the_file():
    text = "\n\n" + statement(             # the heading is on line 3
        ("05/01/2025", "A", "1.00", "", "POS"),
        ("bad", "B", "1.00", "", "POS"),   # line 5
        ("", "", "", "", ""),              # an empty row, and then a blank line
    ) + "\n" + "05/01/2025,C,oops,,POS\n" + "05/01/2025,D,1.00,,POS\n"

    df = clean(text)

    assert df.attrs["left_out"] == [5, 8]
    assert df["description"].tolist() == ["A", "D"]


@pytest.mark.parametrize("lines, text", [
    ([4], "line 4"),
    ([4, 9], "lines 4 and 9"),
    ([4, 9, 12], "lines 4, 9 and 12"),
    ([2, 3, 4, 5, 6, 7], "lines 2, 3, 4, 5, 6 and 7"),
    ([2, 3, 4, 5, 6, 7, 8], "lines 2, 3, 4, 5, 6 and 2 more"),
])
def test_lines_are_described_in_words(lines, text):
    assert describe_lines(lines) == text


# ---------------------------------------------------------------- files that are rejected

@pytest.mark.parametrize("text", [
    "Name,Phone\nJulia,123\n",
    "Date,Details,Amount\n05/01/2025,SHOP,1.00\n",
    "just some text",
])
def test_a_file_that_is_not_a_supported_statement_is_rejected(text):
    with pytest.raises(ValueError, match="(?i)support"):
        clean(text)


@pytest.mark.parametrize("rows", [
    [],
    [("", "", "", "", "")],
    [("05/01/2025", "NOTHING MOVED", "", "", "POS"), ("06/01/2025", "ZERO", "0.00", "", "POS")],
])
def test_a_statement_without_transactions_is_rejected(rows):
    with pytest.raises(ValueError, match="(?i)no transactions"):
        clean(statement(*rows))


def test_a_statement_with_only_unreadable_rows_is_rejected_and_says_which_lines():
    with pytest.raises(ValueError, match="(?i)no transactions.*lines 2 and 3"):
        clean(statement(
            ("bad", "A", "1.00", "", "POS"),
            ("05/01/2025", "B", "oops", "", "POS"),
        ))


def test_a_statement_with_a_column_missing_is_rejected():
    heading = [c for c in DBS_HEADING if c != "Deposit Amount"]
    with pytest.raises(ValueError, match="(?i)missing"):
        clean(statement(("05/01/2025", "SHOP", "1.00", "POS"), heading=heading))


@pytest.mark.parametrize("raw", [b"", b"\n \n", b"\x89PNG\r\n\x1a\n\xff\xfe\x00"])
def test_empty_and_binary_files_are_rejected_with_a_value_error(raw):
    with pytest.raises(ValueError):
        transform(extract(io.BytesIO(raw)))


def test_rows_wider_than_the_heading_are_rejected():
    """Reading them anyway would shift every value into the wrong column."""
    with pytest.raises(ValueError, match="(?i)column"):
        clean(statement(("05/01/2025", "SHOP", "1.00", "", "POS", "extra")))
    with pytest.raises(ValueError, match="(?i)column|line 3"):
        clean(statement(GOOD_ROW, ("05/01/2025", "SHOP", "1.00", "", "POS", "extra")))


# ---------------------------------------------------------------- file details

def test_a_statement_can_be_read_from_a_path_an_upload_or_text(tmp_path):
    text = statement(("05/01/2025", "CAFÉ ÉLAN", "4.50", "", "POS"))
    path = tmp_path / "export.csv"
    path.write_text(text, encoding="utf-8")

    for source in (str(path), io.BytesIO(text.encode("utf-8")), io.StringIO(text)):
        df = transform(extract(source))
        assert df[["transaction_date", "amount", "description"]].values.tolist() == [
            ["2025-01-05", -4.50, "CAFÉ ÉLAN"],
        ]


def test_a_file_saved_by_excel_is_read():
    """Excel puts a byte order mark in front of the heading, and uses Windows line ends."""
    raw = b"\xef\xbb\xbf" + statement(GOOD_ROW).replace("\n", "\r\n").encode("utf-8")

    assert transform(extract(io.BytesIO(raw)))["amount"].tolist() == [-1.00]


def test_spaces_and_letter_case_are_tidied():
    row = only_row(" 05/01/2025 ", "  Corner Shop ", " 1.00 ", " ", " pos ")

    assert row["description"] == "CORNER SHOP"
    assert row["transaction_code"] == "POS"
    assert row["amount"] == -1.00


def test_a_missing_code_or_description_does_not_lose_the_transaction():
    df = clean(statement(
        ("05/01/2025", "NO CODE", "1.00", "", ""),
        ("05/01/2025", "", "2.00", "", "POS"),
    ))

    assert df["amount"].tolist() == [-1.00, -2.00]
    assert df["transaction_code"].isna().tolist() == [True, False]
    assert df["merchant_name"].iloc[1] != ""


def test_words_that_look_like_missing_values_are_kept():
    df = clean(statement(
        ("05/01/2025", "NA", "1.00", "", "POS"),
        ("05/01/2025", "NULL", "2.00", "", "POS"),
    ))

    assert df["description"].tolist() == ["NA", "NULL"]


@pytest.mark.parametrize("heading, rows", [
    (("Transaction Date", "Description", "Withdrawals", "Deposits"),
     [("05/01/2025", "SHOP", "1,200.00", ""), ("06/01/2025", "PAY", "", "30.00")]),
    (("Transaction Date", "Transaction Desc", "Withdrawal", "Deposit"),
     [("05/01/2025", "SHOP", "1,200.00", ""), ("06/01/2025", "PAY", "", "30.00")]),
], ids=["OCBC", "UOB"])
def test_ocbc_and_uob_statements_are_read_too(heading, rows):
    df = clean(statement(*rows, heading=heading))

    assert df["transaction_date"].tolist() == ["2025-01-05", "2025-01-06"]
    assert df["description"].tolist() == ["SHOP", "PAY"]
    assert df["amount"].tolist() == [-1200.00, 30.00]
    assert df["transaction_code"].isna().all()


# ---------------------------------------------------------------- merchant names

CARD = "5264-7110-0000-0000"


@pytest.mark.parametrize("description, merchant", [
    # the examples in ABOUT.md
    (f"GRAB* GPC-000000000000 SI SGP 25MAR {CARD}", "GRAB"),
    (f"GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV {CARD}", "YOUTUBE PREMIUM"),
    (f"FP*FOOD PANDA SINGAPORE SGP 22APR {CARD}", "FOOD PANDA"),
    # the sample file
    (f"FAIRPRICE XTRA JURONG SI SGP 02JAN {CARD} 000000", "FAIRPRICE"),
    (f"COMFORT DELGRO TAXI SI SGP 04JAN {CARD} 000000", "COMFORT DELGRO TAXI"),
    (f"WATSONS SINGAPORE SI SGP 08JAN {CARD} 000000", "WATSONS"),
    (f"NETFLIX.COM SI SGP 09JAN {CARD} 000000", "NETFLIX.COM"),
    (f"GOOGLE*YOUTUBEPREMIUM SI SGP 11JAN {CARD} 000000", "YOUTUBE PREMIUM"),
    ("SINGAPORE POWER SERVICES", "SINGAPORE POWER SERVICES"),
    ("ATM CASH WITHDRAWAL", "ATM CASH WITHDRAWAL"),
    # references in other places
    (f"GRAB*A-5XYZ123 SI SGP 25MAR {CARD}", "GRAB"),
    (f"GRAB*FOOD SI SGP 25MAR {CARD}", "GRAB FOOD"),
    ("12345678 HAWKER STALL", "HAWKER STALL"),
    ("KOPITIAM #02-11", "KOPITIAM"),
    # company endings
    ("SHOPEE SINGAPORE PTE LTD", "SHOPEE"),
    ("IKEA SG", "IKEA"),
    # different spellings of one merchant
    ("NTUC FAIRPRICE CO-OP LTD", "FAIRPRICE"),
    ("FAIRPRICE FINEST BUKIT TIMAH", "FAIRPRICE"),
    ("MCDONALDS JURONG", "MCDONALD'S"),
    ("COMFORTDELGRO 1234", "COMFORT DELGRO"),
    ("SP SERVICES LTD", "SINGAPORE POWER"),
    ("AMZNPRIMESG", "AMAZON PRIME"),
    ("APPLE.COM/BILL", "APPLE.COM"),
    ("GRAB CAR 12", "GRAB TRANSPORT"),
    ("GRABFOOD", "GRAB FOOD"),
])
def test_merchant_names_are_cleaned(description, merchant):
    assert only_row("05/01/2025", description, "1.00", "", "")["merchant_name"] == merchant
    # The bank's letter case makes no difference.
    assert only_row("05/01/2025", description.lower(), "1.00", "", "")["merchant_name"] == merchant


def test_the_bank_description_is_kept_beside_the_merchant_name():
    description = f"GRAB* GPC-000000000000 SI SGP 25MAR {CARD}"

    assert only_row("05/01/2025", description, "1.00", "", "")["description"] == description


# ---------------------------------------------------------------- telling transactions apart

def hashes(*rows):
    return clean(statement(*rows))["transaction_hash"].tolist()


def test_transactions_that_differ_in_any_detail_get_different_hashes():
    result = hashes(
        ("05/01/2025", "SHOP", "1.00", "", "POS"),
        ("06/01/2025", "SHOP", "1.00", "", "POS"),
        ("05/01/2025", "OTHER", "1.00", "", "POS"),
        ("05/01/2025", "SHOP", "1.01", "", "POS"),
        ("05/01/2025", "SHOP", "", "1.00", "POS"),
    )

    assert len(set(result)) == 5


def test_identical_purchases_in_one_file_are_separate_transactions():
    coffee = ("05/01/2025", "COFFEE", "1.80", "", "POS")

    assert len(set(hashes(coffee, coffee, coffee))) == 3
    # The first ones are still recognised when a later export holds more of them.
    assert hashes(coffee, coffee, coffee)[:2] == hashes(coffee, coffee)


def test_the_hash_does_not_depend_on_how_the_bank_writes_the_row():
    assert hashes(("05/01/2025", "Shop ", "1,234.50", "", "POS")) == hashes(
        ("2025-01-05", "SHOP", "1234.5", "0.00", ""))
