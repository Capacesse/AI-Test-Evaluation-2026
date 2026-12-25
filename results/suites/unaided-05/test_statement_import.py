"""Reading a bank statement: dates, amounts, unreadable rows and refused files."""

import re

import pytest

from core.transformer import describe_lines
from statements import HEADING, left_out, read, read_file, statement


@pytest.mark.parametrize("written, meant", [
    ("05/01/2025", "2025-01-05"),
    ("5/1/2025", "2025-01-05"),
    ("31/12/2025", "2025-12-31"),
    ("05-01-2025", "2025-01-05"),
    ("05 Jan 2025", "2025-01-05"),
    ("2025-01-05", "2025-01-05"),
    ("2025/01/05", "2025-01-05"),
    ("2025-12-31", "2025-12-31"),
])
def test_dates_are_day_first_or_year_first(written, meant):
    assert read(f"{written},SHOP,1.00,,POS")["transaction_date"].tolist() == [meant]


def test_one_file_may_mix_date_styles():
    rows = read(
        "04/03/2025,A,1.00,,POS", "2025-03-04,B,1.00,,POS",
        "2025/03/04,C,1.00,,POS", "25/03/2025,D,1.00,,POS",
    )
    assert rows["transaction_date"].tolist() == [
        "2025-03-04", "2025-03-04", "2025-03-04", "2025-03-25",
    ]


@pytest.mark.parametrize("withdrawal, deposit, amount", [
    ("45.30", "", -45.30),
    ("", "3500.00", 3500.00),
    ('"1,234.50"', "", -1234.50),
    ("", '"1,234,567.89"', 1234567.89),
    ("45.30", "0.00", -45.30),
    ("0.00", "25", 25.00),
    (" 45.30 ", " ", -45.30),
])
def test_withdrawals_are_negative_and_deposits_positive(withdrawal, deposit, amount):
    rows = read(f"05/01/2025,SHOP,{withdrawal},{deposit},POS")
    assert rows["amount"].tolist() == [pytest.approx(amount)]


def test_rows_with_no_amount_are_dropped_quietly():
    rows = read(
        "05/01/2025,NOTE,,,", "05/01/2025,ZERO,0.00,0.00,POS", ",,,,", "05/01/2025,SHOP,1.00,,POS",
    )
    assert rows["description"].tolist() == ["SHOP"]
    assert left_out(rows) == []


@pytest.mark.parametrize("unreadable", [
    "someday,SHOP,5.00,,POS",
    ",SHOP,5.00,,POS",
    "31/02/2025,SHOP,5.00,,POS",
    "2025-02-30,SHOP,5.00,,POS",
    "2025-13-01,SHOP,5.00,,POS",
    "05/01/2025,SHOP,lots,,POS",
    "05/01/2025,SHOP,,lots,POS",
    '05/01/2025,SHOP,"12,50",,POS',  # Not 1,250
])
def test_unreadable_rows_are_left_out_and_the_rest_kept(unreadable):
    rows = read("04/01/2025,FIRST,1.00,,POS", unreadable, "06/01/2025,LAST,2.00,,POS")
    assert rows["description"].tolist() == ["FIRST", "LAST"]
    assert rows["amount"].tolist() == [-1.0, -2.0]
    assert left_out(rows) == [3]


def test_line_numbers_are_the_ones_an_editor_shows():
    # Excel starts a file with a byte order mark. Blank lines count as lines.
    lines = [
        "", "", HEADING, "", "04/01/2025,FIRST,1.00,,POS", "", "someday,SHOP,1.00,,POS",
        "05/01/2025,LAST,1.00,,POS", "06/01/2025,SHOP,lots,,POS",
    ]
    rows = read_file("\n".join(lines).encode("utf-8-sig"))
    assert rows["description"].tolist() == ["FIRST", "LAST"]
    assert left_out(rows) == [7, 9]


def test_a_few_lines_are_all_named():
    assert re.findall(r"\d+", describe_lines([4])) == ["4"]
    assert re.findall(r"\d+", describe_lines([4, 7, 12])) == ["4", "7", "12"]


def test_many_lines_are_named_in_part_and_counted():
    *named, more = map(int, re.findall(r"\d+", describe_lines(list(range(11, 31)))))
    assert named == list(range(11, 11 + len(named)))
    assert len(named) + more == 20


@pytest.mark.parametrize("content, reason", [
    ("Name,Phone\nAh Seng,91234567\n", "statement|bank|format"),
    (statement(), "transactions"),
    (statement(",,,,", "05/01/2025,ZERO,0.00,,POS"), "transactions"),
    ("", "."),
    (statement("05/01/2025,SHOP,5.00,POS", heading=HEADING.replace("Deposit Amount,", "")), "deposit"),
    (statement("05/01/2025,SHOP,5.00,,POS,extra"), "column"),
], ids=["not a statement", "headings only", "no amounts", "empty", "no deposits", "extra column"])
def test_files_without_a_statement_are_refused_with_a_reason(content, reason):
    with pytest.raises(ValueError, match=f"(?i){reason}"):
        read_file(content.encode())


def test_a_refused_file_names_its_unreadable_lines():
    with pytest.raises(ValueError, match=r"\b2\b.*\b3\b"):
        read("someday,SHOP,5.00,,POS", "05/01/2025,SHOP,lots,,POS")


def test_a_row_without_a_description_is_still_imported():
    rows = read("05/01/2025,,5.00,,POS")
    assert rows["amount"].tolist() == [-5.0]
    assert rows["description"].iloc[0] and rows["merchant_name"].iloc[0]


@pytest.mark.parametrize("heading", [
    "Transaction Date,Description,Withdrawals,Deposits",
    "Transaction Date,Transaction Desc,Withdrawal,Deposit",
], ids=["OCBC", "UOB"])
def test_other_banks(heading):
    rows = read("05/01/2025,SHOP,1.50,", "06/01/2025,REFUND,,20.00", heading=heading)
    assert rows["transaction_date"].tolist() == ["2025-01-05", "2025-01-06"]
    assert rows["amount"].tolist() == [-1.5, 20.0]
    assert rows["merchant_name"].tolist() == ["SHOP", "REFUND"]


CARD = "5264-7110-0000-0000"


@pytest.mark.parametrize("bank_text, merchant", [
    (f"GRAB* GPC-000000000000 SI SGP 25MAR {CARD}", "GRAB"),
    (f"GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV {CARD}", "YOUTUBE PREMIUM"),
    (f"FP*FOOD PANDA SINGAPORE SGP 22APR {CARD}", "FOOD PANDA"),
    # The same clean-up at any other shop
    (f"KOPI CORNER SI SGP 09FEB {CARD}", "KOPI CORNER"),
    (f"KOPI CORNER SGP 28FEB {CARD} 000000", "KOPI CORNER"),
    (f"Kopi Corner SI SGP 09FEB {CARD}", "KOPI CORNER"),
    ("KOPI CORNER SG", "KOPI CORNER"),
    ("KOPI CORNER PTE LTD", "KOPI CORNER"),
    ("1234567 KOPI CORNER", "KOPI CORNER"),
    ("KOPI CORNER #001234", "KOPI CORNER"),
    # Other kinds of Grab references, and Grab's food service
    (f"GRAB* A-5XYZ12AB SI SGP 25MAR {CARD}", "GRAB"),
    (f"GRAB*FOOD SI SGP 25MAR {CARD}", "GRAB FOOD"),
    # Shops that the bank writes in several ways
    (f"FAIRPRICE XTRA JURONG SI SGP 02JAN {CARD}", "FAIRPRICE"),
    (f"NTUC FAIRPRICE BEDOK SI SGP 02JAN {CARD}", "FAIRPRICE"),
    (f"MCDONALDS BUGIS SI SGP 02JAN {CARD}", "MCDONALD'S"),
    (f"COMFORTDELGRO SI SGP 02JAN {CARD}", "COMFORT DELGRO"),
    ("SP SERVICES", "SINGAPORE POWER"),
    (f"APPLE.COM/BILL SI SGP 02JAN {CARD}", "APPLE.COM"),
])
def test_merchant_names(bank_text, merchant):
    assert read(f"05/01/2025,{bank_text},1.00,,POS")["merchant_name"].tolist() == [merchant]
