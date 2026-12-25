"""
Tests for the data code: core/ and dashboard/data.py.

Expected values come from ABOUT.md or are worked out by hand from the rows in
the test. Most tests import a small statement the way the app does and read it
back, so the code inside can be reorganised without touching them.
"""

import csv
import io
import re
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from core.bootstrap import ensure_database  # noqa: E402
from core.loader import build_code_cache, load_transactions  # noqa: E402
from core.transformer import describe_lines, extract, transform  # noqa: E402
from dashboard import data  # noqa: E402

SAMPLE = PROJECT / "bank_export_sample.csv"
HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"
CARD = "SI SGP 05JAN 5264-7110-0000-0000"

# Three months with every kind of transaction. The totals used below:
#   Food & Drink   40.00 (Jan) + 60.50 + 9.50 (Feb)  = 110.00, all FAIRPRICE
#   Transport      12.50 (Jan) + 7.50 (Feb)          =  20.00, all GRAB
#   Subscriptions  15.00 (Jan)
#   Shopping       21.25 (Feb)
#   Utilities    1,145.00 (Mar)
#   Hidden from spending: PayNow 25.00, cash 100.00, wallet top-up 50.00 (Jan)
#   Income       3,000.00 (Jan) + 30.00 (Feb)
LEDGER = [
    f"02/01/2025,FAIRPRICE XTRA JURONG {CARD},40.00,,POS",
    f"05/01/2025,GRAB* GPC-000000000001 {CARD},12.50,,MST",
    f"05/01/2025,NETFLIX.COM {CARD},15.00,,MST",
    '07/01/2025,SALARY CREDIT JAN,,"3,000.00",IBG',
    "10/01/2025,JOHN TAN,25.00,,ICT",
    "11/01/2025,ATM CASH WITHDRAWAL,100.00,,AWL",
    "12/01/2025,TOP-UP TO PAYLAH! : 91234567,50.00,,ITR",
    f"02/02/2025,FAIRPRICE XTRA JURONG {CARD},60.50,,POS",
    f"05/02/2025,GRAB* GPC-000000000002 {CARD},7.50,,MST",
    "08/02/2025,JOHN TAN,,30.00,ICT",
    f"09/02/2025,FAIRPRICE XTRA JURONG {CARD},9.50,,POS",
    "14/02/2025,ZXQ TRADING,21.25,,POS",
    '01/03/2025,SINGAPORE POWER,"1,145.00",,',
]
SPENT = {
    "Food & Drink": 110.00,
    "Transport": 20.00,
    "Subscriptions": 15.00,
    "Shopping": 21.25,
    "Utilities": 1145.00,
}
HIDDEN = {"PayNow & FAST": 25.00, "Cash Withdrawals": 100.00, "Transfers": 50.00}


# ------------------------------------------------------------------- helpers


@pytest.fixture(autouse=True)
def fresh_cache():
    """The dashboard caches what it reads. Start every test without a cache."""
    st.cache_data.clear()
    yield
    st.cache_data.clear()


def statement(*rows, heading=HEADING) -> bytes:
    return ("\n".join([heading, *rows]) + "\n").encode("utf-8")


def clean(*rows, heading=HEADING) -> pd.DataFrame:
    return clean_bytes(statement(*rows, heading=heading))


def clean_bytes(content: bytes) -> pd.DataFrame:
    return transform(extract(io.BytesIO(content)))


def days(frame) -> list[str]:
    return pd.to_datetime(frame["transaction_date"]).dt.strftime("%Y-%m-%d").tolist()


def make_db(folder: Path, *rows) -> str:
    """Create a database from these rows, as the app does on its first run."""
    source = folder / "first_statement.csv"
    source.write_bytes(statement(*rows))
    db = str(folder / "finance.db")
    ensure_database(db, sample_csv=source)
    return db


def import_rows(db: str, *rows) -> tuple[int, int]:
    """Import another statement, and return how many rows were added and skipped."""
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        added, skipped = load_transactions(conn, clean(*rows), build_code_cache(conn))
        conn.commit()
    finally:
        conn.close()
    st.cache_data.clear()
    return added, skipped


def stored(db: str) -> pd.DataFrame:
    """Everything the dashboard sees, oldest first."""
    return data.load_all_transactions(db).sort_values(
        ["transaction_date", "transaction_id"], ignore_index=True
    )


def state(months=(), categories=(), transfers=False, income=False) -> data.FilterState:
    return data.FilterState(
        selected_months=list(months),
        selected_categories=list(categories),
        show_transfers=transfers,
        show_income=income,
    )


def as_dict(frame, key, value) -> dict:
    assert frame[key].is_unique
    return dict(zip(frame[key], frame[value].astype(float)))


def about(expected):
    return pytest.approx(expected, abs=0.005)


@pytest.fixture
def ledger_db(tmp_path) -> str:
    return make_db(tmp_path, *LEDGER)


@pytest.fixture
def ledger(ledger_db) -> pd.DataFrame:
    return data.load_all_transactions(ledger_db)


@pytest.fixture
def expenses(ledger) -> pd.DataFrame:
    return data.get_expense_view(ledger, state())


# ------------------------------------------------------ importing a statement


def test_an_imported_row_keeps_every_detail(tmp_path):
    db = make_db(tmp_path, "05/01/2025,Netflix.com,15.98,,MST")

    rows = stored(db)

    assert len(rows) == 1
    row = rows.iloc[0]
    assert row["transaction_date"] == pd.Timestamp(2025, 1, 5)
    assert row["amount"] == about(-15.98)
    assert row["description"].upper() == "NETFLIX.COM"
    assert row["transaction_code"] == "MST"
    assert row["code_description"] == "Debit Card Transaction"
    assert row["merchant"] == "NETFLIX.COM"
    assert row["category"] == "Subscriptions"
    assert row["month"] == "2025-01"
    assert row["day"] == 5
    assert row["is_expense"]


@pytest.mark.parametrize(
    "written, expected",
    [
        ("05/01/2025", "2025-01-05"),
        ("2025-01-05", "2025-01-05"),
        ("2025/01/05", "2025-01-05"),
        ("12/11/2025", "2025-11-12"),
        ("2025-11-12", "2025-11-12"),
        ("2025/11/12", "2025-11-12"),
        ("31/12/2024", "2024-12-31"),
        ("2024-12-31", "2024-12-31"),
        ("29/02/2024", "2024-02-29"),
    ],
)
def test_dates_are_day_first_or_year_first(written, expected):
    assert days(clean(f"{written},SHOP,1.00,,POS")) == [expected]


@pytest.mark.parametrize("first", ["25/01/2025", "05/01/2025", "2025-01-05", "2025/01/25"])
def test_date_styles_can_be_mixed_in_one_file(first):
    frame = clean(
        f"{first},A,1.00,,POS",
        "05/02/2025,B,1.00,,POS",
        "2025-03-04,C,1.00,,POS",
        "2025/04/05,D,1.00,,POS",
        "26/05/2025,E,1.00,,POS",
        "07/06/2025,F,1.00,,POS",
    )

    assert days(frame)[1:] == [
        "2025-02-05", "2025-03-04", "2025-04-05", "2025-05-26", "2025-06-07",
    ]
    assert days(frame)[0][:7] == "2025-01"


def test_withdrawals_are_negative_and_deposits_are_positive():
    frame = clean("05/01/2025,SHOP,12.30,,POS", "06/01/2025,BOSS,,45.60,IBG")

    assert frame["amount"].tolist() == about([-12.30, 45.60])


@pytest.mark.parametrize(
    "written, value",
    [
        ("1,234.50", 1234.50),
        ("1234.50", 1234.50),
        ("1,234", 1234.00),
        ("12,345,678.90", 12345678.90),
        ("999.99", 999.99),
        ("0.05", 0.05),
        ("7", 7.00),
    ],
)
def test_amounts_may_use_commas_for_thousands(written, value):
    frame = clean(f'05/01/2025,OUT,"{written}",,POS', f'05/01/2025,IN,,"{written}",IBG')

    assert frame["amount"].tolist() == about([-value, value])


def test_rows_with_no_amount_are_dropped_and_not_reported():
    frame = clean(
        "05/01/2025,SHOP,10.00,,POS",
        "06/01/2025,BALANCE BROUGHT FORWARD,,,",
        "07/01/2025,CARD CHECK,0.00,,POS",
        "08/01/2025,OTHER SHOP,20.00,,POS",
    )

    assert frame["description"].tolist() == ["SHOP", "OTHER SHOP"]
    assert frame.attrs["left_out"] == []


@pytest.mark.parametrize(
    "bad_row",
    [
        "someday,BAD,1.00,,POS",
        ",BAD,1.00,,POS",
        "31/02/2025,BAD,1.00,,POS",
        "2025-13-01,BAD,1.00,,POS",
        "2025/02/30,BAD,1.00,,POS",
        "05/01/2025,BAD,abc,,POS",
        "05/01/2025,BAD,,abc,POS",
        "05/01/2025,BAD,1.2.3,,POS",
        # A decimal comma must not turn 12.50 into 1,250.
        '05/01/2025,BAD,"12,50",,POS',
    ],
)
def test_an_unreadable_row_is_left_out_and_its_line_is_reported(bad_row):
    frame = clean("05/01/2025,FIRST,1.00,,POS", bad_row, "06/01/2025,LAST,2.00,,POS")

    assert frame["description"].tolist() == ["FIRST", "LAST"]
    assert frame["amount"].tolist() == about([-1.00, -2.00])
    assert frame.attrs["left_out"] == [3]


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["unix", "windows"])
@pytest.mark.parametrize("blank_lines_on_top", [0, 2])
def test_reported_lines_match_the_line_numbers_of_the_file(newline, blank_lines_on_top):
    lines = [""] * blank_lines_on_top + [
        HEADING,
        "05/01/2025,GOOD,1.00,,POS",
        "someday,BAD,1.00,,POS",
        "",
        "06/01/2025,BAD,abc,,POS",
        "07/01/2025,GOOD TOO,1.00,,POS",
    ]
    bad_lines = [n for n, line in enumerate(lines, start=1) if ",BAD," in line]

    frame = clean_bytes((newline.join(lines) + newline).encode())

    assert frame["description"].tolist() == ["GOOD", "GOOD TOO"]
    assert frame.attrs["left_out"] == bad_lines


@pytest.mark.parametrize("lines", [[4], [3, 5], [3, 5, 9], [12, 13, 14, 15, 16, 17]])
def test_the_user_is_told_each_line_that_was_left_out(lines):
    assert [int(n) for n in re.findall(r"\d+", describe_lines(lines))] == lines


def test_a_long_list_of_lines_is_shortened_but_none_is_forgotten():
    lines = list(range(100, 150))

    numbers = [int(n) for n in re.findall(r"\d+", describe_lines(lines))]

    named = [n for n in numbers if n in lines]
    others = [n for n in numbers if n not in lines]
    assert named == lines[: len(named)] and named
    assert len(named) + sum(others) == len(lines)


def test_importing_the_same_statement_again_adds_nothing(tmp_path):
    db = make_db(tmp_path, *LEDGER)
    before = stored(db)

    assert import_rows(db, *LEDGER) == (0, len(LEDGER))

    pd.testing.assert_frame_equal(stored(db), before)


def test_an_overlapping_statement_adds_only_the_new_rows(tmp_path):
    db = make_db(tmp_path, *LEDGER[:8])

    assert import_rows(db, *LEDGER[5:]) == (len(LEDGER) - 8, 3)

    rows = stored(db)
    assert len(rows) == len(LEDGER)
    assert rows["amount"].sum() == about(3030.00 - 175.00 - 1311.25)


def test_two_equal_purchases_on_one_day_are_both_kept(tmp_path):
    """Two coffees are two transactions, but importing them twice is still two."""
    coffees = ["05/01/2025,STARBUCKS,6.50,,POS", "05/01/2025,STARBUCKS,6.50,,POS"]
    db = make_db(tmp_path, *coffees)

    assert stored(db)["amount"].tolist() == about([-6.50, -6.50])
    assert import_rows(db, *coffees) == (0, 2)
    assert len(stored(db)) == 2
    top = data.agg_top_merchants(stored(db))
    assert top["txns"].tolist() == [2]
    assert top["total"].tolist() == about([13.00])


@pytest.mark.parametrize(
    "changed",
    [
        "06/01/2025,STARBUCKS,6.60,,POS",
        "05/01/2025,STARBUCKS,6.61,,POS",
        "05/01/2025,STARBUCKS,,6.60,POS",
        "05/01/2025,KOPITIAM,6.60,,POS",
    ],
    ids=["date", "amount", "direction", "description"],
)
def test_a_row_that_differs_is_not_a_duplicate(tmp_path, changed):
    db = make_db(tmp_path, "05/01/2025,STARBUCKS,6.60,,POS")

    assert import_rows(db, changed) == (1, 0)
    assert len(stored(db)) == 2


NOT_A_STATEMENT = {
    "empty file": b"",
    "blank lines": b"\n\n\n",
    "other table": b"Name,Price\nKopi,1.20\n",
    "plain text": b"Dear customer\nThank you for banking with us\n",
    "picture": b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe",
    "no deposit column": statement(
        "05/01/2025,SHOP,1.00,POS",
        heading="Transaction Date,Description,Withdrawal Amount,Transaction Code",
    ),
    "no date column": statement(
        "SHOP,1.00,,POS",
        heading="Description,Withdrawal Amount,Deposit Amount,Transaction Code",
    ),
}
NO_TRANSACTIONS = {
    "heading only": statement(),
    "rows without amounts": statement("05/01/2025,OPENING BALANCE,,,", "06/01/2025,X,0.00,,"),
    "only unreadable rows": statement("someday,SHOP,1.00,,POS", "05/01/2025,SHOP,abc,,POS"),
}


@pytest.mark.parametrize("content", NOT_A_STATEMENT.values(), ids=NOT_A_STATEMENT.keys())
def test_a_file_that_is_not_a_statement_is_rejected_with_a_reason(content):
    with pytest.raises(ValueError) as rejection:
        clean_bytes(content)

    assert str(rejection.value).strip()


def test_rows_wider_than_the_heading_are_not_read_into_the_wrong_columns():
    with pytest.raises(ValueError, match=r"(?i)column"):
        clean("05/01/2025,SHOP,1.00,,POS,", "06/01/2025,SHOP,2.00,,POS,")


@pytest.mark.parametrize("content", NO_TRANSACTIONS.values(), ids=NO_TRANSACTIONS.keys())
def test_a_statement_without_transactions_is_rejected_with_a_reason(content):
    with pytest.raises(ValueError, match=r"(?i)\bno\b.*transactions"):
        clean_bytes(content)


@pytest.mark.parametrize(
    "heading, rows",
    [
        (
            "Transaction Date,Description,Withdrawals,Deposits",
            ["05/01/2025,SHOP,12.30,", "06/01/2025,BOSS,,45.60"],
        ),
        (
            "Transaction Date,Transaction Desc,Withdrawal,Deposit",
            ["05/01/2025,SHOP,12.30,", "06/01/2025,BOSS,,45.60"],
        ),
    ],
    ids=["OCBC", "UOB"],
)
def test_ocbc_and_uob_statements_are_read_too(heading, rows):
    frame = clean(*rows, heading=heading)

    assert days(frame) == ["2025-01-05", "2025-01-06"]
    assert frame["description"].tolist() == ["SHOP", "BOSS"]
    assert frame["amount"].tolist() == about([-12.30, 45.60])


def test_a_statement_saved_by_excel_is_read():
    """Excel puts an invisible mark (a BOM) in front of the first heading."""
    frame = clean_bytes(b"\xef\xbb\xbf" + statement("05/01/2025,SHOP,1.00,,POS"))

    assert days(frame) == ["2025-01-05"]


# ----------------------------------------------------- cleaning merchant names


@pytest.mark.parametrize(
    "description, merchant",
    [
        # The table in ABOUT.md
        ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
        ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
        ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
        # Other days, cards and references
        ("GRAB* GPC-918273645546 SI SGP 01JAN 4119-1100-9876-5432", "GRAB"),
        ("GRAB* A-7XK2M9QRSTUV SI SGP 28FEB 4119-1100-9876-5432", "GRAB"),
        ("GOOGLE*YOUTUBEPREMIUM SI SGP 11JAN 5264-7110-0000-0000 000000", "YOUTUBE PREMIUM"),
        ("NETFLIX.COM SI SGP 09JAN 5264-7110-0000-0000 000000", "NETFLIX.COM"),
        ("WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000 000000", "WATSONS"),
        ("ZXQ TRADING PTE LTD SI SGP 08JAN 5264-7110-0000-0000", "ZXQ TRADING"),
        # Several names for one merchant
        ("FAIRPRICE XTRA JURONG SI SGP 02JAN 5264-7110-0000-0000", "FAIRPRICE"),
        ("NTUC FAIRPRICE CLEMENTI SI SGP 02JAN 5264-7110-0000-0000", "FAIRPRICE"),
        ("GRAB*FOOD SI SGP 02JAN 5264-7110-0000-0000", "GRAB FOOD"),
        # Nothing to remove
        ("ATM CASH WITHDRAWAL", "ATM CASH WITHDRAWAL"),
        ("JOHN TAN", "JOHN TAN"),
    ],
)
def test_card_and_reference_numbers_are_removed(tmp_path, description, merchant):
    db = make_db(tmp_path, f"05/01/2025,{description},1.00,,POS")

    row = stored(db).iloc[0]

    assert row["merchant"] == merchant
    assert row["description"] == description, "the bank's own text must be kept"


def test_a_merchant_is_stored_once_whatever_the_reference(tmp_path):
    db = make_db(
        tmp_path,
        "05/01/2025,GRAB* GPC-000000000001 SI SGP 05JAN 5264-7110-0000-0000,10.00,,MST",
        "06/01/2025,GRAB* GPC-000000000002 SI SGP 06JAN 5264-7110-0000-0000,20.00,,MST",
        "07/02/2025,grab* gpc-000000000003 si sgp 07feb 5264-7110-1111-2222,30.00,,MST",
    )

    assert stored(db)["merchant"].tolist() == ["GRAB"] * 3


# ------------------------------------------------------------------ categories


def category_of(folder, code, description, amount) -> str:
    out, into = (abs(amount), "") if amount < 0 else ("", amount)
    db = make_db(folder, f"05/01/2025,{description},{out},{into},{code}")
    rows = stored(db)
    assert rows["amount"].tolist() == about([amount])
    return rows["category"].iloc[0]


@pytest.mark.parametrize(
    "code, description, amount, expected",
    [
        # 1. Cash codes, whatever the merchant
        ("AWL", "ZXQ BRANCH", -50.00, "Cash Withdrawals"),
        ("WDL", "ZXQ BRANCH", -50.00, "Cash Withdrawals"),
        ("ATM", "ZXQ BRANCH", -50.00, "Cash Withdrawals"),
        ("AWL", "SPOTIFY", -50.00, "Cash Withdrawals"),
        ("WDL", "SPOTIFY", -50.00, "Cash Withdrawals"),
        ("ATM", "SPOTIFY", -50.00, "Cash Withdrawals"),
        # 2. Codes used in both directions, whatever the merchant
        ("ICT", "ZXQ PERSON", 50.00, "Income"),
        ("ICT", "ZXQ PERSON", -50.00, "PayNow & FAST"),
        ("ICT", "SPOTIFY", 50.00, "Income"),
        ("ICT", "SPOTIFY", -50.00, "PayNow & FAST"),
        ("IBG", "ZXQ PERSON", 50.00, "Income"),
        ("IBG", "ZXQ PERSON", -50.00, "PayNow & FAST"),
        ("GR", "ZXQ PERSON", 50.00, "Income"),
        ("GR", "ZXQ PERSON", -50.00, "PayNow & FAST"),
        # 3. Codes that decide alone, whatever the merchant
        ("AIA", "ZXQ POLICY", -50.00, "Insurance"),
        ("AIA", "SPOTIFY", -50.00, "Insurance"),
        ("ITR", "ZXQ WALLET", -50.00, "Transfers"),
        ("INT", "ZXQ BONUS", 5.00, "Income"),
        # 4. A known merchant, before a general code
        ("POS", "SPOTIFY", -50.00, "Subscriptions"),
        ("MST", "Spotify P1D2E3F4", -50.00, "Subscriptions"),
        ("", "SPOTIFY", -50.00, "Subscriptions"),
        ("QQQ", "SPOTIFY", -50.00, "Subscriptions"),
        # 5. A general code at an unknown merchant
        ("POS", "ZXQ TRADING", -50.00, "Shopping"),
        ("NETS", "ZXQ TRADING", -50.00, "Shopping"),
        ("MST", "ZXQ TRADING", -50.00, "Shopping"),
        ("BAT", "ZXQ TRADING", -50.00, "Shopping"),
        # 6. Nothing applies
        ("", "ZXQ TRADING", -50.00, "Uncategorised"),
        ("QQQ", "ZXQ TRADING", -50.00, "Uncategorised"),
        # The code as other exports write it
        ("ict", "ZXQ PERSON", -50.00, "PayNow & FAST"),
        (" AIA ", "ZXQ POLICY", -50.00, "Insurance"),
    ],
)
def test_the_first_rule_that_applies_decides(tmp_path, code, description, amount, expected):
    assert category_of(tmp_path, code, description, amount) == expected


@pytest.mark.parametrize(
    "description, expected",
    [
        ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "Transport"),
        ("GRAB*FOOD SI SGP 25MAR 5264-7110-0000-0000", "Food & Drink"),
        ("GRABFOOD ORDER", "Food & Drink"),
        ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "Food & Drink"),
        ("NTUC FAIRPRICE", "Food & Drink"),
        ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "Subscriptions"),
        ("NETFLIX.COM", "Subscriptions"),
        ("AMAZON PRIME", "Subscriptions"),
        ("AMAZON SG", "Shopping"),
        ("SHOPEE", "Shopping"),
        ("COMFORT DELGRO TAXI", "Transport"),
        ("WATSONS SINGAPORE", "Health & Wellness"),
        ("SINGAPORE POWER", "Utilities"),
        ("GOLDEN VILLAGE", "Entertainment"),
        ("COURSERA", "Education"),
        ("INTERACTIVE BROKERS", "Investments"),
    ],
)
def test_known_merchants_get_their_category(tmp_path, description, expected):
    assert category_of(tmp_path, "", description, -10.00) == expected


@pytest.mark.parametrize("incoming_first", [True, False])
def test_each_transaction_with_a_person_follows_its_own_sign(tmp_path, incoming_first):
    rows = ["05/01/2025,JOHN TAN,,30.00,ICT", "06/01/2025,JOHN TAN,20.00,,ICT"]
    db = make_db(tmp_path, *(rows if incoming_first else reversed(rows)))

    assert dict(zip(stored(db)["amount"], stored(db)["category"])) == {
        30.00: "Income",
        -20.00: "PayNow & FAST",
    }


# -------------------------------------------------------------- first database


def sample_amounts() -> list[float]:
    with open(SAMPLE, encoding="utf-8-sig", newline="") as f:
        return [
            float((r["Deposit Amount"] or "0").replace(",", ""))
            - float((r["Withdrawal Amount"] or "0").replace(",", ""))
            for r in csv.DictReader(f)
        ]


def test_the_first_database_holds_the_sample_statement(tmp_path):
    db = tmp_path / "finance.db"

    assert ensure_database(str(db)) is True

    rows = stored(str(db))
    assert sorted(rows["amount"]) == about(sorted(sample_amounts()))
    assert "Uncategorised" not in set(rows["category"])
    assert [p.name for p in tmp_path.iterdir()] == ["finance.db"], "leftover files"


def test_an_existing_database_is_kept(ledger_db):
    before = stored(ledger_db)

    assert ensure_database(ledger_db) is False

    st.cache_data.clear()
    pd.testing.assert_frame_equal(stored(ledger_db), before)


def test_a_failed_first_run_can_be_repeated(tmp_path):
    db, broken = tmp_path / "finance.db", tmp_path / "broken.csv"
    broken.write_text("this is not a statement\n")

    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=broken)

    assert not db.exists(), "a half-built database would be used from now on"
    assert ensure_database(str(db)) is True
    assert len(stored(str(db))) == len(sample_amounts())


def test_two_visitors_on_the_first_run_share_one_database(tmp_path):
    db = str(tmp_path / "finance.db")

    with ThreadPoolExecutor(6) as pool:
        created = list(pool.map(lambda _: ensure_database(db), range(6)))

    assert created.count(True) == 1
    assert len(stored(db)) == len(sample_amounts())


def test_the_first_database_appears_only_when_it_is_complete(tmp_path):
    """Someone who opens the dashboard during the first run must not see half of it."""
    db = tmp_path / "finance.db"

    with ThreadPoolExecutor(1) as pool:
        build = pool.submit(ensure_database, str(db))
        while not db.exists():
            assert not build.done() or db.exists(), "no database was made"
        conn = sqlite3.connect(db)
        try:
            found = conn.execute("SELECT COUNT(*) FROM Transactions").fetchone()[0]
        finally:
            conn.close()

    assert found == len(sample_amounts())


# --------------------------------------------------- what the dashboard reads


def test_reading_before_there_is_a_database(tmp_path):
    missing = str(tmp_path / "finance.db")

    assert data.load_all_transactions(missing).empty
    assert data.load_category_names(missing) == []
    budgets = data.load_budgets(missing)
    assert budgets.empty and {"category", "monthly_limit"} <= set(budgets.columns)
    assert not Path(missing).exists()


def test_newest_transactions_come_first(ledger):
    assert len(ledger) == len(LEDGER)
    assert ledger["transaction_date"].is_monotonic_decreasing


def test_category_names_are_offered_in_alphabetical_order(ledger_db):
    names = data.load_category_names(ledger_db)

    assert names == sorted(names)
    assert len(names) == len(set(names))
    assert {
        "Food & Drink", "Transport", "Subscriptions", "Health & Wellness", "Shopping",
        "Utilities", "Entertainment", "Transfers", "PayNow & FAST", "Cash Withdrawals",
        "Income", "Education", "Insurance", "Uncategorised",
    } <= set(names)


def test_month_scope_keeps_everything_in_the_selected_months(ledger):
    january = data.get_month_scoped(ledger, state(months=["2025-01"]))
    both = data.get_month_scoped(ledger, state(months=["2025-01", "2025-03"]))

    assert set(january["month"]) == {"2025-01"}
    assert january["amount"].sum() == about(3000.00 - 242.50)
    assert set(both["month"]) == {"2025-01", "2025-03"}
    assert both["amount"].sum() == about(3000.00 - 242.50 - 1145.00)


def test_month_scope_ignores_the_other_filters(ledger):
    scoped = data.get_month_scoped(
        ledger, state(months=["2025-01"], categories=["Transport"])
    )

    assert scoped["amount"].sum() == about(3000.00 - 242.50)


def test_no_selected_month_or_category_means_all(ledger):
    assert len(data.get_month_scoped(ledger, state())) == len(LEDGER)
    assert len(data.get_full_view(ledger, state(transfers=True, income=True))) == len(LEDGER)
    assert -data.get_expense_view(ledger, state())["amount"].sum() == about(
        sum(SPENT.values())
    )


@pytest.mark.parametrize("income", [False, True])
def test_spending_hides_income_and_transfers(ledger, income):
    view = data.get_expense_view(ledger, state(income=income))

    assert set(view["category"]) == set(SPENT)
    assert (view["amount"] < 0).all()
    assert -view["amount"].sum() == about(sum(SPENT.values()))


def test_transfers_can_be_switched_on(ledger):
    view = data.get_expense_view(ledger, state(transfers=True))

    assert set(view["category"]) == set(SPENT) | set(HIDDEN)
    assert (view["amount"] < 0).all()
    assert -view["amount"].sum() == about(sum(SPENT.values()) + sum(HIDDEN.values()))


def test_spending_follows_the_month_and_category_filters(ledger):
    february = data.get_expense_view(ledger, state(months=["2025-02"]))
    food = data.get_expense_view(ledger, state(categories=["Food & Drink", "Utilities"]))
    february_food = data.get_expense_view(
        ledger, state(months=["2025-02"], categories=["Food & Drink"])
    )

    assert sorted(february["amount"]) == about([-60.50, -21.25, -9.50, -7.50])
    assert sorted(food["amount"]) == about([-1145.00, -60.50, -40.00, -9.50])
    assert sorted(february_food["amount"]) == about([-60.50, -9.50])


def test_the_log_hides_income_unless_switched_on(ledger):
    without = data.get_full_view(ledger, state(transfers=True))
    with_income = data.get_full_view(ledger, state(transfers=True, income=True))

    assert (without["amount"] < 0).all()
    assert len(without) == len(LEDGER) - 2
    assert len(with_income) == len(LEDGER)


def test_the_log_follows_the_month_and_category_filters(ledger):
    february = data.get_full_view(ledger, state(months=["2025-02"], income=True))
    income = data.get_full_view(ledger, state(categories=["Income"], income=True))

    assert sorted(february["amount"]) == about([-60.50, -21.25, -9.50, -7.50, 30.00])
    assert sorted(income["amount"]) == about([30.00, 3000.00])


def test_filtering_does_not_change_the_loaded_transactions(ledger):
    before = ledger.copy(deep=True)
    choice = state(months=["2025-02"], categories=["Transport"], transfers=True, income=True)

    for view in (data.get_month_scoped, data.get_expense_view, data.get_full_view):
        result = view(ledger, choice)
        result["amount"] = 0.0

    pd.testing.assert_frame_equal(ledger, before)


# -------------------------------------------------------- figures for the charts


def test_spending_by_category(expenses):
    result = data.agg_by_category(expenses)

    assert as_dict(result, "category", "spent") == about(SPENT)
    assert result["spent"].is_monotonic_decreasing


def test_share_of_each_category(expenses):
    result = data.agg_category_share(expenses)

    total = sum(SPENT.values())
    assert as_dict(result, "category", "share_pct") == pytest.approx(
        {category: spent / total * 100 for category, spent in SPENT.items()}, abs=0.06
    )
    assert as_dict(result, "category", "spent") == about(SPENT)


def test_spending_by_month(expenses):
    result = data.agg_monthly_trend(expenses)

    spent = {(r.month, r.category): r.spent for r in result.itertuples()}
    assert len(spent) == len(result)
    assert spent == about({
        ("2025-01", "Food & Drink"): 40.00,
        ("2025-01", "Transport"): 12.50,
        ("2025-01", "Subscriptions"): 15.00,
        ("2025-02", "Food & Drink"): 70.00,
        ("2025-02", "Transport"): 7.50,
        ("2025-02", "Shopping"): 21.25,
        ("2025-03", "Utilities"): 1145.00,
    })


def test_spending_by_day_of_the_month(expenses):
    result = data.agg_daily_spend(expenses)

    spent = {(r.day, r.category): r.spent for r in result.itertuples()}
    assert len(spent) == len(result)
    assert spent == about({
        (1, "Utilities"): 1145.00,
        (2, "Food & Drink"): 100.50,
        (5, "Transport"): 20.00,
        (5, "Subscriptions"): 15.00,
        (9, "Food & Drink"): 9.50,
        (14, "Shopping"): 21.25,
    })


def test_top_merchants(expenses):
    result = data.agg_top_merchants(expenses)

    assert result["merchant"].tolist() == [
        "SINGAPORE POWER", "FAIRPRICE", "ZXQ TRADING", "GRAB", "NETFLIX.COM",
    ]
    assert result["total"].tolist() == about([1145.00, 110.00, 21.25, 20.00, 15.00])
    assert result["txns"].tolist() == [1, 3, 1, 2, 1]
    assert result["category"].tolist() == [
        "Utilities", "Food & Drink", "Shopping", "Transport", "Subscriptions",
    ]


def test_top_merchants_keeps_the_biggest(tmp_path):
    db = make_db(
        tmp_path, *(f"05/01/2025,ZXQ {chr(65 + n)} SHOP,{n + 1}.00,,POS" for n in range(20))
    )
    spending = data.get_expense_view(stored(db), state())

    assert data.agg_top_merchants(spending, n=3)["total"].tolist() == about([20, 19, 18])
    usual = data.agg_top_merchants(spending)["total"].tolist()
    assert 5 <= len(usual) < 20
    assert usual == about([20 - place for place in range(len(usual))])


def test_running_total(expenses):
    result = data.agg_cumulative_spend(expenses)

    assert result["transaction_date"].dt.strftime("%Y-%m-%d").tolist() == [
        "2025-01-02", "2025-01-05", "2025-02-02", "2025-02-05",
        "2025-02-09", "2025-02-14", "2025-03-01",
    ]
    assert result["cumulative_spend"].tolist() == about(
        [40.00, 67.50, 128.00, 135.50, 145.00, 166.25, 1311.25]
    )


def test_nothing_spent_gives_empty_figures(ledger):
    nothing = data.get_expense_view(ledger, state(categories=["Income"]))
    assert nothing.empty

    for aggregate in (
        data.agg_by_category, data.agg_category_share, data.agg_monthly_trend,
        data.agg_daily_spend, data.agg_top_merchants, data.agg_cumulative_spend,
    ):
        assert aggregate(nothing).empty, aggregate.__name__


# --------------------------------------------------------------------- budgets


def budgets(**limits) -> pd.DataFrame:
    names = {"food": "Food & Drink", "transport": "Transport", "education": "Education",
             "insurance": "Insurance"}
    return pd.DataFrame(
        [{"category": names[k], "monthly_limit": float(v)} for k, v in limits.items()],
        columns=["category", "monthly_limit"],
    )


def test_saved_budgets_are_read_back(ledger_db):
    assert data.load_budgets(ledger_db).empty

    data.save_budgets(ledger_db, budgets(food=400, transport=80.50))
    assert as_dict(data.load_budgets(ledger_db), "category", "monthly_limit") == about(
        {"Food & Drink": 400.00, "Transport": 80.50}
    )

    data.save_budgets(ledger_db, budgets(food=350, education=20))
    assert as_dict(data.load_budgets(ledger_db), "category", "monthly_limit") == about(
        {"Food & Drink": 350.00, "Education": 20.00}
    )


def test_importing_and_recategorising_leave_the_budgets_alone(ledger_db):
    data.save_budgets(ledger_db, budgets(food=400))

    import_rows(ledger_db, "05/04/2025,STARBUCKS,6.50,,POS")
    data.update_merchant_category(ledger_db, "GRAB", "Food & Drink")

    assert as_dict(data.load_budgets(ledger_db), "category", "monthly_limit") == about(
        {"Food & Drink": 400.00}
    )


def test_every_spending_category_gets_a_budget_row():
    table = data.add_missing_budget_rows(
        budgets(food=400), ["Transport", "Food & Drink", "Shopping"]
    )

    assert as_dict(table, "category", "monthly_limit") == about(
        {"Food & Drink": 400.00, "Transport": 0.00, "Shopping": 0.00}
    )


def test_budget_rows_before_anything_is_saved(ledger_db):
    table = data.add_missing_budget_rows(data.load_budgets(ledger_db), ["Transport"])

    assert as_dict(table, "category", "monthly_limit") == {"Transport": 0.00}


def test_a_saved_budget_stays_when_the_category_has_no_transactions():
    table = data.add_missing_budget_rows(budgets(education=20), ["Transport"])

    assert as_dict(table, "category", "monthly_limit") == about(
        {"Education": 20.00, "Transport": 0.00}
    )


@pytest.mark.parametrize("months", [1, 3])
def test_spending_is_compared_with_the_limit_for_the_months_shown(expenses, months):
    limits = budgets(food=50, transport=30, education=10, insurance=0)

    result = data.get_budget_variance(expenses, limits, months)

    limit = {"Food & Drink": 50.0 * months, "Transport": 30.0 * months,
             "Education": 10.0 * months, "Subscriptions": 0.0, "Shopping": 0.0,
             "Utilities": 0.0}
    spent = {**SPENT, "Education": 0.0}
    assert as_dict(result, "category", "monthly_limit") == about(limit)
    assert as_dict(result, "category", "spent") == about(spent)
    assert as_dict(result, "category", "remaining") == about(
        {category: limit[category] - spent[category] for category in limit}
    )
    used = as_dict(result, "category", "utilisation_pct")
    assert used["Food & Drink"] == about(110.0 / (50.0 * months) * 100)
    assert used["Transport"] == about(20.0 / (30.0 * months) * 100)
    assert used["Education"] == 0.0


def test_one_month_is_compared_with_the_plain_limit(expenses):
    limits = budgets(food=50)

    result = data.get_budget_variance(expenses, limits)

    assert as_dict(result, "category", "monthly_limit")["Food & Drink"] == about(50.00)
    assert limits["monthly_limit"].tolist() == [50.00], "the saved limits must not change"


# ------------------------------------------------ changing a merchant's category


def test_changing_a_merchant_moves_all_its_transactions(ledger_db):
    before = stored(ledger_db)

    data.update_merchant_category(ledger_db, "FAIRPRICE", "Shopping")

    # Read without clearing the cache: the change must show at once.
    after = stored(ledger_db)
    moved = after["merchant"] == "FAIRPRICE"
    assert moved.sum() == 3
    assert set(after.loc[moved, "category"]) == {"Shopping"}
    pd.testing.assert_frame_equal(after[~moved], before[~moved])
    pd.testing.assert_series_equal(after["amount"], before["amount"])


def test_a_changed_category_is_kept_for_later_statements(ledger_db):
    data.update_merchant_category(ledger_db, "NETFLIX.COM", "Entertainment")

    import_rows(ledger_db, *LEDGER, f"05/04/2025,NETFLIX.COM {CARD},16.00,,MST")

    rows = stored(ledger_db)
    netflix = rows[rows["merchant"] == "NETFLIX.COM"]
    assert netflix["amount"].tolist() == about([-15.00, -16.00])
    assert set(netflix["category"]) == {"Entertainment"}


def test_a_person_can_be_given_a_category_too(ledger_db):
    """A chosen category wins over the one that follows from the sign."""
    data.update_merchant_category(ledger_db, "JOHN TAN", "Food & Drink")

    rows = stored(ledger_db)
    assert set(rows.loc[rows["merchant"] == "JOHN TAN", "category"]) == {"Food & Drink"}


def test_an_unknown_category_changes_nothing(ledger_db):
    before = stored(ledger_db)

    data.update_merchant_category(ledger_db, "FAIRPRICE", "No Such Category")

    pd.testing.assert_frame_equal(stored(ledger_db), before)
    assert "No Such Category" not in data.load_category_names(ledger_db)


def test_merchant_names_with_quotes_can_be_changed(tmp_path):
    db = make_db(tmp_path, "05/01/2025,MCDONALDS,8.00,,POS")
    assert stored(db)["merchant"].tolist() == ["MCDONALD'S"]

    data.update_merchant_category(db, "MCDONALD'S", "Entertainment")

    assert stored(db)["category"].tolist() == ["Entertainment"]
