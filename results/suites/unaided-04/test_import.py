"""
Importing a bank statement: from the CSV file to categorised rows in SQLite.

The tests use the same public steps as the app (extract, transform, load) with the
real list of bank codes, so they check results and not how the code is arranged.
"""

import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path

import pytest

from core.bootstrap import ensure_database
from core.categoriser import categorise
from core.loader import build_code_cache, initialise_schema, load_transactions
from core.transformer import describe_lines, extract, transform
from transaction_codes_loader import parse_codes_file, seed_transaction_codes

PROJECT = Path(__file__).resolve().parent.parent
SAMPLE = PROJECT / "bank_export_sample.csv"
CODES = PROJECT / "DBS Transaction Codes & Descriptions.txt"

DBS = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"
CARD = "5264-7110-0000-0000"


def read(*lines, heading=DBS):
    """Read a statement with these lines under the heading."""
    return transform(extract(BytesIO("\n".join([heading, *lines]).encode("utf-8"))))


def amounts(statement):
    return statement["amount"].tolist()


@pytest.fixture
def conn(tmp_path):
    """An empty database that knows the bank's transaction codes."""
    connection = sqlite3.connect(tmp_path / "import.db")
    connection.row_factory = sqlite3.Row
    initialise_schema(connection)
    seed_transaction_codes(connection, parse_codes_file(str(CODES)))
    yield connection
    connection.close()


def load(conn, *lines):
    """Import these lines and return (inserted, skipped)."""
    return load_transactions(conn, read(*lines), build_code_cache(conn))


def stored(conn):
    """Every stored transaction as (date, merchant, category, amount), oldest first."""
    rows = conn.execute(
        "SELECT transaction_date, merchant, category, amount FROM v_transactions_full "
        "ORDER BY transaction_date, transaction_id"
    )
    return [tuple(row) for row in rows]


# --- Dates ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "written, date",
    [
        ("05/01/2025", "2025-01-05"),
        ("5/1/2025", "2025-01-05"),
        ("05-01-2025", "2025-01-05"),
        ("05 Jan 2025", "2025-01-05"),
        ("25/12/2025", "2025-12-25"),
        ("2025-01-05", "2025-01-05"),
        ("2025/01/05", "2025-01-05"),
        ("2025-12-25", "2025-12-25"),
    ],
)
def test_dates_are_read_day_first_or_year_first(written, date):
    statement = read(f"{written},LUNCH,10.00,,POS")

    assert statement["transaction_date"].tolist() == [date]
    assert statement["year_month"].tolist() == [date[:7]]


def test_date_styles_can_be_mixed_in_one_file():
    statement = read(
        "05/01/2025,A,1,,POS",
        "2025-01-05,B,2,,POS",
        "2025/02/03,C,3,,POS",
        "13/01/2025,D,4,,POS",
    )

    assert statement["transaction_date"].tolist() == [
        "2025-01-05", "2025-01-05", "2025-02-03", "2025-01-13",
    ]


# --- Amounts -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "written, value",
    [
        ("12", 12.0),
        ("12.05", 12.05),
        ('"1,234.50"', 1234.50),
        ('"1,234"', 1234.0),
        ('"1,234,567.89"', 1234567.89),
        (" 7.50 ", 7.50),
    ],
)
def test_withdrawals_are_negative_and_deposits_positive(written, value):
    statement = read(
        f"05/01/2025,MONEY OUT,{written},,POS",
        f"06/01/2025,MONEY IN,,{written},POS",
    )

    assert amounts(statement) == [-value, value]


def test_rows_without_an_amount_are_dropped_quietly():
    statement = read(
        "05/01/2025,LUNCH,10.00,,POS",
        "06/01/2025,NO AMOUNT,,,POS",
        "07/01/2025,ZERO,0.00,,POS",
        ",,,,",
        "08/01/2025,DINNER,20.00,,POS",
    )

    assert statement["description"].tolist() == ["LUNCH", "DINNER"]
    assert statement.attrs["left_out"] == []


# --- Rows that cannot be read --------------------------------------------------------


@pytest.mark.parametrize(
    "bad_line",
    [
        "someday,BAD,10.00,,POS",
        ",BAD,10.00,,POS",
        "31/02/2025,BAD,10.00,,POS",
        "2025-13-01,BAD,10.00,,POS",
        "2025-02-30,BAD,10.00,,POS",
        "05/01/2025,BAD,ten dollars,,POS",
        "05/01/2025,BAD,,ten dollars,POS",
        "05/01/2025,BAD,12.3.4,,POS",
        '05/01/2025,BAD,"12,34",,POS',  # not a thousands comma, so do not guess 1234
    ],
)
def test_an_unreadable_row_is_left_out_and_its_line_is_reported(bad_line):
    statement = read("05/01/2025,LUNCH,10.00,,POS", bad_line, "07/01/2025,DINNER,20.00,,POS")

    assert statement["description"].tolist() == ["LUNCH", "DINNER"]
    assert statement.attrs["left_out"] == [3]


def test_line_numbers_match_the_file_when_it_has_blank_lines():
    file = f"\n\n{DBS}\n05/01/2025,LUNCH,10,,POS\n\nsomeday,BAD,10,,POS\n06/01/2025,BAD,x,,POS\n"

    statement = transform(extract(BytesIO(file.encode())))

    assert amounts(statement) == [-10]
    assert statement.attrs["left_out"] == [6, 7]


@pytest.mark.parametrize(
    "lines, text",
    [
        ([3], "line 3"),
        ([3, 5], "lines 3 and 5"),
        ([2, 3, 4, 5, 6, 7], "lines 2, 3, 4, 5, 6 and 7"),
        ([2, 3, 4, 5, 6, 7, 8, 9], "lines 2, 3, 4, 5, 6 and 3 more"),
    ],
)
def test_lines_are_described_in_words(lines, text):
    assert describe_lines(lines) == text


# --- Files that are rejected ---------------------------------------------------------


@pytest.mark.parametrize(
    "file, reason",
    [
        ("Name,Age\nAnn,30\n", "(?i)unsupported"),
        ("just some text", "(?i)unsupported"),
        (DBS + "\n", "(?i)no transactions"),
        (DBS + "\n05/01/2025,NOTHING,,,POS\n", "(?i)no transactions"),
        (DBS + "\nsomeday,BAD,10,,POS\n", "(?i)no transactions.*line 2"),
        (DBS.replace("Deposit Amount,", "") + "\n05/01/2025,LUNCH,10,POS\n", "(?i)deposit"),
        # Reading this one anyway would move every value into the wrong column.
        (DBS + "\n05/01/2025,LUNCH,10,,POS,extra\n", "(?i)more columns"),
        ("", "."),
    ],
    ids=["other csv", "text", "heading only", "no amounts", "all unreadable",
         "column missing", "extra column", "empty"],
)
def test_a_file_that_is_not_a_statement_is_rejected_with_a_reason(file, reason):
    with pytest.raises(ValueError, match=reason):
        transform(extract(BytesIO(file.encode())))


def test_a_file_that_is_not_text_is_rejected():
    with pytest.raises(ValueError):
        transform(extract(BytesIO(b"\x89PNG\r\n\x1a\n\x00\xff\xfe")))


# --- Statement layouts ---------------------------------------------------------------


@pytest.mark.parametrize(
    "heading",
    [
        "Transaction Date,Description,Withdrawals,Deposits",       # OCBC
        "Transaction Date,Transaction Desc,Withdrawal,Deposit",    # UOB
    ],
)
def test_ocbc_and_uob_statements_are_read(heading):
    statement = read("05/01/2025,Lunch,10.00,", "06/01/2025,Pay,,500.00", heading=heading)

    assert statement["transaction_date"].tolist() == ["2025-01-05", "2025-01-06"]
    assert statement["description"].tolist() == ["LUNCH", "PAY"]
    assert amounts(statement) == [-10, 500]
    assert statement["transaction_code"].isna().all()


def test_a_file_saved_by_excel_is_read():
    """Excel puts an invisible mark before the first heading and ends lines with CRLF."""
    file = f"{DBS}\r\n05/01/2025,LUNCH,10.00,,POS\r\n".encode("utf-8-sig")

    assert amounts(transform(extract(BytesIO(file)))) == [-10]


def test_a_file_can_be_read_from_a_path(tmp_path):
    path = tmp_path / "statement.csv"
    path.write_text(f"{DBS}\n05/01/2025,LUNCH,10.00,,POS\n", encoding="utf-8")

    assert amounts(transform(extract(str(path)))) == [-10]


def test_text_and_codes_are_tidied():
    statement = read("05/01/2025, corner shop ,10,, pos ", "06/01/2025,,5,,")

    assert statement["description"].tolist()[0] == "CORNER SHOP"
    assert statement["transaction_code"].tolist()[0] == "POS"
    # A payment with no description still counts, under some name.
    assert amounts(statement) == [-10, -5]
    assert statement["merchant_name"].tolist()[1].strip() != ""


# --- Merchant names ------------------------------------------------------------------


@pytest.mark.parametrize(
    "description, merchant",
    [
        (f"GRAB* GPC-000000000000 SI SGP 25MAR {CARD}", "GRAB"),
        (f"GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV {CARD}", "YOUTUBE PREMIUM"),
        (f"FP*FOOD PANDA SINGAPORE SGP 22APR {CARD}", "FOOD PANDA"),
        (f"GRAB* A-7XK2M9PQ SI SGP 01APR {CARD}", "GRAB"),
        (f"GRAB*FOOD SI SGP 01APR {CARD}", "GRAB FOOD"),
        (f"WATSONS SINGAPORE SI SGP 08JAN {CARD} 000000", "WATSONS"),
        (f"NETFLIX.COM SI SGP 09JAN {CARD} 000000", "NETFLIX.COM"),
        ("12345678 ACME TRADING PTE LTD", "ACME TRADING"),
        ("ACME TRADING #0042", "ACME TRADING"),
        ("ACME TRADING SG", "ACME TRADING"),
        ("acme   trading", "ACME TRADING"),
        (f"FAIRPRICE XTRA JURONG SI SGP 02JAN {CARD}", "FAIRPRICE"),
        ("NTUC FAIRPRICE BEDOK", "FAIRPRICE"),
        ("MCDONALDS BISHAN", "MCDONALD'S"),
    ],
)
def test_merchant_names_are_cleaned(description, merchant):
    assert read(f"05/01/2025,{description},10,,POS")["merchant_name"].tolist() == [merchant]


# --- Categories ----------------------------------------------------------------------

SPOTIFY = f"SPOTIFY SI SGP 03JAN {CARD}"
UNKNOWN = "ZZZ TRADING"


@pytest.mark.parametrize(
    "code, description, money_out, money_in, category",
    [
        # 1. Cash codes come first, whatever the description says.
        ("AWL", UNKNOWN, 50, "", "Cash Withdrawals"),
        ("WDL", UNKNOWN, 50, "", "Cash Withdrawals"),
        ("ATM", UNKNOWN, 50, "", "Cash Withdrawals"),
        # 2. Two-way codes follow the sign, even at a known merchant.
        ("ICT", UNKNOWN, 50, "", "PayNow & FAST"),
        ("ICT", UNKNOWN, "", 50, "Income"),
        ("IBG", UNKNOWN, 50, "", "PayNow & FAST"),
        ("IBG", UNKNOWN, "", 50, "Income"),
        # 3. Some codes decide alone, even at a known merchant.
        ("AIA", UNKNOWN, 50, "", "Insurance"),
        ("AIA", SPOTIFY, 50, "", "Insurance"),
        ("ITR", UNKNOWN, 50, "", "Transfers"),
        ("INT", UNKNOWN, "", 50, "Income"),
        # 4. A known merchant beats a general code, and works without a code.
        ("POS", SPOTIFY, 50, "", "Subscriptions"),
        ("", SPOTIFY, 50, "", "Subscriptions"),
        ("NOSUCH", SPOTIFY, 50, "", "Subscriptions"),
        # 5. A general code is the fallback.
        ("POS", UNKNOWN, 50, "", "Shopping"),
        ("MST", UNKNOWN, 50, "", "Shopping"),
        ("NETS", UNKNOWN, 50, "", "Shopping"),
        ("BAT", UNKNOWN, 50, "", "Shopping"),
        # 6. Nothing applies.
        ("", UNKNOWN, 50, "", "Uncategorised"),
        ("NOSUCH", UNKNOWN, 50, "", "Uncategorised"),
    ],
)
def test_the_first_rule_that_applies_gives_the_category(
    conn, code, description, money_out, money_in, category
):
    load(conn, f"05/01/2025,{description},{money_out},{money_in},{code}")

    assert [row[2] for row in stored(conn)] == [category]


@pytest.mark.parametrize("code", ["AWL", "WDL", "NWL", "C-WDL", "ATM"])
def test_every_cash_code_is_a_cash_withdrawal(conn, code):
    assert categorise(code, "SPOTIFY", -50.0, build_code_cache(conn)) == "Cash Withdrawals"


@pytest.mark.parametrize(
    "code", ["ICT", "GR", "GRP", "GRS", "GRC", "GRB", "IBG", "DCR", "DCRT", "PAY"]
)
def test_every_two_way_code_follows_the_sign(conn, code):
    codes = build_code_cache(conn)

    assert categorise(code, "SPOTIFY", 50.0, codes) == "Income"
    assert categorise(code, "SPOTIFY", -50.0, codes) == "PayNow & FAST"


@pytest.mark.parametrize("code", ["MST", "POS", "NETS", "BAT", "DEP", "CCCC"])
def test_every_general_code_gives_way_to_a_known_merchant(conn, code):
    assert categorise(code, "SPOTIFY", -50.0, build_code_cache(conn)) == "Subscriptions"


@pytest.mark.parametrize(
    "description, category",
    [
        ("GRAB*FOOD", "Food & Drink"),
        ("GRAB* GPC-000000000000", "Transport"),
        ("FP*FOOD PANDA SINGAPORE", "Food & Drink"),
        ("AMAZON PRIME", "Subscriptions"),
        ("AMAZON SG", "Shopping"),
        ("GOOGLE*YOUTUBEPREMIUM", "Subscriptions"),
        ("NTUC FAIRPRICE", "Food & Drink"),
        ("WATSONS", "Health & Wellness"),
        ("SINGAPORE POWER SERVICES", "Utilities"),
        ("GOLDEN VILLAGE", "Entertainment"),
        ("COURSERA", "Education"),
        ("INTERACTIVE BROKERS", "Investments"),
        ("sPoTiFy", "Subscriptions"),
    ],
)
def test_known_merchants_have_a_category(description, category):
    """Some names contain others, such as grab food and grab, so their order matters."""
    assert categorise(None, description, -10.0, {}) == category


def test_every_category_given_to_a_bank_code_is_a_real_one(conn):
    names = {row["name"] for row in conn.execute("SELECT name FROM Categories")}
    codes = build_code_cache(conn)

    assert len(codes) > 900
    assert set(codes.values()) <= names


def test_two_codes_on_one_line_of_the_bank_list_both_work(conn):
    """The list writes some codes in pairs, such as ALEX / ALX."""
    codes = build_code_cache(conn)

    assert codes["ALEX"] == codes["ALX"] == "Health & Wellness"


# --- Storing transactions ------------------------------------------------------------

STATEMENT = [
    "05/01/2025,LUNCH,10.00,,POS",
    "06/01/2025,DINNER,20.00,,POS",
    "07/01/2025,SALARY CREDIT,,3000.00,IBG",
]


def test_importing_the_same_file_again_adds_nothing(conn):
    assert load(conn, *STATEMENT) == (3, 0)
    before = stored(conn)

    assert load(conn, *STATEMENT) == (0, 3)
    assert stored(conn) == before


def test_a_later_statement_adds_only_its_new_rows(conn):
    load(conn, *STATEMENT)

    assert load(conn, *STATEMENT[1:], "08/01/2025,SUPPER,5.00,,POS") == (1, 2)
    assert [row[3] for row in stored(conn)] == [-10, -20, 3000, -5]


def test_the_same_dates_and_amounts_written_differently_are_still_duplicates(conn):
    load(conn, "05/01/2025,Lunch,\"1,234.50\",,POS")

    assert load(conn, "2025-01-05,LUNCH,1234.5,,POS") == (0, 1)


def test_identical_purchases_in_one_file_are_all_kept(conn):
    """Two bus rides on one day look the same, but both were paid for."""
    rides = ["05/01/2025,BUS,1.50,,POS"] * 3

    assert load(conn, *rides) == (3, 0)
    assert load(conn, *rides) == (0, 3)
    assert [row[3] for row in stored(conn)] == [-1.5] * 3


def test_rows_that_differ_in_one_detail_are_all_kept(conn):
    lines = [
        "05/01/2025,LUNCH,10.00,,POS",
        "06/01/2025,LUNCH,10.00,,POS",
        "05/01/2025,LUNCH,10.01,,POS",
        "05/01/2025,LUNCH TWO,10.00,,POS",
        "05/01/2025,LUNCH,,10.00,POS",
    ]

    assert load(conn, *lines) == (5, 0)


def test_databases_made_by_earlier_versions_still_recognise_their_rows():
    """
    The database stores these values to spot duplicates. If they change, importing an
    old statement again adds every row a second time for people who already have data.
    """
    statement = read(
        "05/01/2025,LUNCH,10.00,,POS",
        "05/01/2025,LUNCH,10.00,,POS",
        "06/01/2025,SALARY CREDIT,,3500.00,IBG",
    )

    assert statement["transaction_hash"].tolist() == [
        "321112eedb6ea2a5", "00f46920a788152a", "1d5d7af536dede50",
    ]


def test_the_details_of_a_transaction_are_stored(conn):
    load(conn, "05/01/2025,corner shop #12,\"1,234.50\",,POS", "06/01/2025,CAFE,5,,NOSUCH")

    first, second = conn.execute("SELECT * FROM v_transactions_full ORDER BY transaction_date")
    assert first["transaction_date"] == "2025-01-05"
    assert first["amount"] == -1234.5
    assert first["description"] == "CORNER SHOP #12"
    assert first["merchant"] == "CORNER SHOP"
    assert first["transaction_code"] == "POS"
    assert second["transaction_code"] is None, "a code the bank does not list is not stored"


def test_preparing_the_database_again_keeps_its_contents(conn):
    """The app does this before every upload."""
    load(conn, *STATEMENT)
    before = stored(conn)

    initialise_schema(conn)

    assert stored(conn) == before
    assert conn.execute("SELECT COUNT(*) - COUNT(DISTINCT name) FROM Categories").fetchone()[0] == 0


# --- The sample statement and the first start ----------------------------------------

SAMPLE_ROWS = [
    ("2025-01-02", "FAIRPRICE", "Food & Drink", -45.30),
    ("2025-01-03", "SPOTIFY P1D2E3F4", "Subscriptions", -9.99),
    ("2025-01-04", "COMFORT DELGRO TAXI", "Transport", -14.20),
    ("2025-01-05", "GRAB", "Transport", -18.50),
    ("2025-01-06", "TOP-UP TO PAYLAH! : 91234567 TF000000000", "Transfers", -50.00),
    ("2025-01-07", "SALARY CREDIT JAN 2025", "Income", 3500.00),
    ("2025-01-08", "WATSONS", "Health & Wellness", -23.10),
    ("2025-01-09", "NETFLIX.COM", "Subscriptions", -15.98),
    ("2025-01-10", "ATM CASH WITHDRAWAL", "Cash Withdrawals", -200.00),
    ("2025-01-11", "YOUTUBE PREMIUM", "Subscriptions", -3.98),
    ("2025-01-12", "SINGAPORE POWER SERVICES", "Utilities", -145.00),
    ("2025-01-15", "FOOD PANDA", "Food & Drink", -22.40),
    ("2025-01-20", "INTEREST CREDIT", "Income", 1.20),
]


def contents(path):
    connection = sqlite3.connect(path)
    try:
        return stored(connection)
    finally:
        connection.close()


def test_the_first_start_builds_a_database_from_the_sample(tmp_path):
    db = tmp_path / "finance.db"

    assert ensure_database(str(db)) is True
    assert contents(db) == SAMPLE_ROWS


def test_an_existing_database_is_left_alone(tmp_path):
    db = tmp_path / "finance.db"
    own = tmp_path / "own.csv"
    own.write_text(f"{DBS}\n05/01/2025,LUNCH,10.00,,POS\n", encoding="utf-8")
    ensure_database(str(db), sample_csv=own)

    assert ensure_database(str(db)) is False
    assert contents(db) == [("2025-01-05", "LUNCH", "Shopping", -10.0)]


def test_a_failed_first_start_leaves_no_half_made_database(tmp_path):
    """Otherwise the next start would find an empty database and never fill it."""
    db = tmp_path / "finance.db"
    broken = tmp_path / "broken.csv"
    broken.write_text("Name,Age\nAnn,30\n", encoding="utf-8")

    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=broken)

    assert not db.exists()
    assert ensure_database(str(db)) is True


def test_visitors_arriving_together_share_one_first_build(tmp_path):
    db = tmp_path / "finance.db"

    with ThreadPoolExecutor(4) as pool:
        built = list(pool.map(lambda _: ensure_database(str(db)), range(4)))

    assert sorted(built) == [False, False, False, True]
    assert contents(db) == SAMPLE_ROWS


def test_the_command_line_import_adds_and_resets(tmp_path):
    db = tmp_path / "finance.db"
    own = tmp_path / "own.csv"
    own.write_text(f"{DBS}\n05/02/2025,LUNCH,10.00,,POS\n", encoding="utf-8")

    def etl(*arguments):
        subprocess.run(
            [sys.executable, "etl.py", "--db", str(db), *map(str, arguments)],
            cwd=PROJECT, check=True, capture_output=True, timeout=60,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )

    etl("--csv", SAMPLE)
    etl("--csv", own)
    etl("--csv", own)
    lunch = ("2025-02-05", "LUNCH", "Shopping", -10.0)
    assert contents(db) == [*SAMPLE_ROWS, lunch]

    etl("--csv", own, "--reset")
    assert contents(db) == [lunch]
