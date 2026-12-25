"""
Test plan 1: importing a statement (the data code).

Known gap, so not asserted here: the date reader is more forgiving than
ABOUT.md. It also accepts month-first dates (05/13/2025) and words like "today".
"""

import hashlib
import re
import sqlite3

import pytest

from core.transformer import describe_lines, extract, transform
from helpers import (
    HEADING, SAMPLE_CSV, clean, everything_in, import_statement, new_database, query, statement, stored,
)

SHOP = ("05/01/2025", "KOPI SHOP", "3.20", "", "POS")


@pytest.fixture
def db(tmp_path):
    return new_database(tmp_path / "test.db")


def one_row(date="05/01/2025", withdrawal="", deposit="", description="KOPI SHOP", code="POS"):
    return clean(statement((date, description, withdrawal, deposit, code))).iloc[0]


def rejected(content) -> str:
    """The reason given for refusing a whole file."""
    with pytest.raises(ValueError) as error:
        clean(content)
    return str(error.value)


# What gets stored

def test_purchase_salary_and_transfer_are_each_stored_once(db):
    added, skipped = import_statement(db, statement(
        ("05/01/2025", "FAIRPRICE XTRA JURONG", "45.30", "", "POS"),
        ("07/01/2025", "SALARY CREDIT JAN 2025", "", "3500.00", "IBG"),
        ("09/01/2025", "TOP-UP TO PAYLAH! : 91234567", "50.00", "", "ITR"),
    ))

    assert (added, skipped) == (3, 0)
    assert stored(db) == [
        ("2025-01-05", -45.30, "FAIRPRICE XTRA JURONG"),
        ("2025-01-07", 3500.00, "SALARY CREDIT JAN 2025"),
        ("2025-01-09", -50.00, "TOP-UP TO PAYLAH! : 91234567"),
    ]
    assert query(db, "SELECT transaction_code FROM Transactions ORDER BY transaction_date") == [
        ("POS",), ("IBG",), ("ITR",)]


def test_importing_the_same_file_again_adds_nothing(db):
    content = SAMPLE_CSV.read_bytes()
    assert import_statement(db, content) == (13, 0)
    before = everything_in(db)

    assert import_statement(db, content) == (0, 13)
    assert everything_in(db) == before


def test_overlapping_file_adds_only_the_new_rows(db):
    first = ("30/01/2025", "KOPI SHOP", "3.20", "", "POS")
    shared = ("31/01/2025", "BOOK SHOP", "18.00", "", "POS")
    new = ("01/02/2025", "TOY SHOP", "25.00", "", "POS")
    import_statement(db, statement(first, shared))

    assert import_statement(db, statement(shared, new)) == (1, 1)
    assert stored(db) == [
        ("2025-01-30", -3.20, "KOPI SHOP"),
        ("2025-01-31", -18.00, "BOOK SHOP"),
        ("2025-02-01", -25.00, "TOY SHOP"),
    ]


def test_same_file_in_another_date_style_adds_nothing(db):
    import_statement(db, statement(("05/01/2025", "KOPI SHOP", "1234.50", "", "POS")))
    again = statement(("2025-01-05", "kopi shop ", "1,234.50", "", "POS"))
    assert import_statement(db, again) == (0, 1)


def test_look_alike_rows_are_all_kept(db):
    """Two coffees at the same price on one day are two transactions."""
    assert import_statement(db, statement(SHOP, SHOP)) == (2, 0)
    assert stored(db) == [("2025-01-05", -3.20, "KOPI SHOP")] * 2

    assert import_statement(db, statement(SHOP, SHOP)) == (0, 2)
    assert import_statement(db, statement(SHOP)) == (0, 1)
    assert import_statement(db, statement(SHOP, SHOP, SHOP)) == (1, 2)
    assert len(stored(db)) == 3


@pytest.mark.parametrize("other", [
    ("06/01/2025", "KOPI SHOP", "3.20", "", "POS"),
    ("05/01/2025", "KOPI SHOP", "3.21", "", "POS"),
    ("05/01/2025", "KOPI SHOP", "", "3.20", "POS"),
    ("05/01/2025", "KOPI SHOP 2", "3.20", "", "POS"),
], ids=["another day", "a cent more", "a refund", "another description"])
def test_rows_that_differ_in_one_detail_are_both_kept(db, other):
    import_statement(db, statement(SHOP))
    assert import_statement(db, statement(other)) == (1, 0)
    assert len(stored(db)) == 2


def test_rows_saved_by_earlier_versions_are_still_recognised(db):
    """
    Duplicates are found by a stored fingerprint. If its recipe changes, every
    statement already imported would be added a second time.
    """
    import_statement(db, statement(("01/01/2025", "TOY SHOP", "1.00", "", "POS")))
    for text in ("2025-01-05|-3.20|KOPI SHOP", "2025-01-05|-3.20|KOPI SHOP|1"):
        fingerprint = hashlib.sha256(text.encode()).hexdigest()[:16]
        conn = sqlite3.connect(db)
        conn.execute(
            "INSERT INTO Transactions (transaction_date, amount, description, merchant_id, "
            "transaction_hash) VALUES ('2025-01-05', -3.2, 'KOPI SHOP', 1, ?)", (fingerprint,))
        conn.commit()
        conn.close()

    assert import_statement(db, statement(SHOP, SHOP)) == (0, 2)


# Amounts

AMOUNTS = [
    ("45.30", 45.30), ("0.05", 0.05), ("7", 7.00), ("1000000.99", 1000000.99),
    ("1,234.50", 1234.50), ("12,345", 12345.00), ("1,234,567.89", 1234567.89), (" 12.00 ", 12.00),
]


@pytest.mark.parametrize("text, value", AMOUNTS)
def test_withdrawals_are_negative(text, value):
    assert one_row(withdrawal=text)["amount"] == pytest.approx(-value, abs=0.001)


@pytest.mark.parametrize("text, value", AMOUNTS)
def test_deposits_are_positive(text, value):
    assert one_row(deposit=text)["amount"] == pytest.approx(value, abs=0.001)


@pytest.mark.parametrize("withdrawal, deposit", [("", ""), ("0", ""), ("", "0.00"), ("0.00", "0.00"), (" ", "")])
def test_rows_with_no_amount_are_dropped_without_a_warning(withdrawal, deposit):
    cleaned = clean(statement(SHOP, ("06/01/2025", "CARD CHECK", withdrawal, deposit, "POS")))
    assert cleaned["description"].tolist() == ["KOPI SHOP"]
    assert cleaned.attrs["left_out"] == []


# Dates

@pytest.mark.parametrize("text, expected", [
    ("01/01/2025", "2025-01-01"),
    ("31/01/2025", "2025-01-31"),
    ("28/02/2025", "2025-02-28"),
    ("29/02/2024", "2024-02-29"),
    ("30/04/2025", "2025-04-30"),
    ("31/12/2025", "2025-12-31"),
    ("13/02/2025", "2025-02-13"),   # day above 12: only one reading
    ("12/02/2025", "2025-02-12"),   # day of 12 or less: must not become December
    ("03/04/2025", "2025-04-03"),
    ("5/1/2025", "2025-01-05"),
    ("2025-01-05", "2025-01-05"),
    ("2025-02-03", "2025-02-03"),   # year first: must not become 2 March
    ("2025-12-01", "2025-12-01"),
    ("2025-01-31", "2025-01-31"),
    ("2024-02-29", "2024-02-29"),
    ("2025/01/05", "2025-01-05"),
    ("2025/02/03", "2025-02-03"),
    ("2025/11/30", "2025-11-30"),
])
def test_dates_are_day_first_or_year_first(text, expected):
    row = one_row(date=text, withdrawal="1.00")
    assert row["transaction_date"] == expected
    assert row["year_month"] == expected[:7]


def test_date_styles_can_be_mixed_in_one_file():
    cleaned = clean(statement(
        ("03/04/2025", "A SHOP", "1.00", "", "POS"),
        ("2025-04-05", "B SHOP", "1.00", "", "POS"),
        ("2025/04/06", "C SHOP", "1.00", "", "POS"),
        ("25/04/2025", "D SHOP", "1.00", "", "POS"),
    ))
    assert cleaned["transaction_date"].tolist() == ["2025-04-03", "2025-04-05", "2025-04-06", "2025-04-25"]


# Rows that cannot be read

@pytest.mark.parametrize("date", [
    "not a date", "", "31/02/2025", "29/02/2025", "32/01/2025", "2025-02-30", "2025-13-01", "2025/02/29",
])
def test_row_with_an_unreadable_date_is_left_out(date):
    cleaned = clean(statement(SHOP, (date, "BAD DATE", "1.00", "", "POS"), SHOP))
    assert cleaned["description"].tolist() == ["KOPI SHOP", "KOPI SHOP"]
    assert cleaned.attrs["left_out"] == [3]


@pytest.mark.parametrize("amount", ["abc", "12.3.4", "12,34", "1,2345.00", "$5.00", "5.00 CR"])
@pytest.mark.parametrize("side", ["withdrawal", "deposit"])
def test_row_with_an_unreadable_amount_is_left_out(amount, side):
    money = (amount, "") if side == "withdrawal" else ("", amount)
    cleaned = clean(statement(SHOP, ("06/01/2025", "BAD AMOUNT", *money, "POS"), SHOP))
    assert cleaned["description"].tolist() == ["KOPI SHOP", "KOPI SHOP"]
    assert cleaned.attrs["left_out"] == [3]


def test_unreadable_lines_are_numbered_as_in_the_file():
    """The heading is line 1, and blank lines count."""
    content = (
        ",".join(HEADING) + "\n"
        "05/01/2025,KOPI SHOP,3.20,,POS\n"   # 2
        "bad,KOPI SHOP,3.20,,POS\n"          # 3
        "\n"                                 # 4
        "05/01/2025,TOY SHOP,oops,,POS\n"    # 5
        "05/01/2025,BOOK SHOP,3.20,,POS\n"   # 6
        "05/01/2025,,,,\n"                   # 7: no amount, not an error
        "bad,KOPI SHOP,oops,,POS\n"          # 8
    )
    cleaned = clean(content.encode())
    assert cleaned["description"].tolist() == ["KOPI SHOP", "BOOK SHOP"]
    assert cleaned.attrs["left_out"] == [3, 5, 8]

    shifted = clean(("\n\n" + content).encode())
    assert shifted.attrs["left_out"] == [5, 7, 10]


@pytest.mark.parametrize("lines, numbers", [
    ([3], [3]),
    ([3, 5], [3, 5]),
    ([3, 5, 8], [3, 5, 8]),
    ([2, 3, 4, 5, 6, 7], [2, 3, 4, 5, 6, 7]),
    ([2, 3, 4, 5, 6, 7, 8], [2, 3, 4, 5, 6, 2]),               # five lines, "and 2 more"
    (list(range(2, 102)), [2, 3, 4, 5, 6, 95]),
])
def test_line_numbers_are_listed_for_the_user(lines, numbers):
    assert [int(n) for n in re.findall(r"\d+", describe_lines(lines))] == numbers


def test_fixing_a_row_and_importing_again_adds_only_that_row(db):
    good = ("06/01/2025", "BOOK SHOP", "18.00", "", "POS")
    assert import_statement(db, statement(SHOP, ("99/01/2025", "TOY SHOP", "25.00", "", "POS"), good)) == (2, 0)
    assert import_statement(db, statement(SHOP, ("09/01/2025", "TOY SHOP", "25.00", "", "POS"), good)) == (1, 2)


# Whole files that are refused, and unusual files that are fine

def test_columns_can_be_in_any_order():
    shuffled = statement(
        ("POS", "", "3.20", "KOPI SHOP", "05/01/2025"),
        ("IBG", "3500.00", "", "SALARY", "07/01/2025"),
        heading=["Transaction Code", "Deposit Amount", "Withdrawal Amount", "Description", "Transaction Date"],
    )
    cleaned = clean(shuffled)
    assert cleaned[["transaction_date", "amount", "description", "transaction_code"]].values.tolist() == [
        ["2025-01-05", -3.20, "KOPI SHOP", "POS"], ["2025-01-07", 3500.00, "SALARY", "IBG"]]


@pytest.mark.parametrize("missing", HEADING)
def test_file_with_a_missing_column_is_refused(missing):
    keep = [i for i, name in enumerate(HEADING) if name != missing]
    reason = rejected(statement([SHOP[i] for i in keep], heading=[HEADING[i] for i in keep]))
    assert re.search(r"(?i)missing|unsupported", reason)


@pytest.mark.parametrize("content", [
    b"",
    b"\n\n  \n",
    b"Name,Age\nAlice,30\n",
    b"Dear customer, thank you for banking with us.\n",
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe",
], ids=["empty", "blank lines", "another table", "a letter", "a picture"])
def test_file_that_is_not_a_statement_is_refused(content):
    assert rejected(content).strip()


def test_file_with_headings_only_is_refused():
    assert "no transactions" in rejected(statement()).lower()


def test_file_with_only_empty_amounts_is_refused():
    assert "no transactions" in rejected(statement(("05/01/2025", "KOPI SHOP", "0.00", "", "POS"))).lower()


def test_file_with_only_unreadable_rows_is_refused_and_names_the_lines():
    reason = rejected(statement(("bad", "KOPI SHOP", "1.00", "", "POS"), ("05/01/2025", "TOY SHOP", "x", "", "POS")))
    assert "no transactions" in reason.lower()
    assert re.findall(r"\d+", reason) == ["2", "3"]


def test_rows_longer_than_the_heading_are_refused():
    """Otherwise every value would silently move one column along."""
    line = "05/01/2025,KOPI SHOP,3.20,,POS,\n"
    assert rejected((",".join(HEADING) + "\n" + line).encode()).strip()


@pytest.mark.parametrize("change", [
    lambda b: b"\xef\xbb\xbf" + b,
    lambda b: b.replace(b"\n", b"\r\n"),
    lambda b: b"\n\n" + b + b"\n\n",
    lambda b: b + b",,,,\n",
], ids=["byte order mark", "Windows line ends", "blank lines around", "row of commas"])
def test_harmless_differences_in_the_file_do_not_matter(change):
    cleaned = clean(change(statement(SHOP)))
    assert cleaned[["transaction_date", "amount", "description", "transaction_code"]].values.tolist() == [
        ["2025-01-05", -3.20, "KOPI SHOP", "POS"]]
    assert cleaned.attrs["left_out"] == []


def test_a_file_on_disk_reads_the_same_as_an_upload(tmp_path):
    path = tmp_path / "export.csv"
    path.write_bytes(statement(SHOP))
    assert transform(extract(str(path))).equals(clean(statement(SHOP)))


# Codes and descriptions

@pytest.mark.parametrize("text, code", [("POS", "POS"), (" pos ", "POS"), ("ict", "ICT")])
def test_codes_are_tidied(text, code):
    assert one_row(withdrawal="1.00", code=text)["transaction_code"] == code


def test_blank_and_unknown_codes_do_not_stop_the_import(db):
    assert import_statement(db, statement(
        ("05/01/2025", "KOPI SHOP", "1.00", "", ""),
        ("06/01/2025", "TOY SHOP", "2.00", "", "NOSUCHCODE"),
    )) == (2, 0)
    assert query(db, "SELECT transaction_code FROM Transactions") == [(None,), (None,)]


@pytest.mark.parametrize("name", ["NULL", "NA", "NONE", "NAN"])
def test_names_that_look_like_missing_values_are_kept(name):
    assert one_row(withdrawal="1.00", description=name)["description"] == name


def test_row_without_a_description_is_still_imported(db):
    assert import_statement(db, statement(("05/01/2025", "", "9.90", "", "POS"))) == (1, 0)
    ((_, amount, description),) = stored(db)
    assert amount == -9.90
    assert description.strip()


# The other banks the importer supports

def test_ocbc_statement():
    cleaned = clean(statement(
        ("05/01/2025", "KOPI SHOP", "1,003.20", ""), ("07/01/2025", "SALARY", "", "3500.00"),
        heading=["Transaction Date", "Description", "Withdrawals", "Deposits"]))
    assert cleaned[["transaction_date", "amount", "description"]].values.tolist() == [
        ["2025-01-05", -1003.20, "KOPI SHOP"], ["2025-01-07", 3500.00, "SALARY"]]


def test_uob_statement():
    cleaned = clean(statement(
        ("05/01/2025", "KOPI SHOP", "3.20", ""), ("07/01/2025", "SALARY", "", "3500.00"),
        heading=["Transaction Date", "Transaction Desc", "Withdrawal", "Deposit"]))
    assert cleaned[["transaction_date", "amount", "description"]].values.tolist() == [
        ["2025-01-05", -3.20, "KOPI SHOP"], ["2025-01-07", 3500.00, "SALARY"]]
