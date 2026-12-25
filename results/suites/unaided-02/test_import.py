"""Reading and cleaning a bank statement (core/transformer.py)."""

import re

import pytest

from core.transformer import describe_lines, extract, transform
from support import DBS_COLUMNS, SAMPLE_CSV, lines_left_out, read, statement

GOOD = ("05/01/2025", "KFC BUGIS", "12.50", "", "POS")
ALSO_GOOD = ("06/01/2025", "UNIQLO ORCHARD", "30.00", "", "POS")


# Amounts

def test_withdrawals_become_negative_and_deposits_positive():
    df = read(statement(
        ("05/01/2025", "KFC BUGIS", "12.50", "", "POS"),
        ("06/01/2025", "SALARY CREDIT", "", "3500.00", "IBG"),
    ))
    assert df["amount"].tolist() == [-12.50, 3500.00]


@pytest.mark.parametrize("written, value", [
    ("1,234.50", 1234.50),
    ("1,234", 1234.00),
    ("12,345,678.90", 12345678.90),
    ("1234.50", 1234.50),
    (" 7.10 ", 7.10),
])
def test_amounts_may_use_commas_for_thousands(written, value):
    df = read(statement(
        ("05/01/2025", "RENT", written, "", "POS"),
        ("06/01/2025", "BONUS", "", written, "POS"),
    ))
    assert df["amount"].tolist() == [-value, value]


@pytest.mark.parametrize("withdrawal, deposit", [("", ""), ("0.00", ""), ("0", "0.00")])
def test_rows_with_no_amount_are_dropped_without_a_warning(withdrawal, deposit):
    df = read(statement(GOOD, ("06/01/2025", "BALANCE", withdrawal, deposit, ""), ALSO_GOOD))
    assert df["description"].tolist() == ["KFC BUGIS", "UNIQLO ORCHARD"]
    assert lines_left_out(df) == []


# Dates

@pytest.mark.parametrize("written, expected", [
    ("05/01/2025", "2025-01-05"),
    ("5/1/2025", "2025-01-05"),
    ("25/01/2025", "2025-01-25"),
    ("2025-01-05", "2025-01-05"),
    ("2025/01/05", "2025-01-05"),
    ("2025-12-31", "2025-12-31"),
])
def test_dates_are_day_first_or_year_first(written, expected):
    df = read(statement((written, "KFC BUGIS", "12.50", "", "POS")))
    assert df["transaction_date"].tolist() == [expected]
    assert df["year_month"].tolist() == [expected[:7]]


def test_one_file_can_mix_date_styles():
    df = read(statement(
        ("05/01/2025", "A", "1", "", ""),
        ("2025-02-03", "B", "1", "", ""),
        ("2025/03/04", "C", "1", "", ""),
        ("28/04/2025", "D", "1", "", ""),
    ))
    assert df["transaction_date"].tolist() == [
        "2025-01-05", "2025-02-03", "2025-03-04", "2025-04-28",
    ]


# Rows that cannot be read

@pytest.mark.parametrize("date, withdrawal, deposit", [
    ("31/02/2025", "10.00", ""),
    ("2025-02-30", "10.00", ""),
    ("2025-13-01", "10.00", ""),
    ("pending", "10.00", ""),
    ("", "10.00", ""),
    ("05/01/2025", "ten", ""),
    ("05/01/2025", "", "12.3.4"),
    ("05/01/2025", "12,50", ""),  # must not turn into 1250
])
def test_an_unreadable_row_is_left_out_and_the_others_are_kept(date, withdrawal, deposit):
    df = read(statement(GOOD, (date, "BROKEN ROW", withdrawal, deposit, "POS"), ALSO_GOOD))
    assert df["description"].tolist() == ["KFC BUGIS", "UNIQLO ORCHARD"]
    assert df["amount"].tolist() == [-12.50, -30.00]
    assert lines_left_out(df) == [3]


def test_reported_lines_match_the_lines_of_the_file():
    """Blank lines still count, or the user is sent to the wrong row."""
    lines = [
        "",                                # 1
        ",".join(DBS_COLUMNS),             # 2
        "05/01/2025,KFC BUGIS,12.50,,POS", # 3
        "",                                # 4
        "pending,KFC BUGIS,12.50,,POS",    # 5
        "06/01/2025,BALANCE,,,",           # 6, no amount: dropped, not unreadable
        "07/01/2025,KFC BUGIS,oops,,POS",  # 7
        "08/01/2025,KFC BUGIS,8.00,,POS",  # 8
    ]
    df = read("\n".join(lines).encode())
    assert df["transaction_date"].tolist() == ["2025-01-05", "2025-01-08"]
    assert lines_left_out(df) == [5, 7]


@pytest.mark.parametrize("lines", [[3], [3, 5], [3, 5, 9]])
def test_every_line_is_named_when_there_are_few(lines):
    assert [int(n) for n in re.findall(r"\d+", describe_lines(lines))] == lines


def test_a_long_list_of_lines_is_shortened_but_the_total_still_adds_up():
    lines = list(range(11, 51))
    *named, more = [int(n) for n in re.findall(r"\d+", describe_lines(lines))]
    assert named == lines[:len(named)]
    assert len(named) + more == len(lines)
    assert len(named) < 10


# Files that are rejected

@pytest.mark.parametrize("data", [
    b"Name,Score\nAnn,3\n",
    b"just some notes\n",
    b"",
    b"\x89PNG\r\n\x1a\n\x00\xff\xfe",
    statement(("05/01/2025", "KFC BUGIS", "12.50", "POS"),
              columns=("Transaction Date", "Description", "Withdrawal Amount", "Transaction Code")),
], ids=["other table", "text", "empty", "picture", "deposit column missing"])
def test_a_file_that_is_not_a_statement_is_rejected(data):
    with pytest.raises(ValueError) as error:
        read(data)
    assert str(error.value).strip()


def test_the_unsupported_file_message_says_what_is_supported():
    with pytest.raises(ValueError, match="DBS"):
        read(b"Name,Score\nAnn,3\n")


@pytest.mark.parametrize("rows", [
    [],
    [("05/01/2025", "BALANCE", "", "", "")],
    [("05/01/2025", "BALANCE", "0.00", "0.00", "")],
], ids=["heading only", "blank amounts", "zero amounts"])
def test_a_statement_without_transactions_is_rejected(rows):
    with pytest.raises(ValueError, match="(?i)no transactions"):
        read(statement(*rows))


def test_a_statement_with_only_unreadable_rows_is_rejected_and_names_the_lines():
    with pytest.raises(ValueError, match="(?i)no transactions.*2 and 3"):
        read(statement(("pending", "KFC", "1", "", ""), ("05/01/2025", "KFC", "x", "", "")))


def test_rows_wider_than_the_heading_are_rejected():
    """Otherwise every value would slide into the wrong column."""
    data = ",".join(DBS_COLUMNS) + "\n05/01/2025,KFC BUGIS,12.50,,POS,extra\n"
    with pytest.raises(ValueError, match="(?i)column"):
        read(data.encode())


# File details

def test_columns_are_found_by_name():
    df = read(statement(
        ("POS", "3.00", "", "KFC BUGIS", "ref 1", "05/01/2025"),
        columns=("Transaction Code", "Deposit Amount", "Withdrawal Amount",
                 "Description", "Reference", "Transaction Date"),
    ))
    row = df.iloc[0]
    assert (row["transaction_date"], row["amount"], row["description"], row["transaction_code"]) == (
        "2025-01-05", 3.00, "KFC BUGIS", "POS",
    )


def test_files_saved_by_excel_can_be_read():
    data = b"\xef\xbb\xbf" + statement(GOOD, ("x", "BAD", "1", "", ""), ALSO_GOOD).replace(b"\n", b"\r\n")
    df = read(data)
    assert df["amount"].tolist() == [-12.50, -30.00]
    assert lines_left_out(df) == [3]


def test_spaces_around_the_cells_are_ignored():
    df = read(statement(
        (" 05/01/2025 ", " KFC BUGIS ", " 1,234.50 ", " ", " POS "),
        ("06/01/2025", "BALANCE", " ", " ", " "),
        (" ", " ", " ", " ", " "),
    ))
    assert df[["transaction_date", "description", "amount", "transaction_code"]].values.tolist() == [
        ["2025-01-05", "KFC BUGIS", -1234.5, "POS"],
    ]
    assert lines_left_out(df) == []


def test_a_description_may_contain_a_comma():
    df = read(statement(("05/01/2025", "KOPITIAM, BUGIS", "4.00", "", "POS")))
    assert df["description"].tolist() == ["KOPITIAM, BUGIS"]


def test_a_row_without_a_description_is_still_imported():
    df = read(statement(("05/01/2025", "", "4.00", "", "POS")))
    assert df["amount"].tolist() == [-4.00]
    assert df["merchant_name"].iloc[0].strip()


def test_a_statement_can_be_read_from_a_path():
    assert not transform(extract(str(SAMPLE_CSV))).empty


@pytest.mark.parametrize("columns", [
    ("Transaction Date", "Description", "Withdrawals", "Deposits"),
    ("Transaction Date", "Transaction Desc", "Withdrawal", "Deposit"),
], ids=["OCBC", "UOB"])
def test_ocbc_and_uob_statements_are_read_too(columns):
    df = read(statement(
        ("05/01/2025", "KFC BUGIS", "1,012.50", ""),
        ("06/01/2025", "REFUND", "", "3.00"),
        columns=columns,
    ))
    assert df["transaction_date"].tolist() == ["2025-01-05", "2025-01-06"]
    assert df["amount"].tolist() == [-1012.50, 3.00]
    assert df["merchant_name"].tolist() == ["KFC BUGIS", "REFUND"]


# Merchant names

def merchant(description):
    return read(statement(("05/01/2025", description, "1.00", "", "")))["merchant_name"].iloc[0]


@pytest.mark.parametrize("description, expected", [
    # The three examples in ABOUT.md
    ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
    ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
    ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
    # Other shapes seen in exports
    ("GRAB* A-7F3KX9 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
    ("GRAB*FOOD SI SGP 25MAR 5264-7110-0000-0000", "GRAB FOOD"),
    ("WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000 000000", "WATSONS"),
    ("SHOPEE*8837261", "SHOPEE"),
    ("5264711000000000 KOPITIAM", "KOPITIAM"),
    ("ABC TRADING PTE LTD", "ABC TRADING"),
    ("bengawan solo", "BENGAWAN SOLO"),
])
def test_card_and_reference_numbers_are_removed(description, expected):
    assert merchant(description) == expected


@pytest.mark.parametrize("descriptions", [
    ("GRAB* GPC-000000000001 SI SGP 25MAR 5264-7110-0000-0000",
     "GRAB* GPC-000000000002 SI SGP 26APR 4111-1111-1111-1111"),
    ("NTUC FAIRPRICE BEDOK SI SGP 25MAR 5264-7110-0000-0000",
     "FAIRPRICE XTRA JURONG SI SGP 02JAN 5264-7110-0000-0000",
     "FAIRPRICE FINEST BUGIS SI SGP 03JAN 5264-7110-0000-0000"),
    ("COMFORTDELGRO SGP 02FEB 5264-7110-0000-0000", "CDG TAXI SGP 03FEB 5264-7110-0000-0000"),
    ("MCDONALDS JURONG SGP 02FEB 5264-7110-0000-0000", "MCDONALD S BUGIS SGP 03FEB 5264-7110-0000-0000"),
], ids=["grab", "fairprice", "comfort", "mcdonalds"])
def test_one_merchant_written_several_ways_gets_one_name(descriptions):
    assert len({merchant(d) for d in descriptions}) == 1


def test_the_bank_description_itself_is_kept():
    text = "GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000"
    assert read(statement(("05/01/2025", text, "1.00", "", "")))["description"].tolist() == [text]


# Telling transactions apart

def hashes(*rows):
    return read(statement(*rows))["transaction_hash"].tolist()


def test_reading_a_file_twice_gives_the_same_identities():
    assert hashes(GOOD, ALSO_GOOD, GOOD) == hashes(GOOD, ALSO_GOOD, GOOD)


def test_identical_rows_in_one_file_are_separate_transactions():
    """Two equal coffees on one day are two purchases."""
    assert len(set(hashes(GOOD, GOOD, GOOD))) == 3


@pytest.mark.parametrize("other", [
    ("06/01/2025", "KFC BUGIS", "12.50", "", "POS"),
    ("05/01/2025", "KFC JURONG", "12.50", "", "POS"),
    ("05/01/2025", "KFC BUGIS", "12.51", "", "POS"),
    ("05/01/2025", "KFC BUGIS", "", "12.50", "POS"),
], ids=["date", "description", "amount", "direction"])
def test_a_transaction_that_differs_in_one_detail_is_a_different_one(other):
    assert hashes(GOOD) != hashes(other)


def test_the_same_transaction_written_differently_is_still_the_same():
    assert hashes(("05/01/2025", "KFC BUGIS", "1,234.50", "", "POS")) == hashes(
        ("2025-01-05", "KFC BUGIS", "1234.5", "", "POS")
    )
