"""Storing transactions: nothing lost, nothing doubled, nothing half done."""

import io
import sqlite3
import threading

import pandas as pd
import pytest
from support import (
    SAMPLE_CSV,
    TWO_MONTHS,
    add_statement,
    count_transactions,
    make_database,
    merchant_category,
    query,
    receive,
    spend,
    statement,
)

import core.loader
from core.bootstrap import ensure_database
from core.loader import initialise_schema
from dashboard.data import (
    load_all_transactions,
    load_budgets,
    load_category_names,
    save_budgets,
    update_merchant_category,
)
from dashboard.filters import _ingest_upload


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "finance.db")


# --- The demo database --------------------------------------------------------------------

def test_demo_database_holds_the_sample_statement(db_path):
    assert ensure_database(db_path) is True
    assert query(db_path, """
        SELECT transaction_date, amount, category, transaction_code
        FROM v_transactions_full ORDER BY transaction_date
    """) == [
        ("2025-01-02", -45.30, "Food & Drink", "POS"),
        ("2025-01-03", -9.99, "Subscriptions", "MST"),
        ("2025-01-04", -14.20, "Transport", "BAT"),
        ("2025-01-05", -18.50, "Transport", None),
        ("2025-01-06", -50.00, "Transfers", "ITR"),
        ("2025-01-07", 3500.00, "Income", "IBG"),
        ("2025-01-08", -23.10, "Health & Wellness", "POS"),
        ("2025-01-09", -15.98, "Subscriptions", "MST"),
        ("2025-01-10", -200.00, "Cash Withdrawals", "AWL"),
        ("2025-01-11", -3.98, "Subscriptions", None),
        ("2025-01-12", -145.00, "Utilities", None),
        ("2025-01-15", -22.40, "Food & Drink", None),
        ("2025-01-20", 1.20, "Income", "INT"),
    ]


def test_existing_database_is_never_replaced(db_path):
    make_database(db_path, TWO_MONTHS)
    assert ensure_database(db_path) is False
    assert count_transactions(db_path) == 9


def test_failed_build_leaves_nothing_behind_and_can_be_tried_again(db_path, tmp_path):
    broken = tmp_path / "broken.csv"
    broken.write_text("Name,Age\nAnn,30\n", encoding="utf-8")
    with pytest.raises(ValueError):
        ensure_database(db_path, sample_csv=broken)
    assert [f.name for f in tmp_path.iterdir()] == ["broken.csv"]

    assert ensure_database(db_path) is True
    assert count_transactions(db_path) == 13


def test_two_first_visitors_build_one_database(db_path, tmp_path):
    start, results = threading.Barrier(4), []

    def visit():
        start.wait()
        try:
            results.append(ensure_database(db_path))
        except Exception as error:
            results.append(error)

    visitors = [threading.Thread(target=visit) for _ in range(4)]
    for visitor in visitors:
        visitor.start()
    for visitor in visitors:
        visitor.join()
    assert sorted(results, key=str) == [False, False, False, True]
    assert count_transactions(db_path) == 13
    assert not list(tmp_path.glob("*building*"))


# --- Importing twice ----------------------------------------------------------------------

def test_importing_the_same_file_again_adds_nothing(db_path):
    ensure_database(db_path)
    before = query(db_path, "SELECT * FROM v_transactions_full")
    for _ in range(2):
        assert add_statement(db_path, SAMPLE_CSV.read_text(encoding="utf-8")) == (0, 13)
    assert query(db_path, "SELECT * FROM v_transactions_full") == before


def test_overlapping_statement_adds_only_what_is_new(db_path):
    make_database(db_path, TWO_MONTHS)
    overlap = statement(
        spend("04/02/2025", "SPOTIFY", "10.00", "MST"),
        spend("05/02/2025", "ZZ UNKNOWN", "15.00"),
        spend("06/02/2025", "ZZ UNKNOWN", "15.00"),
    )
    assert add_statement(db_path, overlap) == (1, 2)
    assert count_transactions(db_path) == 10


def test_repeated_purchases_are_all_kept_and_still_not_doubled(db_path):
    kopi = spend("05/01/2025", "KOPI STALL", "1.50", "POS")
    make_database(db_path, statement(kopi, kopi, kopi))
    assert count_transactions(db_path) == 3
    assert add_statement(db_path, statement(kopi, kopi, kopi)) == (0, 3)
    # A fuller export later shows a fourth cup.
    assert add_statement(db_path, statement(kopi, kopi, kopi, kopi)) == (1, 3)


# --- What is stored -----------------------------------------------------------------------

def test_unknown_bank_code_does_not_lose_the_transaction(db_path):
    make_database(db_path, statement(spend("05/01/2025", "SPOTIFY", "10.00", "ZZZZ")))
    assert query(db_path, "SELECT amount, category FROM v_transactions_full") == [(-10.0, "Subscriptions")]


def test_text_from_a_statement_is_stored_and_never_run(db_path):
    texts = [
        "'; DROP TABLE TRANSACTIONS;--",
        "MCDONALD'S",
        'THE "BEST" SHOP',
        "CAFÉ ÉLAN 🍜",
        "<SCRIPT>ALERT(1)</SCRIPT>",
    ]
    make_database(db_path, statement(*(spend("05/01/2025", text, "1.00") for text in texts)))
    assert sorted(row[0] for row in query(db_path, "SELECT description FROM Transactions")) == sorted(texts)
    assert sorted(row[0] for row in query(db_path, "SELECT name FROM Merchants")) == sorted(texts)


def test_category_chosen_by_the_user_survives_the_next_import(db_path):
    make_database(db_path, TWO_MONTHS)
    update_merchant_category(db_path, "SPOTIFY", "Entertainment")
    add_statement(db_path, statement(spend("04/03/2025", "SPOTIFY", "11.00", "MST")))
    rows = query(db_path, "SELECT amount, category FROM v_transactions_full WHERE merchant = 'SPOTIFY'")
    assert sorted(rows) == [(-11.0, "Entertainment"), (-10.0, "Entertainment")]


def test_preparing_the_database_again_keeps_everything(db_path):
    """Every upload applies the schema again, over real data."""
    make_database(db_path, TWO_MONTHS)
    update_merchant_category(db_path, "SPOTIFY", "Entertainment")
    save_budgets(db_path, pd.DataFrame({"category": ["Food & Drink"], "monthly_limit": [100.0]}))
    tables = ["Transactions", "Merchants", "Categories", "TransactionCodes", "Budgets"]
    before = {t: query(db_path, f"SELECT * FROM {t}") for t in tables}
    assert all(before.values())
    conn = sqlite3.connect(db_path)
    initialise_schema(conn)
    conn.close()
    assert {t: query(db_path, f"SELECT * FROM {t}") for t in tables} == before


# --- Records made by an earlier version ---------------------------------------------------

# Written out here on purpose, and not taken from schema.sql: a change to the schema or to
# the way transactions are recognised must still work with databases that people already have.
OLD_DATABASE = """
CREATE TABLE Categories (category_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE TransactionCodes (
    code TEXT PRIMARY KEY, description TEXT NOT NULL,
    category_id INTEGER NOT NULL REFERENCES Categories(category_id));
CREATE TABLE Merchants (
    merchant_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
    category_id INTEGER NOT NULL REFERENCES Categories(category_id));
CREATE TABLE Transactions (
    transaction_id INTEGER PRIMARY KEY, transaction_date TEXT NOT NULL, amount REAL NOT NULL,
    description TEXT NOT NULL, merchant_id INTEGER NOT NULL REFERENCES Merchants(merchant_id),
    transaction_code TEXT REFERENCES TransactionCodes(code), transaction_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now')));
INSERT INTO Categories VALUES (1, 'Food & Drink'), (2, 'Income'), (3, 'Shopping'), (4, 'Transfers');
INSERT INTO TransactionCodes VALUES ('POS', 'Point-of-Sale', 3), ('IBG', 'GIRO', 4);
INSERT INTO Merchants VALUES (1, 'FAIRPRICE', 1), (2, 'SALARY CREDIT JAN 2025', 2), (3, 'KOPI STALL', 1);
INSERT INTO Transactions
    (transaction_date, amount, description, merchant_id, transaction_code, transaction_hash) VALUES
    ('2025-01-02', -45.3, 'FAIRPRICE XTRA JURONG SI SGP 02JAN 5264-7110-0000-0000 000000', 1, 'POS', 'd5618ae050028109'),
    ('2025-01-07', 3500.0, 'SALARY CREDIT JAN 2025', 2, 'IBG', '0c300dc44631fb86'),
    ('2025-02-01', -1.5, 'KOPI STALL', 3, 'POS', 'be67d6bcbdb6fa75'),
    ('2025-02-01', -1.5, 'KOPI STALL', 3, 'POS', 'e1cdbc2080035301');
"""


@pytest.fixture
def old_db(db_path):
    conn = sqlite3.connect(db_path)
    conn.executescript(OLD_DATABASE)
    conn.close()
    return db_path


def test_old_database_still_opens(old_db):
    df = load_all_transactions(old_db)
    assert len(df) == 4
    assert df["amount"].sum() == pytest.approx(3451.70)
    assert load_category_names(old_db) == ["Food & Drink", "Income", "Shopping", "Transfers"]
    assert load_budgets(old_db).empty


def test_old_database_can_still_be_saved_to(old_db):
    update_merchant_category(old_db, "KOPI STALL", "Shopping")
    assert merchant_category(old_db, "KOPI STALL") == "Shopping"
    budgets = load_budgets(old_db)
    budgets.loc[0] = ["Shopping", 20.0]
    save_budgets(old_db, budgets)
    assert load_budgets(old_db).values.tolist() == [["Shopping", 20.0]]


def test_transactions_in_an_old_database_are_still_recognised(old_db):
    kopi = spend("01/02/2025", "KOPI STALL", "1.50", "POS")
    same = statement(
        spend("02/01/2025", "FAIRPRICE XTRA JURONG SI SGP 02JAN 5264-7110-0000-0000 000000", "45.30", "POS"),
        receive("07/01/2025", "SALARY CREDIT JAN 2025", "3,500.00", "IBG"),
        kopi, kopi,
    )
    assert add_statement(old_db, same) == (0, 4)
    assert add_statement(old_db, statement(spend("09/02/2025", "NEW SHOP", "5.00", "POS"))) == (1, 0)


# --- Stopping halfway ---------------------------------------------------------------------

def test_import_that_stops_halfway_saves_nothing(db_path, monkeypatch):
    make_database(db_path, TWO_MONTHS)
    before = query(db_path, "SELECT * FROM v_transactions_full"), query(db_path, "SELECT * FROM Merchants")
    real, seen = core.loader.categorise, []

    def fails_on_the_third(*args, **kwargs):
        seen.append(1)
        if len(seen) == 3:
            raise RuntimeError("power cut")
        return real(*args, **kwargs)

    more = statement(*(spend(f"0{n}/03/2025", f"NEW SHOP {n}", "1.00") for n in range(1, 6)))
    monkeypatch.setattr(core.loader, "categorise", fails_on_the_third)
    with pytest.raises(RuntimeError):
        _ingest_upload(io.BytesIO(more.encode()), db_path)
    after = query(db_path, "SELECT * FROM v_transactions_full"), query(db_path, "SELECT * FROM Merchants")
    assert after == before

    monkeypatch.setattr(core.loader, "categorise", real)
    assert add_statement(db_path, more) == (5, 0)
