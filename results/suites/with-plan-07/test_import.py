"""Reading a bank statement and storing it (test plan, section 1)."""

import hashlib
import sqlite3
from contextlib import closing

import pytest

from helpers import (
    HEADINGS,
    contents,
    import_statement,
    merchant_categories,
    new_database,
    query,
    read_statement,
    statement,
    stored,
)

from core.loader import build_code_cache, load_transactions
from core.transformer import describe_lines, extract, transform
from dashboard.data import update_merchant_category

GOOD_ROW = ("05/01/2025", "FAIRPRICE BEDOK", "45.30", "", "POS")


@pytest.fixture
def db(tmp_path):
    """A database with the bank codes and no transactions."""
    return new_database(tmp_path / "finance.db")


# --- What gets stored ---------------------------------------------------------

def test_a_purchase_a_salary_and_a_transfer_are_each_stored_once(db):
    added = import_statement(db, statement(
        ("05/01/2025", "FAIRPRICE BEDOK", "45.30", "", "POS"),
        ("07/01/2025", "SALARY CREDIT ACME", "", "3500.00", "IBG"),
        ("09/01/2025", "TRANSFER TO ALEX", "120.00", "", "ICT"),
    ))

    assert added == (3, 0)
    assert stored(db) == [
        ("2025-01-05", -45.30, "FAIRPRICE BEDOK"),
        ("2025-01-07", 3500.00, "SALARY CREDIT ACME"),
        ("2025-01-09", -120.00, "TRANSFER TO ALEX"),
    ]


def test_the_cleaned_rows_carry_the_month_they_belong_to():
    clean = read_statement(statement(
        ("31/01/2025", "KOPI CORNER", "1.50", "", "POS"),
        ("01/02/2025", "KOPI CORNER", "1.50", "", "POS"),
    ))

    assert clean["year_month"].tolist() == ["2025-01", "2025-02"]


def test_the_bank_code_is_stored_when_known_and_left_blank_when_not(db):
    import_statement(db, statement(
        ("05/01/2025", "SHOP A", "1.00", "", "POS"),
        ("06/01/2025", "SHOP B", "2.00", "", " pos "),
        ("07/01/2025", "SHOP C", "3.00", "", "QQQ"),
        ("08/01/2025", "SHOP D", "4.00", "", ""),
    ))

    assert query(db, "SELECT description, transaction_code FROM Transactions ORDER BY 1") == [
        ("SHOP A", "POS"), ("SHOP B", "POS"), ("SHOP C", None), ("SHOP D", None),
    ]


def test_a_row_without_a_description_is_still_stored(db):
    import_statement(db, statement(("05/01/2025", "", "12.00", "", "POS")))

    [(date, amount, description)] = stored(db)
    assert (date, amount) == ("2025-01-05", -12.00)
    assert description.strip()


# --- Importing again ----------------------------------------------------------

def test_the_same_file_again_adds_nothing(db):
    january = statement(
        GOOD_ROW,
        ("07/01/2025", "SALARY CREDIT ACME", "", "3500.00", "IBG"),
        ("09/01/2025", "TRANSFER TO ALEX", "1,120.00", "", "ICT"),
    )
    import_statement(db, january)
    before = contents(db)

    assert import_statement(db, january) == (0, 3)
    assert contents(db) == before


def test_an_overlapping_file_adds_only_the_new_rows(db):
    import_statement(db, statement(
        ("05/01/2025", "FAIRPRICE BEDOK", "45.30", "", "POS"),
        ("06/01/2025", "KOPI CORNER", "1.50", "", "POS"),
    ))

    assert import_statement(db, statement(
        ("06/01/2025", "KOPI CORNER", "1.50", "", "POS"),
        ("07/01/2025", "KOPI CORNER", "1.50", "", "POS"),
    )) == (1, 1)
    assert [date for date, _, _ in stored(db)] == ["2025-01-05", "2025-01-06", "2025-01-07"]


def test_the_same_rows_written_another_way_are_recognised(db):
    import_statement(db, statement(("05/11/2025", "Ikea Tampines", "1234.50", "", "POS")))

    assert import_statement(
        db, statement(("2025-11-05", "IKEA TAMPINES ", "1,234.50", "0.00", "POS"))
    ) == (0, 1)


def test_rows_in_databases_made_by_today_s_version_are_still_recognised(db):
    """
    Each row is recognised by a fingerprint kept in the database. If a change alters how the
    fingerprint is made, importing an old file again would double everything already stored.
    """
    fingerprint = hashlib.sha256(b"2025-01-05|-45.30|FAIRPRICE BEDOK").hexdigest()[:16]
    second_one = hashlib.sha256(b"2025-01-05|-45.30|FAIRPRICE BEDOK|1").hexdigest()[:16]
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("INSERT INTO Merchants (merchant_id, name, category_id) VALUES (1, 'OLD', 1)")
        conn.executemany(
            "INSERT INTO Transactions (transaction_date, amount, description, merchant_id, "
            "transaction_hash) VALUES ('2025-01-05', -45.3, 'FAIRPRICE BEDOK', 1, ?)",
            [(fingerprint,), (second_one,)],
        )
        conn.commit()

    assert import_statement(db, statement(GOOD_ROW, GOOD_ROW)) == (0, 2)


def test_an_import_keeps_the_category_the_user_chose_for_a_merchant(db):
    import_statement(db, statement(("06/01/2025", "NETFLIX.COM", "15.98", "", "MST")))
    update_merchant_category(str(db), "NETFLIX.COM", "Entertainment")

    import_statement(db, statement(("06/02/2025", "NETFLIX.COM", "15.98", "", "MST")))

    assert merchant_categories(db) == {"NETFLIX.COM": "Entertainment"}


# --- Rows that look alike -----------------------------------------------------

@pytest.mark.parametrize("other", [
    pytest.param(("05/01/2025", "KOPI CORNER", "1.50", "", "POS"), id="exactly the same"),
    pytest.param(("05/01/2025", "KOPI CORNER", "1.55", "", "POS"), id="other cents"),
    pytest.param(("05/01/2025", "KOPI CORNER", "", "1.50", "POS"), id="a refund"),
    pytest.param(("06/01/2025", "KOPI CORNER", "1.50", "", "POS"), id="next day"),
    pytest.param(("05/02/2025", "KOPI CORNER", "1.50", "", "POS"), id="next month"),
    pytest.param(("05/01/2026", "KOPI CORNER", "1.50", "", "POS"), id="next year"),
    pytest.param(("05/01/2025", "KOPI CORNER", "1.50", "", "MST"), id="other code"),
    pytest.param(("05/01/2025", "KOPI CORNER #2", "1.50", "", "POS"), id="other reference"),
])
def test_separate_transactions_that_look_alike_are_all_kept(db, other):
    both = statement(("05/01/2025", "KOPI CORNER", "1.50", "", "POS"), other)

    assert import_statement(db, both) == (2, 0)
    assert len(stored(db)) == 2
    assert import_statement(db, both) == (0, 2)


def test_a_later_file_with_one_more_identical_row_adds_one(db):
    coffee = ("05/01/2025", "KOPI CORNER", "1.50", "", "POS")
    import_statement(db, statement(coffee))

    assert import_statement(db, statement(coffee, coffee, coffee)) == (2, 1)
    assert len(stored(db)) == 3


# --- Amounts ------------------------------------------------------------------

@pytest.mark.parametrize("written, amount", [
    ("45.30", 45.30),
    ("0.05", 0.05),
    ("12", 12.00),
    ("999.99", 999.99),
    ("1234567.89", 1234567.89),
    ("1,234.50", 1234.50),
    ("1,000", 1000.00),
    ("1,234,567.89", 1234567.89),
    (" 7.25 ", 7.25),
])
def test_amounts_are_read_to_the_cent(db, written, amount):
    import_statement(db, statement(
        ("05/01/2025", "MONEY OUT", written, "", "POS"),
        ("06/01/2025", "MONEY IN", "", written, "POS"),
    ))

    assert [stored_amount for _, stored_amount, _ in stored(db)] == [
        pytest.approx(-amount, abs=1e-6), pytest.approx(amount, abs=1e-6),
    ]


@pytest.mark.parametrize("withdrawal, deposit", [("", ""), ("0", ""), ("", "0.00"), ("0.00", "0.00")])
def test_a_row_with_no_amount_is_dropped_without_a_warning(db, withdrawal, deposit):
    content = statement(GOOD_ROW, ("06/01/2025", "NOTHING MOVED", withdrawal, deposit, "POS"))

    assert read_statement(content).attrs["left_out"] == []
    import_statement(db, content)
    assert stored(db) == [("2025-01-05", -45.30, "FAIRPRICE BEDOK")]


# --- Dates --------------------------------------------------------------------

@pytest.mark.parametrize("written, date", [
    ("01/01/2025", "2025-01-01"),
    ("31/01/2025", "2025-01-31"),
    ("28/02/2025", "2025-02-28"),
    ("29/02/2024", "2024-02-29"),
    ("30/04/2025", "2025-04-30"),
    ("31/12/2025", "2025-12-31"),
    ("05/01/2025", "2025-01-05"),   # Day first, though 5 could be a month.
    ("12/11/2025", "2025-11-12"),
    ("13/01/2025", "2025-01-13"),
    ("2025-01-05", "2025-01-05"),
    ("2025-11-12", "2025-11-12"),   # Year first is always year, month, day.
    ("2025/01/05", "2025-01-05"),
    ("2025/12/11", "2025-12-11"),
    ("2024-02-29", "2024-02-29"),
])
def test_dates_are_read_day_first_or_year_first(db, written, date):
    import_statement(db, statement((written, "KOPI CORNER", "1.50", "", "POS")))

    assert [stored_date for stored_date, _, _ in stored(db)] == [date]


def test_both_ways_of_writing_a_date_can_be_in_one_file(db):
    import_statement(db, statement(
        ("2025-03-04", "SHOP A", "1.00", "", "POS"),
        ("04/03/2025", "SHOP B", "2.00", "", "POS"),
        ("25/03/2025", "SHOP C", "3.00", "", "POS"),
    ))

    assert [date for date, _, _ in stored(db)] == ["2025-03-04", "2025-03-04", "2025-03-25"]


# --- Rows that cannot be read -------------------------------------------------

@pytest.mark.parametrize("bad_row", [
    pytest.param(("29/02/2025", "BAD", "9.00", "", "POS"), id="29 Feb in a normal year"),
    pytest.param(("31/04/2025", "BAD", "9.00", "", "POS"), id="31 April"),
    pytest.param(("2025-02-30", "BAD", "9.00", "", "POS"), id="30 Feb, year first"),
    pytest.param(("2025-13-01", "BAD", "9.00", "", "POS"), id="month 13, year first"),
    pytest.param(("yesterday", "BAD", "9.00", "", "POS"), id="date in words"),
    pytest.param(("", "BAD", "9.00", "", "POS"), id="no date"),
    pytest.param(("06/01/2025", "BAD", "nine", "", "POS"), id="withdrawal in words"),
    pytest.param(("06/01/2025", "BAD", "", "nine", "POS"), id="deposit in words"),
    pytest.param(("06/01/2025", "BAD", "N/A", "", "POS"), id="withdrawal N/A"),
    pytest.param(("06/01/2025", "BAD", "12,34", "", "POS"), id="comma not at thousands"),
    pytest.param(("06/01/2025", "BAD", "1.2.3", "", "POS"), id="two decimal points"),
])
def test_an_unreadable_row_is_left_out_and_the_others_are_stored(db, bad_row):
    content = statement(GOOD_ROW, bad_row, ("07/01/2025", "KOPI CORNER", "1.50", "", "POS"))

    assert read_statement(content).attrs["left_out"] == [3]
    assert import_statement(db, content) == (2, 0)
    assert stored(db) == [
        ("2025-01-05", -45.30, "FAIRPRICE BEDOK"),
        ("2025-01-07", -1.50, "KOPI CORNER"),
    ]


def test_line_numbers_match_the_file_when_it_has_blank_lines():
    lines = [
        "",                                       # line 1
        ",".join(HEADINGS),                       # line 2
        "05/01/2025,FAIRPRICE BEDOK,45.30,,POS",  # line 3
        "",                                       # line 4
        "someday,KOPI CORNER,1.50,,POS",          # line 5
        "06/01/2025,KOPI CORNER,,,POS",           # line 6: no amount, so nothing to report
        "07/01/2025,KOPI CORNER,abc,,POS",        # line 7
        "",
    ]

    clean = read_statement("\n".join(lines).encode())

    assert clean.attrs["left_out"] == [5, 7]
    assert clean["amount"].tolist() == [-45.30]


@pytest.mark.parametrize("lines, words", [
    ([3], "line 3"),
    ([3, 5], "lines 3 and 5"),
    ([3, 5, 8], "lines 3, 5 and 8"),
    ([2, 3, 4, 5, 6, 7], "lines 2, 3, 4, 5, 6 and 7"),
    ([2, 3, 4, 5, 6, 7, 8], "lines 2, 3, 4, 5, 6 and 2 more"),
])
def test_line_numbers_are_put_into_words(lines, words):
    assert describe_lines(lines) == words


def test_a_file_where_no_row_can_be_read_is_rejected_with_its_line_numbers():
    with pytest.raises(ValueError, match="no transactions.*lines 2 and 3"):
        read_statement(statement(
            ("someday", "KOPI CORNER", "1.50", "", "POS"),
            ("06/01/2025", "KOPI CORNER", "abc", "", "POS"),
        ))


# --- Whole files --------------------------------------------------------------

def test_columns_in_another_order_are_read_by_their_headings(db):
    import_statement(db, statement(
        ("POS", "", "45.30", "FAIRPRICE BEDOK", "05/01/2025"),
        ("IBG", "3500.00", "", "SALARY CREDIT ACME", "07/01/2025"),
        headings=("Transaction Code", "Deposit Amount", "Withdrawal Amount", "Description",
                  "Transaction Date"),
    ))

    assert stored(db) == [
        ("2025-01-05", -45.30, "FAIRPRICE BEDOK"),
        ("2025-01-07", 3500.00, "SALARY CREDIT ACME"),
    ]


def test_an_extra_column_is_ignored(db):
    import_statement(db, statement(
        ("05/01/2025", "FAIRPRICE BEDOK", "45.30", "", "POS", "954.70"),
        headings=(*HEADINGS, "Balance"),
    ))

    assert stored(db) == [("2025-01-05", -45.30, "FAIRPRICE BEDOK")]


@pytest.mark.parametrize("content", [
    pytest.param(b"\xef\xbb\xbf" + statement(GOOD_ROW), id="saved by Excel"),
    pytest.param(statement(GOOD_ROW).replace(b"\n", b"\r\n"), id="Windows line endings"),
    pytest.param(b"\n\n" + statement(GOOD_ROW) + b"\n\n,,,,\n", id="blank lines around it"),
])
def test_harmless_differences_in_the_file_do_not_matter(db, content):
    assert import_statement(db, content) == (1, 0)
    assert stored(db) == [("2025-01-05", -45.30, "FAIRPRICE BEDOK")]


def test_a_description_may_contain_a_comma(db):
    import_statement(db, statement(("05/01/2025", "TOAST BOX, BEDOK", "4.20", "", "POS")))

    assert stored(db) == [("2025-01-05", -4.20, "TOAST BOX, BEDOK")]


@pytest.mark.parametrize("missing", HEADINGS)
def test_a_missing_column_is_rejected(missing):
    keep = [i for i, heading in enumerate(HEADINGS) if heading != missing]
    content = statement(
        [GOOD_ROW[i] for i in keep], headings=[HEADINGS[i] for i in keep]
    )

    with pytest.raises(ValueError, match="(?i)statement|column"):
        read_statement(content)


@pytest.mark.parametrize("content, reason", [
    pytest.param(b"", r"\w+", id="empty"),
    pytest.param(b"\n\n", r"\w+", id="only blank lines"),
    pytest.param(statement(), "no transactions", id="headings only"),
    pytest.param(statement(("05/01/2025", "NOTHING", "0.00", "", "POS")), "no transactions",
                 id="no amounts"),
    pytest.param(b"Name,Phone\nAlex,91234567\n", "statement", id="another kind of CSV"),
    pytest.param(b"Dear customer, please find your letter below.\n", "statement", id="a letter"),
    pytest.param(b"\x89PNG\r\n\x1a\n\x00\x00\xff\xfe", r"\w+", id="a picture"),
    pytest.param(statement() + b"05/01/2025,IKEA,1,234.50,,POS\n", r"\w+",
                 id="comma in an amount without quotes"),
    pytest.param(statement(GOOD_ROW) + b"06/01/2025,IKEA,1,234.50,,POS\n", r"\w+",
                 id="comma without quotes further down"),
])
def test_a_file_that_is_not_a_usable_statement_is_rejected_with_a_reason(content, reason):
    # The dashboard shows a ValueError to the user as the reason.
    with pytest.raises(ValueError, match=reason):
        read_statement(content)


@pytest.mark.parametrize("headings", [
    pytest.param(("Transaction Date", "Description", "Withdrawals", "Deposits"), id="OCBC"),
    pytest.param(("Transaction Date", "Transaction Desc", "Withdrawal", "Deposit"), id="UOB"),
])
def test_statements_of_the_other_supported_banks(db, headings):
    import_statement(db, statement(
        ("05/01/2025", "FAIRPRICE BEDOK", "45.30", ""),
        ("07/01/2025", "REFUND", "", "8.00"),
        headings=headings,
    ))

    assert stored(db) == [
        ("2025-01-05", -45.30, "FAIRPRICE BEDOK"), ("2025-01-07", 8.00, "REFUND"),
    ]


def test_a_statement_can_be_read_from_a_path_too(tmp_path, db):
    path = tmp_path / "export.csv"
    path.write_bytes(statement(GOOD_ROW))

    with closing(sqlite3.connect(db)) as conn:
        assert load_transactions(conn, transform(extract(str(path))), build_code_cache(conn)) == (1, 0)
