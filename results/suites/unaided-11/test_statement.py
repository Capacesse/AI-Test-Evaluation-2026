"""Reading and cleaning a bank statement (core/transformer.py)."""

import csv

import pytest

from helpers import HEADING, SAMPLE, read, statement
from core.transformer import describe_lines, extract, transform


def one(**fields) -> dict:
    """Read a statement of one row and return that row."""
    row = {"date": "05/01/2025", "description": "KOPITIAM", "withdrawal": "", "deposit": "", "code": "POS"}
    row.update(fields)
    if not (row["withdrawal"] or row["deposit"]):
        row["withdrawal"] = "10.00"
    [cleaned] = read(statement(tuple(row.values()))).to_dict("records")
    return cleaned


def left_out(text: str) -> list[int]:
    return read(text).attrs["left_out"]


# --- Rows and amounts ---------------------------------------------------------

def test_every_row_of_the_sample_statement_is_read():
    with open(SAMPLE, encoding="utf-8", newline="") as f:
        expected = [
            (r["Transaction Date"], float(r["Deposit Amount"] or 0) - float(r["Withdrawal Amount"] or 0))
            for r in csv.DictReader(f)
        ]
    assert expected

    cleaned = transform(extract(str(SAMPLE)))

    assert list(zip(cleaned["transaction_date"], cleaned["amount"])) == expected
    assert cleaned.attrs["left_out"] == []


def test_withdrawals_are_negative_and_deposits_positive():
    assert one(withdrawal="45.30")["amount"] == -45.30
    assert one(deposit="3500.00")["amount"] == 3500.00


@pytest.mark.parametrize("written, amount", [
    ("1,234.50", 1234.50),
    ("1,234", 1234.00),
    ("12,345,678.90", 12345678.90),
    ("1234.50", 1234.50),
    ("0.05", 0.05),
])
def test_amounts_may_use_commas_for_thousands(written, amount):
    assert one(deposit=written)["amount"] == amount
    assert one(withdrawal=written)["amount"] == -amount


def test_rows_with_no_amount_are_dropped_without_a_complaint():
    cleaned = read(statement(
        ("05/01/2025", "BLANK", "", "", "POS"),
        ("05/01/2025", "ZERO", "0.00", "0.00", "POS"),
        ("05/01/2025", "KEPT", "3.00", "", "POS"),
    ))
    assert cleaned["description"].tolist() == ["KEPT"]
    assert cleaned.attrs["left_out"] == []


def test_equal_rows_in_one_file_are_separate_transactions():
    coffee = ("05/01/2025", "KOPITIAM", "1.80", "", "POS")
    cleaned = read(statement(coffee, coffee, coffee))
    assert len(cleaned) == 3
    assert cleaned["transaction_hash"].is_unique


def test_transactions_differ_if_date_amount_or_description_differs():
    cleaned = read(statement(
        ("05/01/2025", "KOPITIAM", "1.80", "", "POS"),
        ("06/01/2025", "KOPITIAM", "1.80", "", "POS"),
        ("05/01/2025", "KOPITIAM", "1.90", "", "POS"),
        ("05/01/2025", "KOPITIAM", "", "1.80", "POS"),
        ("05/01/2025", "TOAST BOX", "1.80", "", "POS"),
    ))
    assert cleaned["transaction_hash"].is_unique


def test_transaction_hashes_stay_the_same_between_versions():
    # Hashes are stored in the owner's database. If the recipe changes, importing
    # an old statement again adds every transaction a second time.
    coffee = ("05/01/2025", "kopitiam", "1,001.80", "", "POS")
    cleaned = read(statement(coffee, coffee))
    assert cleaned["transaction_hash"].tolist() == ["6c717ebd057565ff", "0b878baac0b09df6"]


# --- Dates --------------------------------------------------------------------

@pytest.mark.parametrize("written, date", [
    ("05/01/2025", "2025-01-05"),
    ("12/05/2025", "2025-05-12"),
    ("31/12/2024", "2024-12-31"),
    ("2025-01-05", "2025-01-05"),
    ("2025-12-05", "2025-12-05"),
    ("2025/01/05", "2025-01-05"),
    ("2025/12/05", "2025-12-05"),
])
def test_dates_are_day_first_or_year_first(written, date):
    row = one(date=written)
    assert row["transaction_date"] == date
    assert row["year_month"] == date[:7]


def test_one_file_may_mix_date_styles():
    cleaned = read(statement(
        ("2025-02-03", "A", "1", "", "POS"),
        ("04/02/2025", "B", "1", "", "POS"),
        ("28/02/2025", "C", "1", "", "POS"),
        ("2025/02/05", "D", "1", "", "POS"),
    ))
    assert cleaned["transaction_date"].tolist() == [
        "2025-02-03", "2025-02-04", "2025-02-28", "2025-02-05",
    ]


# --- Rows that cannot be read -------------------------------------------------

@pytest.mark.parametrize("bad", [
    ("not a date", "X", "1.00", "", "POS"),
    ("", "X", "1.00", "", "POS"),
    ("31/02/2025", "X", "1.00", "", "POS"),
    ("2025-13-01", "X", "1.00", "", "POS"),
    ("05/01/2025", "X", "abc", "", "POS"),
    ("05/01/2025", "X", "", "abc", "POS"),
    ("05/01/2025", "X", "12,34", "", "POS"),
], ids=lambda row: "|".join(row))
def test_an_unreadable_row_is_left_out_and_the_rest_kept(bad):
    cleaned = read(statement(
        ("04/01/2025", "BEFORE", "1.00", "", "POS"),
        bad,
        ("06/01/2025", "AFTER", "2.00", "", "POS"),
    ))
    assert cleaned["description"].tolist() == ["BEFORE", "AFTER"]
    assert cleaned.attrs["left_out"] == [3]


def test_line_numbers_match_the_file():
    good = ("05/01/2025", "X", "1.00", "", "POS")
    bad = ("??", "X", "1.00", "", "POS")

    # Line 1 is the heading.
    assert left_out(statement(bad, good, bad)) == [2, 4]
    # Blank lines count, in the middle and at the top.
    assert left_out(statement(good, (), (), bad)) == [5]
    assert left_out("\n\n" + statement(bad, good)) == [4]
    # Rows dropped for having no amount count too.
    assert left_out(statement(("05/01/2025", "X", "", "", ""), good, bad)) == [4]
    assert left_out(statement(good, bad).replace("\n", "\r\n")) == [3]


@pytest.mark.parametrize("lines, words", [
    ([4], "line 4"),
    ([4, 9], "lines 4 and 9"),
    ([4, 9, 11], "lines 4, 9 and 11"),
    ([2, 3, 4, 5, 6, 7], "lines 2, 3, 4, 5, 6 and 7"),
    ([2, 3, 4, 5, 6, 7, 8], "lines 2, 3, 4, 5, 6 and 2 more"),
])
def test_lines_are_described_in_words(lines, words):
    assert describe_lines(lines) == words


# --- Files that are rejected --------------------------------------------------

@pytest.mark.parametrize("text, reason", [
    ("Name,Score\nAnn,3\n", "Unsupported"),
    ("hello", "Unsupported"),
    (statement(), "no transactions"),
    (statement(("05/01/2025", "X", "", "", "POS")), "no transactions"),
    (statement(("??", "X", "1", "", "POS"), ("??", "Y", "1", "", "POS")), "lines 2 and 3"),
    (",".join(h for h in HEADING if h != "Description") + "\n05/01/2025,1.00,,POS\n", "(?i)description"),
    (statement() + "05/01/2025,X,1.00,,POS,extra\n", "columns"),
])
def test_a_file_that_is_no_use_is_rejected_with_the_reason(text, reason):
    with pytest.raises(ValueError, match=reason):
        read(text)


@pytest.mark.parametrize("content", [b"", b"\n\n", b"PK\x03\x04\xff\xfe\x00"])
def test_an_empty_or_binary_file_is_rejected(tmp_path, content):
    path = tmp_path / "statement.csv"
    path.write_bytes(content)
    with pytest.raises(ValueError):
        transform(extract(str(path)))


# --- Kinds of file ------------------------------------------------------------

def test_a_file_saved_by_excel_is_read(tmp_path):
    # Excel adds a byte order mark and Windows line ends.
    path = tmp_path / "statement.csv"
    text = statement(("05/01/2025", "CAFÉ", "1,234.50", "", "POS"))
    path.write_bytes(text.replace("\n", "\r\n").encode("utf-8-sig"))
    [row] = transform(extract(str(path))).to_dict("records")
    assert (row["transaction_date"], row["amount"], row["description"]) == ("2025-01-05", -1234.50, "CAFÉ")


@pytest.mark.parametrize("text", [
    "Transaction Date,Value Date,Description,Withdrawals,Deposits\n"
    "05/01/2025,05/01/2025,KOPITIAM,1.80,\n"
    "06/01/2025,06/01/2025,REFUND,,2.50\n",
    "Transaction Date,Transaction Desc,Withdrawal,Deposit,Balance\n"
    "05/01/2025,KOPITIAM,1.80,,10\n"
    "06/01/2025,REFUND,,2.50,12.50\n",
], ids=["OCBC", "UOB"])
def test_ocbc_and_uob_statements_are_read(text):
    cleaned = read(text)
    assert cleaned["transaction_date"].tolist() == ["2025-01-05", "2025-01-06"]
    assert cleaned["description"].tolist() == ["KOPITIAM", "REFUND"]
    assert cleaned["amount"].tolist() == [-1.80, 2.50]
    assert cleaned["transaction_code"].isna().all()


def test_text_is_tidied():
    row = one(description="  kopitiam  ", code=" pos ")
    assert row["description"] == "KOPITIAM"
    assert row["transaction_code"] == "POS"
    assert one(description="")["merchant_name"] == "UNKNOWN PAYEE"


# --- Merchant names -----------------------------------------------------------

@pytest.mark.parametrize("description, merchant", [
    # From ABOUT.md.
    ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
    ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
    ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
    # Card, date and reference numbers.
    ("WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000 000000", "WATSONS"),
    ("GRAB* A-7XK2P9QRST SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
    ("1234567 KOPITIAM", "KOPITIAM"),
    ("KOPITIAM #01-23", "KOPITIAM"),
    ("SUSHI*A1B2C3", "SUSHI"),
    # Company endings and spare spaces.
    ("STARBUCKS PTE LTD", "STARBUCKS"),
    ("TOAST   BOX", "TOAST BOX"),
    ("IKEA SG", "IKEA"),
    # Several spellings of one merchant.
    ("GRAB*FOOD SI SGP 25MAR 5264-7110-0000-0000", "GRAB FOOD"),
    ("GRABFOOD", "GRAB FOOD"),
    ("GRAB RIDE", "GRAB TRANSPORT"),
    ("NTUC FAIRPRICE CO-OP", "FAIRPRICE"),
    ("FAIRPRICE XTRA JURONG SI SGP 02JAN 5264-7110-0000-0000", "FAIRPRICE"),
    ("MCDONALDS JURONG", "MCDONALD'S"),
    ("APPLE.COM/BILL", "APPLE.COM"),
    ("SP SERVICES", "SINGAPORE POWER"),
    # Lower case.
    ("grab* gpc-000000000000 si sgp 25mar 5264-7110-0000-0000", "GRAB"),
    # Nothing to clean.
    ("JOHN TAN", "JOHN TAN"),
])
def test_merchant_names_are_cleaned(description, merchant):
    assert one(description=description)["merchant_name"] == merchant


def test_the_full_description_is_kept_beside_the_merchant():
    text = "GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000"
    assert one(description=text)["description"] == text
